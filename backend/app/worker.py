from __future__ import annotations

import logging
import math
import signal
import threading
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

from app.db import (
    ACTIVE_JOB_STATUSES,
    ENTITY_TYPES,
    JOB_STATUSES,
    RELATION_TYPES,
    SENSITIVITIES,
    Document,
    DocumentEmbedding,
    DocumentEntity,
    DocumentPage,
    DocumentVersion,
    Job,
    PendingFileDeletion,
    RelationshipEvidence,
    get_category_groups,
    get_intelligence_callable,
    get_session_factory,
    get_settings,
    normalize_roll,
    record_audit,
    utcnow,
)
from app.documents import resolve_storage_file
from app.graph import find_candidates, persist_version_graph, prune_orphan_graph_rows
from app.routing import extract_roll_numbers, route_after_processing

logger = logging.getLogger("campusvault.worker")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


class LeaseLostError(Exception):
    """Raised when the worker loses its job lease or the job/document was invalidated."""


class PermanentProcessingError(Exception):
    """Raised for non-retryable processing or contract validation failures."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TransientProcessingError(Exception):
    """Raised for transient failures eligible for bounded backoff retry."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _is_finite_number(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val))


def validate_intelligence_result(
    result: Any,
    allowed_candidates: dict[str, dict[str, Any]],
    *,
    max_pages: int,
) -> dict[str, Any]:
    """Validate Harsh's process_document() output strictly against the agreed contract."""
    if not isinstance(result, dict):
        raise PermanentProcessingError("INVALID_INTELLIGENCE_OUTPUT", "Intelligence result must be a dictionary")

    cat_groups = get_category_groups()
    category = str(result.get("category") or "").strip().upper()
    group = str(result.get("group") or "").strip().upper()
    if category not in cat_groups:
        raise PermanentProcessingError("INVALID_CATEGORY", f"Unsupported category '{category}' from intelligence")
    if group != cat_groups[category]:
        raise PermanentProcessingError(
            "GROUP_CATEGORY_MISMATCH",
            f"Group '{group}' does not match expected group for category '{category}'",
        )

    score = result.get("classification_score")
    if not _is_finite_number(score) or not (0.0 <= float(score) <= 1.0):
        raise PermanentProcessingError("INVALID_CONFIDENCE", "classification_score must be finite in [0, 1]")

    cat_scores_raw = result.get("category_scores")
    if not isinstance(cat_scores_raw, dict):
        raise PermanentProcessingError("INVALID_CATEGORY_SCORES", "category_scores must be a dict")
    cat_scores: dict[str, float] = {}
    for k, v in cat_scores_raw.items():
        if not _is_finite_number(v) or not (0.0 <= float(v) <= 1.0):
            raise PermanentProcessingError("INVALID_CATEGORY_SCORES", f"Invalid score for category '{k}'")
        cat_scores[str(k).strip().upper()] = float(v)

    sensitivity = str(result.get("sensitivity") or "").strip().upper()
    if sensitivity not in SENSITIVITIES:
        raise PermanentProcessingError("INVALID_SENSITIVITY", f"Invalid sensitivity '{sensitivity}'")

    sens_flags = result.get("sensitivity_flags", [])
    if not isinstance(sens_flags, list):
        raise PermanentProcessingError("INVALID_SENSITIVITY_FLAGS", "sensitivity_flags must be a list")

    doc_status = str(result.get("status") or "").strip().upper()
    if doc_status not in ("READY", "NEEDS_REVIEW"):
        raise PermanentProcessingError("INVALID_REVIEW_STATUS", f"Invalid status '{doc_status}'")

    review_reasons = result.get("review_reasons", [])
    if not isinstance(review_reasons, list):
        raise PermanentProcessingError("INVALID_REVIEW_REASONS", "review_reasons must be a list")

    title = str(result.get("title") or "").strip()
    if not title:
        raise PermanentProcessingError("MISSING_TITLE", "Intelligence output must include a non-empty title")

    pages_raw = result.get("pages")
    if not isinstance(pages_raw, list) or not pages_raw:
        raise PermanentProcessingError("INVALID_PAGES", "pages must be a non-empty list")
    if len(pages_raw) > max_pages:
        raise PermanentProcessingError("PAGE_LIMIT_EXCEEDED", f"Document exceeds max page limit ({max_pages})")

    pages: list[dict[str, Any]] = []
    valid_page_numbers: set[int] = set()
    for p in pages_raw:
        if not isinstance(p, dict):
            raise PermanentProcessingError("INVALID_PAGES", "Each page entry must be a dict")
        pnum = p.get("page_number")
        if isinstance(pnum, bool) or not isinstance(pnum, int) or pnum < 1 or pnum > len(pages_raw):
            raise PermanentProcessingError("INVALID_PAGE_NUMBER", f"Invalid page_number '{pnum}'")
        if pnum in valid_page_numbers:
            raise PermanentProcessingError("DUPLICATE_PAGE_NUMBER", f"Duplicate page_number {pnum}")
        conf = p.get("ocr_confidence")
        if conf is not None and (not _is_finite_number(conf) or not (0.0 <= float(conf) <= 1.0)):
            raise PermanentProcessingError("INVALID_OCR_CONFIDENCE", f"Invalid ocr_confidence on page {pnum}")
        text_val = p.get("text")
        if not isinstance(text_val, str):
            raise PermanentProcessingError("INVALID_PAGE_TEXT", f"Page {pnum} text must be a string")
        valid_page_numbers.add(pnum)
        pages.append(
            {
                "page_number": pnum,
                "text": text_val,
                "ocr_confidence": float(conf) if conf is not None else None,
                "method": str(p.get("method") or "UNKNOWN").strip().upper(),
            }
        )

    embeddings_raw = result.get("embeddings", [])
    if not isinstance(embeddings_raw, list):
        raise PermanentProcessingError("INVALID_EMBEDDINGS", "embeddings must be a list")
    embeddings: list[dict[str, Any]] = []
    seen_chunks: set[int] = set()
    for emb in embeddings_raw:
        if not isinstance(emb, dict):
            raise PermanentProcessingError("INVALID_EMBEDDINGS", "Each embedding entry must be a dict")
        cidx = emb.get("chunk_index")
        pnum = emb.get("page_number")
        vec = emb.get("embedding")
        if isinstance(cidx, bool) or not isinstance(cidx, int) or cidx < 0 or cidx in seen_chunks:
            raise PermanentProcessingError("INVALID_CHUNK_INDEX", f"Invalid chunk_index '{cidx}'")
        if isinstance(pnum, bool) or not isinstance(pnum, int) or pnum not in valid_page_numbers:
            raise PermanentProcessingError("INVALID_EMBEDDING_PAGE", f"Invalid embedding page_number '{pnum}'")
        if not isinstance(vec, list) or len(vec) != 384 or not all(_is_finite_number(x) for x in vec):
            raise PermanentProcessingError("INVALID_VECTOR", "Each embedding vector must have exactly 384 finite floats")
        seen_chunks.add(cidx)
        embeddings.append(
            {
                "chunk_index": cidx,
                "page_number": pnum,
                "text": str(emb.get("text") or ""),
                "embedding": [float(x) for x in vec],
            }
        )

    meta_raw = result.get("metadata")
    if not isinstance(meta_raw, dict):
        raise PermanentProcessingError("INVALID_METADATA", "metadata must be a dict")

    student_roll = normalize_roll(meta_raw.get("student_roll"))
    raw_date = meta_raw.get("document_date")
    parsed_date: date | None = None
    if raw_date is not None:
        if not isinstance(raw_date, str):
            raise PermanentProcessingError("INVALID_DATE", "document_date must be an ISO YYYY-MM-DD string or null")
        try:
            parsed_date = date.fromisoformat(raw_date.strip())
        except ValueError as exc:
            raise PermanentProcessingError("INVALID_DATE", f"Invalid ISO document_date '{raw_date}'") from exc

    raw_amount = meta_raw.get("amount")
    parsed_amount: Decimal | None = None
    if raw_amount is not None:
        try:
            parsed_amount = Decimal(str(raw_amount).strip())
            if not parsed_amount.is_finite():
                raise ValueError("non-finite")
        except (InvalidOperation, ValueError) as exc:
            raise PermanentProcessingError("INVALID_AMOUNT", f"Invalid decimal amount '{raw_amount}'") from exc

    ref_num = meta_raw.get("reference_number")
    if ref_num is not None:
        ref_num = str(ref_num).strip() or None

    entities_raw = result.get("entities", [])
    if not isinstance(entities_raw, list):
        raise PermanentProcessingError("INVALID_ENTITIES", "entities must be a list")
    entities: list[dict[str, Any]] = []
    entity_keys: set[str] = set()
    for ent in entities_raw:
        if not isinstance(ent, dict):
            raise PermanentProcessingError("INVALID_ENTITIES", "Each entity must be a dict")
        key = str(ent.get("key") or "").strip()
        etype = str(ent.get("type") or "").strip().upper()
        cname = str(ent.get("canonical_name") or "").strip()
        conf = ent.get("confidence")
        estatus = str(ent.get("status") or "CONFIRMED").strip().upper()
        pnum = ent.get("page_number")
        existing_id = ent.get("existing_id")

        if not key or etype not in ENTITY_TYPES or not cname:
            raise PermanentProcessingError("INVALID_ENTITY_FIELDS", f"Invalid entity definition for key '{key}'")
        if not _is_finite_number(conf) or not (0.0 <= float(conf) <= 1.0):
            raise PermanentProcessingError("INVALID_ENTITY_CONFIDENCE", f"Invalid confidence for entity '{key}'")
        if estatus not in ("CONFIRMED", "SUGGESTED"):
            raise PermanentProcessingError("INVALID_ENTITY_STATUS", f"Invalid status '{estatus}' for entity '{key}'")
        if isinstance(pnum, bool) or not isinstance(pnum, int) or pnum not in valid_page_numbers:
            raise PermanentProcessingError("INVALID_ENTITY_PAGE", f"Invalid page_number '{pnum}' for entity '{key}'")
        if existing_id is not None and str(existing_id) not in allowed_candidates:
            raise PermanentProcessingError(
                "UNAUTHORIZED_ENTITY_ID",
                f"Entity '{key}' references existing_id '{existing_id}' not in supplied candidates",
            )
        entity_keys.add(key)
        entities.append(
            {
                "key": key,
                "type": etype,
                "canonical_name": cname,
                "normalized_name": str(ent.get("normalized_name") or cname),
                "identifier": ent.get("identifier"),
                "existing_id": str(existing_id) if existing_id is not None else None,
                "confidence": float(conf),
                "status": estatus,
                "page_number": pnum,
                "evidence": str(ent.get("evidence") or ""),
            }
        )

    rels_raw = result.get("relationships", [])
    if not isinstance(rels_raw, list):
        raise PermanentProcessingError("INVALID_RELATIONSHIPS", "relationships must be a list")
    relationships: list[dict[str, Any]] = []
    for rel in rels_raw:
        if not isinstance(rel, dict):
            raise PermanentProcessingError("INVALID_RELATIONSHIPS", "Each relationship must be a dict")
        skey = str(rel.get("source_key") or "").strip()
        tkey = str(rel.get("target_key") or "").strip()
        rtype = str(rel.get("relation_type") or "").strip().upper()
        conf = rel.get("confidence")
        rstatus = str(rel.get("status") or "CONFIRMED").strip().upper()
        pnum = rel.get("page_number")

        if skey not in entity_keys or tkey not in entity_keys:
            raise PermanentProcessingError(
                "INVALID_RELATIONSHIP_REF",
                f"Relationship references unknown entity key '{skey}' -> '{tkey}'",
            )
        if rtype not in RELATION_TYPES:
            raise PermanentProcessingError("INVALID_RELATION_TYPE", f"Invalid relation_type '{rtype}'")
        if not _is_finite_number(conf) or not (0.0 <= float(conf) <= 1.0):
            raise PermanentProcessingError("INVALID_RELATION_CONFIDENCE", "Invalid relationship confidence")
        if rstatus not in ("CONFIRMED", "SUGGESTED"):
            raise PermanentProcessingError("INVALID_RELATION_STATUS", f"Invalid relationship status '{rstatus}'")
        if isinstance(pnum, bool) or not isinstance(pnum, int) or pnum not in valid_page_numbers:
            raise PermanentProcessingError("INVALID_RELATION_PAGE", f"Invalid relationship page_number '{pnum}'")
        relationships.append(
            {
                "source_key": skey,
                "target_key": tkey,
                "relation_type": rtype,
                "confidence": float(conf),
                "status": rstatus,
                "page_number": pnum,
                "evidence": str(rel.get("evidence") or ""),
            }
        )

    # Enforce backend security invariants over AI output
    flag_texts = " ".join(str(f).upper() for f in sens_flags)
    if category == "UFM" or "UFM" in flag_texts:
        sensitivity = "CONFIDENTIAL"

    return {
        "category": category,
        "group": group,
        "classification_score": float(score),
        "category_scores": cat_scores,
        "classification_evidence": list(result.get("classification_evidence") or []),
        "sensitivity": sensitivity,
        "sensitivity_flags": list(sens_flags),
        "status": doc_status,
        "review_reasons": [str(r) for r in review_reasons],
        "title": title,
        "metadata": meta_raw,
        "field_evidence": dict(result.get("field_evidence") or {}),
        "student_roll": student_roll,
        "document_date": parsed_date,
        "amount": parsed_amount,
        "reference_number": ref_num,
        "pages": pages,
        "embeddings": embeddings,
        "entities": entities,
        "relationships": relationships,
    }


def reclaim_expired_leases(session_factory: sessionmaker[Session]) -> int:
    settings = get_settings()
    reclaimed = 0
    with session_factory() as db:
        expired = db.execute(
            sa.select(Job, DocumentVersion, Document)
            .join(DocumentVersion, DocumentVersion.id == Job.version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(
                Job.status.in_(tuple(s for s in ACTIVE_JOB_STATUSES if s != "QUEUED")),
                Job.lease_until.is_not(None),
                Job.lease_until < utcnow(),
            )
            .with_for_update(skip_locked=True)
        ).all()

        for job, version, doc in expired:
            reclaimed += 1
            if job.attempts < settings.worker_max_attempts:
                delay = min(60, 2 ** max(1, job.attempts))
                job.status = "QUEUED"
                job.lease_token = None
                job.lease_until = None
                job.available_at = utcnow() + timedelta(seconds=delay)
                job.error_code = "LEASE_EXPIRED_RETRY"
                job.error_message = "Previous worker lease expired; job requeued"
                job.updated_at = utcnow()
            else:
                job.status = "FAILED"
                job.lease_token = None
                job.lease_until = None
                job.error_code = "LEASE_EXPIRED"
                job.error_message = "Processing failed after worker lease expired repeatedly"
                job.updated_at = utcnow()
                if doc.pending_version_id == version.id:
                    doc.pending_version_id = None
                if doc.active_version_id is None:
                    doc.status = "FAILED"
                doc.updated_at = utcnow()
                record_audit(
                    db,
                    action="OCR_FAILED",
                    actor_id=None,
                    actor_label="SYSTEM_WORKER",
                    document_id=doc.id,
                    version_id=version.id,
                    sensitivity_snapshot=doc.sensitivity,
                    owner_id_snapshot=doc.owner_id,
                    group_snapshot=doc.group_name,
                    details={"error_code": "LEASE_EXPIRED", "attempts": job.attempts, "category": doc.category},
                )
        if reclaimed:
            db.commit()
    return reclaimed


def cleanup_pending_files(session_factory: sessionmaker[Session]) -> None:
    settings = get_settings()
    with session_factory() as db:
        rows = db.scalars(sa.select(PendingFileDeletion).limit(50)).all()
        for row in rows:
            try:
                target = resolve_storage_file(row.storage_path)
                if target.exists():
                    target.unlink()
                db.delete(row)
            except Exception as exc:
                row.attempts += 1
                row.last_error = str(exc)[:500]
        if rows:
            db.commit()

    tmp_dir = settings.storage_root() / ".tmp"
    if tmp_dir.is_dir():
        cutoff = time.time() - 3600
        for p in tmp_dir.iterdir():
            try:
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)
            except Exception:
                pass


def claim_next_job(session_factory: sessionmaker[Session]) -> dict[str, Any] | None:
    settings = get_settings()
    with session_factory() as db:
        row = db.execute(
            sa.text(
                """
                WITH picked AS (
                    SELECT id
                    FROM jobs
                    WHERE status = 'QUEUED' AND available_at <= now()
                    ORDER BY created_at ASC
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                UPDATE jobs j
                SET status = 'VALIDATING',
                    attempts = j.attempts + 1,
                    lease_token = gen_random_uuid(),
                    lease_until = now() + make_interval(secs => :lease_seconds),
                    updated_at = now()
                FROM picked
                WHERE j.id = picked.id
                RETURNING j.id, j.version_id, j.lease_token, j.attempts
                """
            ),
            {"lease_seconds": settings.worker_lease_seconds},
        ).first()
        if row is None:
            db.commit()
            return None

        job_id, version_id, lease_token, attempts = row
        info = db.execute(
            sa.select(DocumentVersion, Document)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(DocumentVersion.id == version_id)
        ).first()
        if info is None:
            db.commit()
            return None

        version, doc = info
        if doc.archived_at is not None or doc.pending_version_id != version.id:
            db.execute(
                sa.update(Job)
                .where(Job.id == job_id, Job.lease_token == lease_token)
                .values(
                    status="FAILED",
                    lease_token=None,
                    lease_until=None,
                    error_code="JOB_CANCELLED",
                    error_message="Document archived or revision superseded",
                    updated_at=utcnow(),
                )
            )
            db.commit()
            return None

        record_audit(
            db,
            action="OCR_STARTED",
            actor_id=None,
            actor_label="SYSTEM_WORKER",
            document_id=doc.id,
            version_id=version.id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={"job_id": str(job_id), "attempt": attempts, "category": doc.category},
        )
        db.commit()

        return {
            "job_id": job_id,
            "version_id": version_id,
            "document_id": doc.id,
            "lease_token": lease_token,
            "attempts": attempts,
            "storage_path": version.storage_path,
        }


def commit_intelligence_result(
    session_factory: sessionmaker[Session],
    *,
    job_id: uuid.UUID,
    version_id: uuid.UUID,
    document_id: uuid.UUID,
    lease_token: uuid.UUID,
    validated: dict[str, Any],
    allowed_candidates: dict[str, dict[str, Any]],
) -> None:
    """Atomically persist all derived data and promote pending version while fenced by lease_token."""
    with session_factory() as db:
        job = db.scalar(sa.select(Job).where(Job.id == job_id).with_for_update())
        if (
            job is None
            or job.lease_token != lease_token
            or job.status in ("COMPLETED", "FAILED", "QUEUED")
        ):
            raise LeaseLostError("Job lease lost or job no longer active before commit")

        doc = db.scalar(sa.select(Document).where(Document.id == document_id).with_for_update())
        version = db.get(DocumentVersion, version_id)
        if (
            doc is None
            or version is None
            or doc.archived_at is not None
            or doc.pending_version_id != version.id
        ):
            raise LeaseLostError("Document deleted, archived, or revision superseded before commit")

        job.status = "COMMITTING"
        job.progress = 98
        job.updated_at = utcnow()
        db.flush()

        # Idempotent replacement of derived rows for this version
        db.execute(sa.delete(DocumentPage).where(DocumentPage.version_id == version.id))
        db.execute(sa.delete(DocumentEmbedding).where(DocumentEmbedding.version_id == version.id))
        db.execute(sa.delete(DocumentEntity).where(DocumentEntity.version_id == version.id))
        db.execute(sa.delete(RelationshipEvidence).where(RelationshipEvidence.version_id == version.id))
        db.flush()

        for p in validated["pages"]:
            db.add(
                DocumentPage(
                    version_id=version.id,
                    page_number=p["page_number"],
                    text=p["text"],
                    ocr_confidence=p["ocr_confidence"],
                    method=p["method"],
                )
            )

        for emb in validated["embeddings"]:
            db.add(
                DocumentEmbedding(
                    version_id=version.id,
                    chunk_index=emb["chunk_index"],
                    page_number=emb["page_number"],
                    text=emb["text"],
                    embedding=emb["embedding"],
                )
            )

        persist_version_graph(
            db,
            version.id,
            validated["entities"],
            validated["relationships"],
            allowed_candidates,
        )
        prune_orphan_graph_rows(db)

        # Save immutable extraction snapshot on version
        version.result = {
            "category": validated["category"],
            "group": validated["group"],
            "classification_score": validated["classification_score"],
            "category_scores": validated["category_scores"],
            "classification_evidence": validated["classification_evidence"],
            "sensitivity": validated["sensitivity"],
            "sensitivity_flags": validated["sensitivity_flags"],
            "status": validated["status"],
            "review_reasons": validated["review_reasons"],
            "title": validated["title"],
            "metadata": validated["metadata"],
            "field_evidence": validated["field_evidence"],
            "page_count": len(validated["pages"]),
            "embedding_count": len(validated["embeddings"]),
            "entities": validated["entities"],
            "relationships": validated["relationships"],
        }

        was_revision = doc.active_version_id is not None and version.version_number > 1
        raw_title = str(validated["title"] or "").strip()
        try:
            uuid.UUID(raw_title)
            is_uuid_title = True
        except ValueError:
            is_uuid_title = False
        safe_title = (
            Path(version.original_filename).stem[:160] or raw_title
            if is_uuid_title or raw_title == "Untitled Document"
            else raw_title
        )
        doc.active_version_id = version.id
        doc.pending_version_id = None
        doc.category = validated["category"]
        doc.group_name = validated["group"]
        doc.title = safe_title
        doc.sensitivity = validated["sensitivity"]
        doc.sensitivity_flags = validated["sensitivity_flags"]
        doc.status = validated["status"]
        doc.review_reasons = validated["review_reasons"]
        doc.classification_score = validated["classification_score"]
        doc.category_scores = validated["category_scores"]
        doc.classification_evidence = validated["classification_evidence"]
        doc.field_evidence = validated["field_evidence"]
        doc.student_roll = validated["student_roll"]
        doc.document_date = validated["document_date"]
        doc.amount = validated["amount"]
        doc.reference_number = validated["reference_number"]
        doc.metadata_json = validated["metadata"]
        # Clear student visibility on promotion; only human review can enable it
        doc.student_visible = False

        detected_rolls = extract_roll_numbers(
            validated["pages"],
            validated["student_roll"],
            validated["entities"],
        )
        route_after_processing(
            db,
            doc,
            detected_rolls=detected_rolls,
            is_resubmission=was_revision,
        )
        doc.updated_at = utcnow()

        job.status = "COMPLETED"
        job.progress = 100
        job.lease_token = None
        job.lease_until = None
        job.error_code = None
        job.error_message = None
        job.updated_at = utcnow()

        record_audit(
            db,
            action="OCR_COMPLETED",
            actor_id=None,
            actor_label="SYSTEM_WORKER",
            document_id=doc.id,
            version_id=version.id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={"job_id": str(job.id), "page_count": len(validated["pages"]), "category": doc.category},
        )
        record_audit(
            db,
            action="DOCUMENT_CLASSIFIED",
            actor_id=None,
            actor_label="SYSTEM_WORKER",
            document_id=doc.id,
            version_id=version.id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={
                "category": doc.category,
                "group": doc.group_name,
                "score": validated["classification_score"],
                "status": doc.status,
            },
        )
        if was_revision:
            record_audit(
                db,
                action="VERSION_PROMOTED",
                actor_id=None,
                actor_label="SYSTEM_WORKER",
                document_id=doc.id,
                version_id=version.id,
                sensitivity_snapshot=doc.sensitivity,
                owner_id_snapshot=doc.owner_id,
                group_snapshot=doc.group_name,
                details={"version_number": version.version_number, "category": doc.category},
            )

        db.commit()


def handle_job_failure(
    session_factory: sessionmaker[Session],
    *,
    job_id: uuid.UUID,
    version_id: uuid.UUID,
    document_id: uuid.UUID,
    lease_token: uuid.UUID,
    attempts: int,
    error_code: str,
    error_message: str,
    retryable: bool,
) -> None:
    settings = get_settings()
    with session_factory() as db:
        job = db.scalar(sa.select(Job).where(Job.id == job_id).with_for_update())
        if job is None or job.lease_token != lease_token:
            return
        doc = db.scalar(sa.select(Document).where(Document.id == document_id).with_for_update())

        if retryable and attempts < settings.worker_max_attempts:
            delay = min(60, 2 ** max(1, attempts))
            job.status = "QUEUED"
            job.lease_token = None
            job.lease_until = None
            job.available_at = utcnow() + timedelta(seconds=delay)
            job.error_code = error_code[:64]
            job.error_message = error_message[:500]
            job.updated_at = utcnow()
        else:
            job.status = "FAILED"
            job.lease_token = None
            job.lease_until = None
            job.error_code = error_code[:64]
            job.error_message = error_message[:500]
            job.updated_at = utcnow()
            if doc is not None:
                if doc.pending_version_id == version_id:
                    doc.pending_version_id = None
                if doc.active_version_id is None:
                    doc.status = "FAILED"
                doc.updated_at = utcnow()
                record_audit(
                    db,
                    action="OCR_FAILED",
                    actor_id=None,
                    actor_label="SYSTEM_WORKER",
                    document_id=doc.id,
                    version_id=version_id,
                    sensitivity_snapshot=doc.sensitivity,
                    owner_id_snapshot=doc.owner_id,
                    group_snapshot=doc.group_name,
                    details={"job_id": str(job.id), "error_code": error_code[:64], "category": doc.category},
                )
        db.commit()


def execute_claimed_job(
    session_factory: sessionmaker[Session],
    claimed: dict[str, Any],
) -> None:
    settings = get_settings()
    job_id: uuid.UUID = claimed["job_id"]
    version_id: uuid.UUID = claimed["version_id"]
    document_id: uuid.UUID = claimed["document_id"]
    lease_token: uuid.UUID = claimed["lease_token"]
    attempts: int = claimed["attempts"]
    file_path: Path = resolve_storage_file(claimed["storage_path"])

    lease_lost_event = threading.Event()
    stop_heartbeat = threading.Event()
    progress_lock = threading.Lock()
    last_percent = 0
    allowed_candidates: dict[str, dict[str, Any]] = {}

    def heartbeat_loop() -> None:
        while not stop_heartbeat.wait(settings.worker_heartbeat_seconds):
            try:
                with session_factory() as hb_db:
                    res = hb_db.execute(
                        sa.update(Job)
                        .where(
                            Job.id == job_id,
                            Job.lease_token == lease_token,
                            Job.status.in_(tuple(s for s in ACTIVE_JOB_STATUSES if s != "QUEUED")),
                        )
                        .values(
                            lease_until=utcnow() + timedelta(seconds=settings.worker_lease_seconds),
                            updated_at=utcnow(),
                        )
                    )
                    hb_db.commit()
                    if res.rowcount == 0:
                        lease_lost_event.set()
                        return
            except Exception:
                logger.exception("Heartbeat error for job_id=%s", job_id)

    def progress_callback(stage: str, percent: int) -> None:
        nonlocal last_percent
        if lease_lost_event.is_set():
            raise LeaseLostError("Job lease lost")

        norm_stage = str(stage or "").strip().upper()
        if norm_stage not in JOB_STATUSES or norm_stage in ("QUEUED", "COMPLETED", "FAILED"):
            norm_stage = "OCR"

        with progress_lock:
            clamped = max(last_percent, min(95, int(percent)))
            last_percent = clamped

        with session_factory() as p_db:
            res = p_db.execute(
                sa.update(Job)
                .where(
                    Job.id == job_id,
                    Job.lease_token == lease_token,
                    Job.status.in_(tuple(s for s in ACTIVE_JOB_STATUSES if s != "QUEUED")),
                )
                .values(status=norm_stage, progress=clamped, updated_at=utcnow())
            )
            p_db.commit()
            if res.rowcount == 0:
                lease_lost_event.set()
                raise LeaseLostError("Job lease lost during progress update")

    def candidates_callback(mentions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if lease_lost_event.is_set():
            raise LeaseLostError("Job lease lost")
        with session_factory() as c_db:
            cands = find_candidates(c_db, mentions)
        for c in cands:
            allowed_candidates[str(c["id"])] = c
        return cands

    hb_thread = threading.Thread(target=heartbeat_loop, name=f"hb-{job_id}", daemon=True)
    hb_thread.start()

    try:
        if not file_path.is_file():
            raise PermanentProcessingError("MISSING_STORED_FILE", "Stored document file missing on disk")

        process_fn = get_intelligence_callable("process_document")
        if process_fn is None:
            raise PermanentProcessingError(
                "INTELLIGENCE_UNAVAILABLE",
                "Intelligence module (intelligence.process_document) is not implemented or unavailable",
            )

        raw_result = process_fn(str(file_path), progress_callback, candidates_callback)
        if lease_lost_event.is_set():
            raise LeaseLostError("Job lease lost during processing")

        validated = validate_intelligence_result(
            raw_result,
            allowed_candidates,
            max_pages=settings.max_pages,
        )
        commit_intelligence_result(
            session_factory,
            job_id=job_id,
            version_id=version_id,
            document_id=document_id,
            lease_token=lease_token,
            validated=validated,
            allowed_candidates=allowed_candidates,
        )
        logger.info("Completed job_id=%s document_id=%s version_id=%s", job_id, document_id, version_id)
    except LeaseLostError as exc:
        logger.warning("Fenced stale worker for job_id=%s: %s", job_id, exc)
    except PermanentProcessingError as exc:
        logger.warning("Permanent job failure job_id=%s code=%s", job_id, exc.code)
        handle_job_failure(
            session_factory,
            job_id=job_id,
            version_id=version_id,
            document_id=document_id,
            lease_token=lease_token,
            attempts=attempts,
            error_code=exc.code,
            error_message=exc.message,
            retryable=False,
        )
    except TransientProcessingError as exc:
        logger.warning("Transient job error job_id=%s code=%s", job_id, exc.code)
        handle_job_failure(
            session_factory,
            job_id=job_id,
            version_id=version_id,
            document_id=document_id,
            lease_token=lease_token,
            attempts=attempts,
            error_code=exc.code,
            error_message=exc.message,
            retryable=True,
        )
    except (OSError, TimeoutError) as exc:
        logger.warning("Transient IO/timeout error job_id=%s: %s", job_id, exc)
        handle_job_failure(
            session_factory,
            job_id=job_id,
            version_id=version_id,
            document_id=document_id,
            lease_token=lease_token,
            attempts=attempts,
            error_code="TRANSIENT_PROCESSING_ERROR",
            error_message="Temporary error during document processing",
            retryable=True,
        )
    except ValueError as exc:
        err_code = str(getattr(exc, "code", "") or "").strip().upper()
        err_msg = str(getattr(exc, "message", "") or str(exc) or "Document could not be processed")
        if err_code == "OCR_TIMEOUT":
            logger.warning("Retryable intelligence timeout job_id=%s: %s", job_id, err_msg)
            handle_job_failure(
                session_factory,
                job_id=job_id,
                version_id=version_id,
                document_id=document_id,
                lease_token=lease_token,
                attempts=attempts,
                error_code=err_code,
                error_message=err_msg,
                retryable=True,
            )
        else:
            logger.warning("Processing value error job_id=%s code=%s: %s", job_id, err_code or "INVALID_DOCUMENT_CONTENT", err_msg)
            handle_job_failure(
                session_factory,
                job_id=job_id,
                version_id=version_id,
                document_id=document_id,
                lease_token=lease_token,
                attempts=attempts,
                error_code=err_code or "INVALID_DOCUMENT_CONTENT",
                error_message=err_msg[:300],
                retryable=False,
            )
    except Exception:
        logger.exception("Unexpected error processing job_id=%s", job_id)
        handle_job_failure(
            session_factory,
            job_id=job_id,
            version_id=version_id,
            document_id=document_id,
            lease_token=lease_token,
            attempts=attempts,
            error_code="PROCESSING_ERROR",
            error_message="Unexpected error during document processing",
            retryable=False,
        )
    finally:
        stop_heartbeat.set()
        hb_thread.join(timeout=2.0)


def process_once(session_factory: sessionmaker[Session] | None = None) -> bool:
    """Reclaim expired leases and process at most one queued job. Returns True if a job ran."""
    factory = session_factory or get_session_factory()
    reclaim_expired_leases(factory)
    cleanup_pending_files(factory)
    claimed = claim_next_job(factory)
    if claimed is None:
        return False
    execute_claimed_job(factory, claimed)
    return True


def run_worker_loop(stop_event: threading.Event | None = None) -> None:
    settings = get_settings()
    factory = get_session_factory()
    stopper = stop_event or threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        logger.info("Received signal %s, shutting down worker gracefully...", signum)
        stopper.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _handle_signal)
        signal.signal(signal.SIGINT, _handle_signal)

    logger.info("CampusVault worker started (poll=%.2fs)", settings.worker_poll_seconds)
    while not stopper.is_set():
        try:
            did_work = process_once(factory)
        except Exception:
            logger.exception("Worker loop error")
            did_work = False
        if not did_work:
            stopper.wait(settings.worker_poll_seconds)
    logger.info("CampusVault worker stopped.")


if __name__ == "__main__":
    run_worker_loop()
