from __future__ import annotations

import hashlib
import io
import os
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pymupdf as fitz
import sqlalchemy as sa
from fastapi import APIRouter, Body, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import (
    can_archive_or_restore,
    can_edit_or_review,
    can_manage_versions,
    can_upload,
    can_view_job,
    get_current_user,
    get_visible_document_or_404,
    require_admin,
    visible_documents,
)
from app.db import (
    ACTIVE_JOB_STATUSES,
    SENSITIVITIES,
    STUDENT_ALLOWED_CATEGORIES,
    AppError,
    Document,
    DocumentEntity,
    DocumentPage,
    DocumentVersion,
    Entity,
    Job,
    PendingFileDeletion,
    User,
    get_category_groups,
    get_db,
    get_settings,
    normalize_roll,
    parse_uuid,
    record_audit,
    utcnow,
)
from app.graph import prune_orphan_graph_rows, reconcile_document_graph
from app.notifications import create_notification
from app.routing import apply_initial_upload_routing, resolve_student_by_roll

documents_router = APIRouter(tags=["documents"])

CHUNK_SIZE = 65536
ALLOWED_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".webp": "image/webp",
}


# --- File handling & validation helpers ---


def _sanitize_filename(filename: str | None) -> str:
    base = Path(filename or "document").name
    cleaned = re.sub(r"[\x00-\x1f\x7f\"\\;/<>|:*?]", "_", base).strip()
    return (cleaned or "document")[:255]


def _validate_magic_bytes(ext: str, head: bytes) -> bool:
    if not head:
        return False
    if ext == ".pdf":
        stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
        return stripped.startswith(b"%PDF-")
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext in (".tif", ".tiff"):
        return head.startswith(b"II*\x00") or head.startswith(b"MM\x00*")
    if ext == ".webp":
        return len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


def resolve_storage_file(rel_path: str) -> Path:
    root = get_settings().storage_root()
    candidate = (root / rel_path).resolve()
    if not candidate.is_relative_to(root):
        raise AppError(400, "INVALID_STORAGE_PATH", "Invalid storage path")
    return candidate


def safe_unlink_or_queue(db: Session, rel_path: str) -> None:
    try:
        target = resolve_storage_file(rel_path)
        if target.exists():
            target.unlink()
        parent = target.parent
        root = get_settings().storage_root()
        if parent != root and parent.exists() and not any(parent.iterdir()):
            parent.rmdir()
    except Exception as exc:
        db.add(PendingFileDeletion(storage_path=rel_path, attempts=1, last_error=str(exc)[:500]))
        db.commit()


def _stage_uploaded_file(
    upload: UploadFile,
    *,
    max_bytes: int,
) -> tuple[Path, str, str, str, int, str]:
    """Stream upload to private temporary storage, compute SHA-256, and validate magic bytes."""
    settings = get_settings()
    storage_root = settings.storage_root()
    tmp_dir = storage_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _sanitize_filename(upload.filename)
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise AppError(
            400,
            "UNSUPPORTED_FILE_TYPE",
            f"Unsupported file type '{ext or 'none'}'. Allowed: PDF, PNG, JPG, JPEG, TIF, TIFF, WEBP",
        )

    tmp_path = tmp_dir / f"{uuid.uuid4()}{ext}"
    hasher = hashlib.sha256()
    total_bytes = 0
    first_chunk = b""

    try:
        with open(tmp_path, "wb") as out:
            while True:
                chunk = upload.file.read(CHUNK_SIZE)
                if not chunk:
                    break
                if total_bytes == 0:
                    first_chunk = chunk[:64]
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise AppError(
                        413,
                        "FILE_TOO_LARGE",
                        f"File exceeds maximum allowed size of {max_bytes} bytes",
                    )
                hasher.update(chunk)
                out.write(chunk)

        if total_bytes == 0:
            raise AppError(400, "EMPTY_FILE", "Uploaded file is empty")

        if not _validate_magic_bytes(ext, first_chunk):
            raise AppError(
                400,
                "INVALID_FILE_SIGNATURE",
                f"File contents do not match declared extension '{ext}'",
            )

        os.chmod(tmp_path, 0o600)
        return tmp_path, safe_name, ext, ALLOWED_EXTENSIONS[ext], total_bytes, hasher.hexdigest()
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _move_staged_file(tmp_path: Path, doc_id: uuid.UUID, version_id: uuid.UUID, ext: str) -> str:
    root = get_settings().storage_root()
    rel_path = Path("objects") / str(doc_id) / f"{version_id}{ext}"
    dest = (root / rel_path).resolve()
    if not dest.is_relative_to(root):
        raise AppError(500, "STORAGE_ERROR", "Resolved destination outside storage root")
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(tmp_path, dest)
    os.chmod(dest, 0o600)
    return rel_path.as_posix()


# --- Schemas ---


class VersionOut(BaseModel):
    id: str
    document_id: str
    version_number: int
    original_filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    uploaded_by: str
    created_at: datetime
    job_id: str | None = None
    job_status: str | None = None


class DocumentOut(BaseModel):
    id: str
    owner_id: str
    title: str
    category: str
    group: str
    sensitivity: str
    sensitivity_flags: list[Any]
    status: str
    review_reasons: list[Any]
    classification_score: float | None
    category_scores: dict[str, Any]
    classification_evidence: list[Any]
    field_evidence: dict[str, Any]
    metadata: dict[str, Any]
    document_date: date | None
    amount: str | None
    reference_number: str | None
    student_roll: str | None
    active_version_id: str | None
    pending_version_id: str | None
    active_version: VersionOut | None
    archived_at: datetime | None
    student_visible: bool
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    items: list[DocumentOut]
    total: int
    limit: int
    offset: int


class JobOut(BaseModel):
    id: str
    document_id: str
    version_id: str
    status: str
    progress: int
    document_status: str
    error_code: str | None
    error_message: str | None


class PageOut(BaseModel):
    document_id: str
    version_id: str
    page_number: int
    text: str
    ocr_confidence: float | None
    method: str
    entities: list[dict[str, Any]]


class MetadataUpdateRequest(BaseModel):
    expected_updated_at: datetime
    reason: str = Field(min_length=1, max_length=500)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    category: str | None = None
    student_roll: str | None = Field(default=None, max_length=64)
    document_date: date | None = None
    amount: Decimal | None = None
    reference_number: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] | None = None


class ReviewRequest(BaseModel):
    expected_updated_at: datetime
    reason: str = Field(min_length=1, max_length=500)
    status: str | None = None
    category: str | None = None
    student_roll: str | None = Field(default=None, max_length=64)
    sensitivity: str | None = None
    clear_sensitivity_flags: bool = False
    student_visible: bool | None = None


class DeleteDocumentRequest(BaseModel):
    confirm: bool = False
    reason: str = Field(min_length=1, max_length=500)


def serialize_version(ver: DocumentVersion, job: Job | None = None) -> VersionOut:
    return VersionOut(
        id=str(ver.id),
        document_id=str(ver.document_id),
        version_number=ver.version_number,
        original_filename=ver.original_filename,
        mime_type=ver.mime_type,
        size_bytes=ver.size_bytes,
        sha256=ver.sha256,
        uploaded_by=str(ver.uploaded_by),
        created_at=ver.created_at,
        job_id=str(job.id) if job else None,
        job_status=job.status if job else None,
    )


def serialize_document(db: Session, doc: Document) -> DocumentOut:
    active_ver: VersionOut | None = None
    if doc.active_version_id is not None:
        ver = db.get(DocumentVersion, doc.active_version_id)
        if ver is not None:
            job = db.scalar(sa.select(Job).where(Job.version_id == ver.id))
            active_ver = serialize_version(ver, job)

    return DocumentOut(
        id=str(doc.id),
        owner_id=str(doc.owner_id),
        title=doc.title,
        category=doc.category,
        group=doc.group_name,
        sensitivity=doc.sensitivity,
        sensitivity_flags=list(doc.sensitivity_flags or []),
        status=doc.status,
        review_reasons=list(doc.review_reasons or []),
        classification_score=doc.classification_score,
        category_scores=dict(doc.category_scores or {}),
        classification_evidence=list(doc.classification_evidence or []),
        field_evidence=dict(doc.field_evidence or {}),
        metadata=dict(doc.metadata_json or {}),
        document_date=doc.document_date,
        amount=str(doc.amount) if doc.amount is not None else None,
        reference_number=doc.reference_number,
        student_roll=doc.student_roll,
        active_version_id=str(doc.active_version_id) if doc.active_version_id else None,
        pending_version_id=str(doc.pending_version_id) if doc.pending_version_id else None,
        active_version=active_ver,
        archived_at=doc.archived_at,
        student_visible=doc.student_visible,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _find_authorized_duplicate(
    db: Session,
    user: User,
    sha256_hex: str,
) -> tuple[uuid.UUID, str] | None:
    row = db.execute(
        sa.select(Document.id, DocumentVersion.original_filename)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .where(
            DocumentVersion.sha256 == sha256_hex,
            visible_documents(user, include_archived=True),
        )
        .order_by(Document.created_at.asc())
        .limit(1)
    ).first()
    if row is None:
        return None
    return row.id, row.original_filename


# --- Upload & Job Endpoints ---


@documents_router.post("/documents/upload")
def upload_documents(
    request: Request,
    files: list[UploadFile] = File(...),
    allow_duplicate: bool = Form(default=False),
    intended_recipient_type: str | None = Form(default=None),
    recipient_student_id: str | None = Form(default=None),
    student_roll: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    if not can_upload(current_user):
        raise AppError(403, "FORBIDDEN", "You do not have permission to upload documents")

    settings = get_settings()
    if not files:
        raise AppError(400, "NO_FILES", "At least one file is required")
    if len(files) > settings.max_batch:
        raise AppError(
            400,
            "BATCH_LIMIT_EXCEEDED",
            f"Maximum {settings.max_batch} files allowed per batch",
        )

    query_allow_dup = request.query_params.get("allow_duplicate", "").lower() in ("1", "true", "yes")
    effective_allow_dup = allow_duplicate or query_allow_dup

    items: list[dict[str, Any]] = []
    accepted_count = 0
    first_error: AppError | None = None

    for upload in files:
        tmp_path: Path | None = None
        moved_rel_path: str | None = None
        raw_filename = _sanitize_filename(upload.filename)
        try:
            tmp_path, safe_name, ext, mime_type, size_bytes, sha256_hex = _stage_uploaded_file(
                upload,
                max_bytes=settings.max_file_bytes,
            )

            dup = _find_authorized_duplicate(db, current_user, sha256_hex)
            if dup is not None and not effective_allow_dup:
                dup_doc_id, dup_filename = dup
                raise AppError(
                    409,
                    "DUPLICATE_DOCUMENT",
                    f"Duplicate content matches existing document '{dup_filename}'",
                    extra={"duplicate_document_id": str(dup_doc_id), "duplicate_filename": dup_filename},
                )

            doc_id = uuid.uuid4()
            version_id = uuid.uuid4()
            moved_rel_path = _move_staged_file(tmp_path, doc_id, version_id, ext)
            tmp_path = None
            initial_group = "FACULTY" if current_user.role == "FACULTY" else "UNKNOWN"
            title = Path(safe_name).stem or safe_name

            parsed_recipient_id = (
                parse_uuid(recipient_student_id, "recipient_student_id")
                if recipient_student_id and recipient_student_id.strip()
                else None
            )
            doc = Document(
                id=doc_id,
                owner_id=current_user.id,
                category="UNKNOWN",
                group_name=initial_group,
                title=title,
                sensitivity="UNKNOWN",
                status="PROCESSING",
                student_visible=False,
            )
            apply_initial_upload_routing(
                db,
                doc,
                current_user,
                intended_recipient_type=intended_recipient_type,
                recipient_student_id=parsed_recipient_id,
                student_roll=student_roll,
            )
            ver = DocumentVersion(
                id=version_id,
                document_id=doc_id,
                version_number=1,
                original_filename=safe_name,
                storage_path=moved_rel_path,
                mime_type=mime_type,
                size_bytes=size_bytes,
                sha256=sha256_hex,
                uploaded_by=current_user.id,
            )
            db.add(doc)
            db.add(ver)
            db.flush()

            doc.pending_version_id = version_id
            job = Job(version_id=version_id, status="QUEUED", progress=0)
            db.add(job)
            db.flush()

            record_audit(
                db,
                action="DOCUMENT_UPLOADED",
                actor_id=current_user.id,
                actor_label=current_user.username,
                document_id=doc_id,
                version_id=version_id,
                sensitivity_snapshot="UNKNOWN",
                owner_id_snapshot=current_user.id,
                group_snapshot=initial_group,
                details={
                    "filename": safe_name,
                    "size_bytes": size_bytes,
                    "sha256": sha256_hex,
                    "category": "UNKNOWN",
                },
            )
            db.commit()

            item: dict[str, Any] = {
                "filename": safe_name,
                "document_id": str(doc_id),
                "version_id": str(version_id),
                "job_id": str(job.id),
                "status": "QUEUED",
            }
            if dup is not None:
                item["duplicate_warning"] = True
                item["duplicate_document_id"] = str(dup[0])
            items.append(item)
            accepted_count += 1
        except AppError as exc:
            db.rollback()
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            if moved_rel_path is not None:
                resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
            if first_error is None:
                first_error = exc
            rejected_item: dict[str, Any] = {
                "filename": raw_filename,
                "status": "REJECTED",
                "error_code": exc.code,
                "error_message": exc.detail,
            }
            rejected_item.update(exc.extra)
            items.append(rejected_item)
        except Exception:
            db.rollback()
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            if moved_rel_path is not None:
                resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
            err = AppError(500, "UPLOAD_FAILED", "Failed to store uploaded file")
            if first_error is None:
                first_error = err
            items.append(
                {
                    "filename": raw_filename,
                    "status": "REJECTED",
                    "error_code": err.code,
                    "error_message": err.detail,
                }
            )
        finally:
            try:
                upload.file.close()
            except Exception:
                pass

    if accepted_count == 0 and first_error is not None:
        return JSONResponse(
            status_code=first_error.status_code,
            content={
                "detail": first_error.detail,
                "code": first_error.code,
                "items": items,
            },
        )

    return JSONResponse(status_code=202, content={"items": items})


@documents_router.get("/jobs/{job_id}", response_model=JobOut)
def get_job_status(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    jid = parse_uuid(job_id, "job_id")
    row = db.execute(
        sa.select(Job, DocumentVersion, Document)
        .join(DocumentVersion, DocumentVersion.id == Job.version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Job.id == jid)
    ).first()
    if row is None:
        raise AppError(404, "JOB_NOT_FOUND", "Job not found")

    job, version, doc = row
    if not can_view_job(db, current_user, doc, version):
        raise AppError(404, "JOB_NOT_FOUND", "Job not found")

    return JobOut(
        id=str(job.id),
        document_id=str(doc.id),
        version_id=str(version.id),
        status=job.status,
        progress=job.progress,
        document_status=doc.status,
        error_code=job.error_code,
        error_message=job.error_message,
    )


@documents_router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobOut:
    jid = parse_uuid(job_id, "job_id")
    row = db.execute(
        sa.select(Job, DocumentVersion, Document)
        .join(DocumentVersion, DocumentVersion.id == Job.version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Job.id == jid)
        .with_for_update()
    ).first()
    if row is None:
        raise AppError(404, "JOB_NOT_FOUND", "Job not found")

    job, version, doc = row
    if not can_view_job(db, current_user, doc, version):
        raise AppError(404, "JOB_NOT_FOUND", "Job not found")

    allowed = (
        current_user.role == "ADMIN"
        or can_edit_or_review(current_user, doc)
        or (
            current_user.role in ("STAFF", "FACULTY")
            and (version.uploaded_by == current_user.id or doc.owner_id == current_user.id)
            and doc.category != "UFM"
            and doc.sensitivity != "CONFIDENTIAL"
        )
    )
    if not allowed:
        raise AppError(403, "FORBIDDEN", "Not permitted to retry this job")

    if doc.archived_at is not None:
        raise AppError(409, "DOCUMENT_ARCHIVED", "Cannot retry job for an archived document")
    if job.status != "FAILED":
        raise AppError(409, "JOB_NOT_FAILED", "Only failed jobs can be retried")
    if doc.pending_version_id is not None and doc.pending_version_id != version.id:
        raise AppError(409, "PENDING_VERSION_EXISTS", "Another revision is currently pending")

    max_ver = db.scalar(
        sa.select(sa.func.max(DocumentVersion.version_number)).where(DocumentVersion.document_id == doc.id)
    )
    if max_ver is not None and version.version_number < max_ver:
        raise AppError(409, "STALE_VERSION", "Cannot retry superseded revision")

    job.status = "QUEUED"
    job.progress = 0
    job.attempts = 0
    job.available_at = utcnow()
    job.lease_token = None
    job.lease_until = None
    job.error_code = None
    job.error_message = None
    job.updated_at = utcnow()

    doc.pending_version_id = version.id
    if doc.active_version_id is None:
        doc.status = "PROCESSING"
    doc.updated_at = utcnow()

    db.commit()
    return JobOut(
        id=str(job.id),
        document_id=str(doc.id),
        version_id=str(version.id),
        status=job.status,
        progress=job.progress,
        document_status=doc.status,
        error_code=job.error_code,
        error_message=job.error_message,
    )


# --- Document Retrieval, File Serving, Pages ---


@documents_router.get("/documents", response_model=DocumentListResponse)
def list_documents(
    category: str | None = Query(default=None),
    group: str | None = Query(default=None),
    status: str | None = Query(default=None),
    sensitivity: str | None = Query(default=None),
    student_roll: str | None = Query(default=None),
    include_archived: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentListResponse:
    filters: list[sa.ColumnElement[bool]] = [
        visible_documents(current_user, include_archived=include_archived)
    ]
    if category:
        filters.append(Document.category == category.strip().upper())
    if group:
        filters.append(Document.group_name == group.strip().upper())
    if status:
        filters.append(Document.status == status.strip().upper())
    if sensitivity:
        filters.append(Document.sensitivity == sensitivity.strip().upper())
    if student_roll:
        norm_roll = normalize_roll(student_roll)
        if norm_roll:
            filters.append(Document.student_roll == norm_roll)

    total = db.scalar(sa.select(sa.func.count(Document.id)).where(*filters)) or 0
    docs = db.scalars(
        sa.select(Document)
        .where(*filters)
        .order_by(Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    return DocumentListResponse(
        items=[serialize_document(db, d) for d in docs],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@documents_router.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(
    doc_id: str,
    include_archived: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentOut:
    doc = get_visible_document_or_404(
        db, current_user, parse_uuid(doc_id, "document_id"), include_archived=include_archived
    )
    return serialize_document(db, doc)


def _select_accessible_version(
    db: Session,
    user: User,
    doc: Document,
    version_id: str | None,
) -> DocumentVersion:
    if version_id is not None:
        vid = parse_uuid(version_id, "version_id")
        if user.role == "STUDENT" and doc.active_version_id != vid:
            raise AppError(404, "VERSION_NOT_FOUND", "Document version not found")
        ver = db.scalar(
            sa.select(DocumentVersion).where(
                DocumentVersion.id == vid,
                DocumentVersion.document_id == doc.id,
            )
        )
        if ver is None:
            raise AppError(404, "VERSION_NOT_FOUND", "Document version not found")
        return ver

    target_vid = doc.active_version_id
    if target_vid is None and user.role == "ADMIN":
        target_vid = doc.pending_version_id
    if target_vid is None:
        raise AppError(404, "VERSION_NOT_FOUND", "No active version available")

    ver = db.get(DocumentVersion, target_vid)
    if ver is None or ver.document_id != doc.id:
        raise AppError(404, "VERSION_NOT_FOUND", "Document version not found")
    return ver


def _stream_file_range(path: Path, start: int, end: int):
    with open(path, "rb") as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = f.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@documents_router.get("/documents/{doc_id}/file")
def get_document_file(
    doc_id: str,
    request: Request,
    version_id: str | None = Query(default=None),
    download: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    doc = get_visible_document_or_404(
        db,
        current_user,
        parse_uuid(doc_id, "document_id"),
        include_archived=current_user.role == "ADMIN",
    )
    ver = _select_accessible_version(db, current_user, doc, version_id)
    file_path = resolve_storage_file(ver.storage_path)
    if not file_path.is_file():
        raise AppError(404, "FILE_NOT_FOUND", "Stored document file not found")

    if current_user.role == "STUDENT" and download:
        record_audit(
            db,
            action="DOCUMENT_DOWNLOADED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc.id,
            version_id=ver.id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={"filename": ver.original_filename, "student_roll": current_user.roll_number},
        )
        db.commit()

    file_size = file_path.stat().st_size
    disposition_type = "attachment" if download else "inline"
    safe_disp_name = _sanitize_filename(ver.original_filename).replace('"', "_")
    base_headers = {
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'{disposition_type}; filename="{safe_disp_name}"',
        "Cache-Control": "private, no-store",
    }

    range_header = request.headers.get("range")
    if range_header:
        match = re.match(r"^bytes=(\d*)-(\d*)$", range_header.strip())
        if not match:
            raise AppError(416, "INVALID_RANGE", "Invalid Range header")
        start_str, end_str = match.groups()
        if not start_str and not end_str:
            raise AppError(416, "INVALID_RANGE", "Invalid Range header")

        if start_str:
            start = int(start_str)
            end = int(end_str) if end_str else file_size - 1
        else:
            suffix_len = int(end_str)
            start = max(0, file_size - suffix_len)
            end = file_size - 1

        if start >= file_size or end < start or end >= file_size:
            raise AppError(416, "RANGE_NOT_SATISFIABLE", "Requested range not satisfiable")

        headers = {
            **base_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(end - start + 1),
        }
        return StreamingResponse(
            _stream_file_range(file_path, start, end),
            status_code=206,
            media_type=ver.mime_type,
            headers=headers,
        )

    headers = {**base_headers, "Content-Length": str(file_size)}
    return StreamingResponse(
        _stream_file_range(file_path, 0, max(0, file_size - 1)),
        status_code=200,
        media_type=ver.mime_type,
        headers=headers,
    )


@documents_router.get("/documents/{doc_id}/pages/{page_number}", response_model=PageOut)
def get_document_page(
    doc_id: str,
    page_number: int,
    version_id: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PageOut:
    if page_number < 1:
        raise AppError(400, "INVALID_PAGE_NUMBER", "Page number must be >= 1")

    doc = get_visible_document_or_404(
        db,
        current_user,
        parse_uuid(doc_id, "document_id"),
        include_archived=current_user.role == "ADMIN",
    )
    ver = _select_accessible_version(db, current_user, doc, version_id)
    page = db.get(DocumentPage, (ver.id, page_number))
    if page is None:
        raise AppError(404, "PAGE_NOT_FOUND", "Document page not found")

    ent_rows = db.execute(
        sa.select(DocumentEntity, Entity)
        .join(Entity, Entity.id == DocumentEntity.entity_id)
        .where(
            DocumentEntity.version_id == ver.id,
            DocumentEntity.page_number == page_number,
        )
        .order_by(DocumentEntity.confidence.desc())
    ).all()
    entities = [
        {
            "entity_id": str(ent.id),
            "type": ent.type,
            "label": de.mention_name or ent.identifier or ent.type,
            "evidence": de.evidence,
            "confidence": de.confidence,
            "status": de.status,
        }
        for de, ent in ent_rows
    ]

    return PageOut(
        document_id=str(doc.id),
        version_id=str(ver.id),
        page_number=page.page_number,
        text=page.text,
        ocr_confidence=page.ocr_confidence,
        method=page.method,
        entities=entities,
    )


@documents_router.get("/documents/{doc_id}/pages/{page_number}/image")
def get_document_page_image(
    doc_id: str,
    page_number: int,
    version_id: str | None = Query(default=None),
    dpi: int = Query(default=170, ge=72, le=300),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Render an authorized document page (PDF or image/TIFF frame) as a PNG scan preview."""
    if page_number < 1:
        raise AppError(400, "INVALID_PAGE_NUMBER", "Page number must be >= 1")

    doc = get_visible_document_or_404(
        db,
        current_user,
        parse_uuid(doc_id, "document_id"),
        include_archived=current_user.role == "ADMIN",
    )
    ver = _select_accessible_version(db, current_user, doc, version_id)
    file_path = resolve_storage_file(ver.storage_path)
    if not file_path.is_file():
        raise AppError(404, "FILE_NOT_FOUND", "Stored document file not found")

    if ver.mime_type == "application/pdf" or file_path.suffix.lower() == ".pdf":
        try:
            pdf = fitz.open(str(file_path))
        except Exception as exc:
            raise AppError(422, "INVALID_FILE", "Could not open PDF for preview") from exc
        with pdf:
            if pdf.is_encrypted or getattr(pdf, "needs_pass", False):
                raise AppError(422, "ENCRYPTED_PDF", "Encrypted PDF cannot be previewed")
            if page_number > pdf.page_count:
                raise AppError(404, "PAGE_NOT_FOUND", "Document page not found")
            page = pdf.load_page(page_number - 1)
            rect = page.rect
            max_dim = max(rect.width, rect.height, 1.0)
            zoom = min(float(dpi) / 72.0, 2200.0 / max_dim)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            png_bytes = pix.tobytes("png")
    else:
        try:
            with Image.open(str(file_path)) as img:
                total_frames = getattr(img, "n_frames", 1)
                if page_number > total_frames:
                    raise AppError(404, "PAGE_NOT_FOUND", "Document page not found")
                if total_frames > 1:
                    img.seek(page_number - 1)
                frame = ImageOps.exif_transpose(img).convert("RGB")
                frame.thumbnail((2000, 2400), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                frame.save(buf, format="PNG")
                png_bytes = buf.getvalue()
        except AppError:
            raise
        except Exception as exc:
            raise AppError(422, "INVALID_FILE", "Could not decode image for preview") from exc

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- Metadata Editing & Review ---


def _check_optimistic_concurrency(doc: Document, expected_updated_at: datetime) -> None:
    if abs((doc.updated_at - expected_updated_at).total_seconds()) > 0.001:
        raise AppError(
            409,
            "CONCURRENT_MODIFICATION",
            "Document was modified by another request. Refresh and retry.",
        )


def _validate_student_visible_preconditions(doc: Document) -> None:
    if doc.group_name not in ("STUDENT", "DEPARTMENT") or doc.category not in STUDENT_ALLOWED_CATEGORIES:
        raise AppError(
            400,
            "STUDENT_VISIBILITY_INVALID",
            "Student visibility is only permitted for allowed student-eligible category documents",
        )
    if doc.sensitivity in ("CONFIDENTIAL", "UNKNOWN") or doc.category == "UFM":
        raise AppError(
            400,
            "STUDENT_VISIBILITY_DENIED",
            "Confidential, UFM, or unknown-sensitivity documents cannot be visible to students",
        )
    if doc.sensitivity_flags:
        raise AppError(
            400,
            "UNRESOLVED_SENSITIVITY_FLAGS",
            "Resolve sensitivity flags before granting student visibility",
        )
    if not doc.student_roll:
        raise AppError(
            400,
            "MISSING_STUDENT_ROLL",
            "A verified student_roll is required before granting student visibility",
        )
    if doc.status != "READY" or doc.active_version_id is None:
        raise AppError(
            400,
            "DOCUMENT_NOT_READY",
            "Document must be READY with an active version before granting student visibility",
        )


@documents_router.patch("/documents/{doc_id}/metadata", response_model=DocumentOut)
def update_metadata(
    doc_id: str,
    payload: MetadataUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentOut:
    target_id = parse_uuid(doc_id, "document_id")
    # Lock visible document first
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_edit_or_review(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to edit this document")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None
    _check_optimistic_concurrency(doc, payload.expected_updated_at)

    cat_groups = get_category_groups()
    changes: dict[str, dict[str, Any]] = {}
    identity_or_cat_changed = False

    if payload.title is not None and payload.title.strip() != doc.title:
        changes["title"] = {"old": doc.title, "new": payload.title.strip()}
        doc.title = payload.title.strip()

    if payload.category is not None:
        new_cat = payload.category.strip().upper()
        if new_cat not in cat_groups:
            raise AppError(400, "INVALID_CATEGORY", f"Unknown category '{new_cat}'")
        new_group = cat_groups[new_cat]
        if current_user.role == "FACULTY" and new_group != "FACULTY":
            raise AppError(403, "FORBIDDEN", "Faculty cannot reassign document outside FACULTY group")
        if new_cat != doc.category:
            changes["category"] = {"old": doc.category, "new": new_cat}
            changes["group"] = {"old": doc.group_name, "new": new_group}
            doc.category = new_cat
            doc.group_name = new_group
            identity_or_cat_changed = True
            if new_cat == "UFM":
                if doc.sensitivity != "CONFIDENTIAL":
                    changes["sensitivity"] = {"old": doc.sensitivity, "new": "CONFIDENTIAL"}
                doc.sensitivity = "CONFIDENTIAL"
                doc.student_visible = False

    if "student_roll" in payload.model_fields_set:
        norm_roll = normalize_roll(payload.student_roll)
        if norm_roll != doc.student_roll:
            changes["student_roll"] = {"old": doc.student_roll, "new": norm_roll}
            doc.student_roll = norm_roll
            identity_or_cat_changed = True

    if "document_date" in payload.model_fields_set and payload.document_date != doc.document_date:
        changes["document_date"] = {
            "old": doc.document_date.isoformat() if doc.document_date else None,
            "new": payload.document_date.isoformat() if payload.document_date else None,
        }
        doc.document_date = payload.document_date

    if "amount" in payload.model_fields_set:
        if payload.amount is not None:
            try:
                if not payload.amount.is_finite():
                    raise ValueError("non-finite")
            except (InvalidOperation, ValueError) as exc:
                raise AppError(400, "INVALID_AMOUNT", "Amount must be a finite decimal") from exc
        if payload.amount != doc.amount:
            changes["amount"] = {
                "old": str(doc.amount) if doc.amount is not None else None,
                "new": str(payload.amount) if payload.amount is not None else None,
            }
            doc.amount = payload.amount

    if "reference_number" in payload.model_fields_set:
        new_ref = payload.reference_number.strip() if payload.reference_number else None
        if new_ref != doc.reference_number:
            changes["reference_number"] = {"old": doc.reference_number, "new": new_ref}
            doc.reference_number = new_ref
            identity_or_cat_changed = True

    if payload.metadata is not None:
        merged_meta = dict(doc.metadata_json or {})
        merged_meta.update(payload.metadata)
        if merged_meta != (doc.metadata_json or {}):
            changes["metadata"] = {"old": doc.metadata_json or {}, "new": merged_meta}
            doc.metadata_json = merged_meta

    if identity_or_cat_changed and doc.student_visible:
        changes["student_visible"] = {"old": True, "new": False}
        doc.student_visible = False

    if changes:
        doc.updated_at = utcnow()
        reconcile_document_graph(db, doc, identity_or_category_changed=identity_or_cat_changed)
        record_audit(
            db,
            action="METADATA_UPDATED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc.id,
            version_id=doc.active_version_id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={
                "category": doc.category,
                "reason": payload.reason.strip(),
                "changes": changes,
            },
        )
        db.commit()
        db.refresh(doc)

    return serialize_document(db, doc)


@documents_router.post("/documents/{doc_id}/review", response_model=DocumentOut)
def review_document(
    doc_id: str,
    payload: ReviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentOut:
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_edit_or_review(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to review this document")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None
    _check_optimistic_concurrency(doc, payload.expected_updated_at)

    cat_groups = get_category_groups()
    changes: dict[str, dict[str, Any]] = {}
    invalidation_triggered = False

    if payload.category is not None:
        new_cat = payload.category.strip().upper()
        if new_cat not in cat_groups:
            raise AppError(400, "INVALID_CATEGORY", f"Unknown category '{new_cat}'")
        new_group = cat_groups[new_cat]
        if current_user.role == "FACULTY" and new_group != "FACULTY":
            raise AppError(403, "FORBIDDEN", "Faculty cannot reassign document outside FACULTY group")
        if new_cat != doc.category:
            changes["category"] = {"old": doc.category, "new": new_cat}
            changes["group"] = {"old": doc.group_name, "new": new_group}
            doc.category = new_cat
            doc.group_name = new_group
            invalidation_triggered = True

    if "student_roll" in payload.model_fields_set:
        norm_roll = normalize_roll(payload.student_roll)
        if norm_roll != doc.student_roll:
            changes["student_roll"] = {"old": doc.student_roll, "new": norm_roll}
            doc.student_roll = norm_roll
            invalidation_triggered = True

    if payload.clear_sensitivity_flags:
        require_admin(current_user)
        if doc.sensitivity_flags:
            changes["sensitivity_flags"] = {"old": list(doc.sensitivity_flags), "new": []}
            doc.sensitivity_flags = []

    if payload.sensitivity is not None:
        new_sens = payload.sensitivity.strip().upper()
        if new_sens not in SENSITIVITIES:
            raise AppError(400, "INVALID_SENSITIVITY", f"Invalid sensitivity '{new_sens}'")
        if new_sens != doc.sensitivity:
            if doc.sensitivity in ("CONFIDENTIAL", "UNKNOWN") or doc.category == "UFM" or new_sens == "CONFIDENTIAL":
                require_admin(current_user)
            if doc.category == "UFM" and new_sens != "CONFIDENTIAL":
                raise AppError(400, "UFM_MUST_BE_CONFIDENTIAL", "UFM documents must remain CONFIDENTIAL")
            changes["sensitivity"] = {"old": doc.sensitivity, "new": new_sens}
            doc.sensitivity = new_sens
            invalidation_triggered = True

    if doc.category == "UFM":
        doc.sensitivity = "CONFIDENTIAL"
        doc.student_visible = False

    if payload.status is not None:
        new_status = payload.status.strip().upper()
        if new_status not in ("READY", "NEEDS_REVIEW"):
            raise AppError(400, "INVALID_REVIEW_STATUS", "Review status must be READY or NEEDS_REVIEW")
        if new_status == "READY" and doc.active_version_id is None:
            raise AppError(400, "NO_ACTIVE_VERSION", "Cannot mark READY without an active version")
        if new_status != doc.status:
            changes["status"] = {"old": doc.status, "new": new_status}
            doc.status = new_status
            if new_status == "READY":
                doc.review_reasons = []

    if invalidation_triggered and doc.student_visible and payload.student_visible is not True:
        changes["student_visible"] = {"old": True, "new": False}
        doc.student_visible = False

    if payload.student_visible is not None:
        if payload.student_visible:
            if current_user.role not in ("ADMIN", "STAFF"):
                raise AppError(403, "FORBIDDEN", "Only ADMIN or STAFF may approve student visibility")
            _validate_student_visible_preconditions(doc)
        if payload.student_visible != doc.student_visible:
            changes["student_visible"] = {"old": doc.student_visible, "new": payload.student_visible}
            doc.student_visible = payload.student_visible
            if payload.student_visible:
                now = utcnow()
                doc.approved_by = current_user.id
                doc.approved_at = now
                doc.published_at = now
                doc.routing_status = "STUDENT_VISIBLE"
                doc.review_status = "APPROVED"
                target_student = (
                    db.get(User, doc.recipient_student_id)
                    if doc.recipient_student_id
                    else (
                        db.get(User, doc.owner_student_id)
                        if doc.owner_student_id
                        else resolve_student_by_roll(db, doc.student_roll)
                    )
                )
                if target_student is not None and target_student.role == "STUDENT":
                    doc.recipient_student_id = target_student.id
                    doc.owner_student_id = target_student.id
                    create_notification(
                        db,
                        user_id=target_student.id,
                        document_id=doc.id,
                        type="DOCUMENT_PUBLISHED",
                        title="New document available in My Documents",
                        message=f"'{doc.title}' ({doc.category}) has been approved and shared with you.",
                    )
            else:
                doc.routing_status = "WITHDRAWN"

    doc.updated_at = utcnow()
    reconcile_document_graph(
        db,
        doc,
        identity_or_category_changed=("category" in changes or "student_roll" in changes),
    )
    record_audit(
        db,
        action="REVIEWED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={
            "category": doc.category,
            "reason": payload.reason.strip(),
            "changes": changes,
        },
    )
    db.commit()
    db.refresh(doc)
    return serialize_document(db, doc)


# --- Revision Management ---


@documents_router.get("/documents/{doc_id}/versions", response_model=list[VersionOut])
def list_versions(
    doc_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[VersionOut]:
    doc = get_visible_document_or_404(
        db,
        current_user,
        parse_uuid(doc_id, "document_id"),
        include_archived=current_user.role == "ADMIN",
    )
    if current_user.role == "STUDENT":
        if doc.active_version_id is None:
            return []
        ver = db.get(DocumentVersion, doc.active_version_id)
        if ver is None:
            return []
        job = db.scalar(sa.select(Job).where(Job.version_id == ver.id))
        return [serialize_version(ver, job)]

    rows = db.execute(
        sa.select(DocumentVersion, Job)
        .outerjoin(Job, Job.version_id == DocumentVersion.id)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_number.desc())
    ).all()
    return [serialize_version(ver, job) for ver, job in rows]


@documents_router.post("/documents/{doc_id}/versions", status_code=202)
def upload_new_version(
    doc_id: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_manage_versions(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to upload revisions for this document")

    settings = get_settings()
    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None

    if doc.pending_version_id is not None:
        pending_job = db.scalar(sa.select(Job).where(Job.version_id == doc.pending_version_id))
        if pending_job is not None and pending_job.status in ACTIVE_JOB_STATUSES:
            raise AppError(
                409,
                "PENDING_VERSION_EXISTS",
                "A revision is already queued or processing for this document",
            )

    tmp_path: Path | None = None
    moved_rel_path: str | None = None
    try:
        tmp_path, safe_name, ext, mime_type, size_bytes, sha256_hex = _stage_uploaded_file(
            file,
            max_bytes=settings.max_file_bytes,
        )
        max_ver = db.scalar(
            sa.select(sa.func.coalesce(sa.func.max(DocumentVersion.version_number), 0)).where(
                DocumentVersion.document_id == doc.id
            )
        )
        next_ver_num = int(max_ver or 0) + 1
        version_id = uuid.uuid4()
        moved_rel_path = _move_staged_file(tmp_path, doc.id, version_id, ext)
        tmp_path = None

        ver = DocumentVersion(
            id=version_id,
            document_id=doc.id,
            version_number=next_ver_num,
            original_filename=safe_name,
            storage_path=moved_rel_path,
            mime_type=mime_type,
            size_bytes=size_bytes,
            sha256=sha256_hex,
            uploaded_by=current_user.id,
        )
        db.add(ver)
        db.flush()

        doc.pending_version_id = version_id
        doc.updated_at = utcnow()
        job = Job(version_id=version_id, status="QUEUED", progress=0)
        db.add(job)
        db.flush()

        record_audit(
            db,
            action="VERSION_CREATED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc.id,
            version_id=version_id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={
                "category": doc.category,
                "version_number": next_ver_num,
                "filename": safe_name,
                "sha256": sha256_hex,
            },
        )
        db.commit()
        return JSONResponse(
            status_code=202,
            content={
                "filename": safe_name,
                "document_id": str(doc.id),
                "version_id": str(version_id),
                "version_number": next_ver_num,
                "job_id": str(job.id),
                "status": "QUEUED",
            },
        )
    except Exception:
        db.rollback()
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if moved_rel_path is not None:
            resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
        raise
    finally:
        try:
            file.file.close()
        except Exception:
            pass


@documents_router.delete("/documents/{doc_id}/versions/{version_id}")
def delete_historical_version(
    doc_id: str,
    version_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_admin(current_user)
    target_doc_id = parse_uuid(doc_id, "document_id")
    target_ver_id = parse_uuid(version_id, "version_id")

    doc = db.scalar(sa.select(Document).where(Document.id == target_doc_id).with_for_update())
    if doc is None:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "Document not found")

    ver = db.scalar(
        sa.select(DocumentVersion).where(
            DocumentVersion.id == target_ver_id,
            DocumentVersion.document_id == doc.id,
        )
    )
    if ver is None:
        raise AppError(404, "VERSION_NOT_FOUND", "Document version not found")

    if doc.active_version_id == ver.id:
        raise AppError(409, "CANNOT_DELETE_ACTIVE_VERSION", "Cannot delete the active version")
    if doc.pending_version_id == ver.id:
        raise AppError(409, "CANNOT_DELETE_PENDING_VERSION", "Cannot delete a pending version")

    job = db.scalar(sa.select(Job).where(Job.version_id == ver.id).with_for_update())
    if job is not None and job.status in ACTIVE_JOB_STATUSES:
        raise AppError(409, "VERSION_PROCESSING", "Cannot delete a version while processing is active")

    storage_path = ver.storage_path
    ver_num = ver.version_number
    db.delete(ver)
    db.flush()
    prune_orphan_graph_rows(db)

    record_audit(
        db,
        action="VERSION_DELETED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=target_ver_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={"category": doc.category, "version_number": ver_num},
    )
    db.commit()
    safe_unlink_or_queue(db, storage_path)
    return {"deleted_version_id": str(target_ver_id), "document_id": str(doc.id)}


# --- Archive, Restore, Permanent Delete ---


@documents_router.post("/documents/{doc_id}/archive", response_model=DocumentOut)
def archive_document(
    doc_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentOut:
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_archive_or_restore(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to archive this document")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None
    now = utcnow()
    doc.archived_at = now
    doc.updated_at = now
    record_audit(
        db,
        action="DOCUMENT_ARCHIVED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={"category": doc.category},
    )
    db.commit()
    db.refresh(doc)
    return serialize_document(db, doc)


@documents_router.post("/documents/{doc_id}/restore", response_model=DocumentOut)
def restore_document(
    doc_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentOut:
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=True)
    if not can_archive_or_restore(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to restore this document")
    if doc.archived_at is None:
        raise AppError(409, "NOT_ARCHIVED", "Document is not archived")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None
    doc.archived_at = None
    doc.updated_at = utcnow()
    record_audit(
        db,
        action="DOCUMENT_RESTORED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={"category": doc.category},
    )
    db.commit()
    db.refresh(doc)
    return serialize_document(db, doc)


@documents_router.delete("/documents/{doc_id}")
def delete_document_permanently(
    doc_id: str,
    confirm: bool | None = Query(default=None),
    reason: str | None = Query(default=None),
    payload: DeleteDocumentRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_admin(current_user)
    effective_confirm = payload.confirm if payload is not None else bool(confirm)
    effective_reason = (payload.reason if payload is not None else (reason or "")).strip()

    if not effective_confirm:
        raise AppError(400, "CONFIRMATION_REQUIRED", "Explicit confirm=true is required for permanent deletion")
    if not effective_reason:
        raise AppError(400, "REASON_REQUIRED", "A deletion reason is required")

    target_id = parse_uuid(doc_id, "document_id")
    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    if doc is None:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "Document not found")

    versions = db.scalars(sa.select(DocumentVersion).where(DocumentVersion.document_id == doc.id)).all()
    storage_paths = [v.storage_path for v in versions]
    version_ids = [v.id for v in versions]

    # Cancel and fence any active worker jobs for this document's versions
    if version_ids:
        db.execute(
            sa.update(Job)
            .where(Job.version_id.in_(version_ids))
            .values(
                status="FAILED",
                lease_token=None,
                lease_until=None,
                error_code="DOCUMENT_DELETED",
                error_message="Document permanently deleted",
                updated_at=utcnow(),
            )
        )

    sensitivity_snap = doc.sensitivity
    owner_snap = doc.owner_id
    group_snap = doc.group_name
    category_snap = doc.category
    active_ver_snap = doc.active_version_id
    title_snap = doc.title
    active_filename_snap = next(
        (v.original_filename for v in versions if v.id == active_ver_snap),
        versions[0].original_filename if versions else None,
    )

    doc.student_visible = False
    doc.active_version_id = None
    doc.pending_version_id = None
    db.flush()

    db.delete(doc)
    db.flush()
    prune_orphan_graph_rows(db)

    delete_details: dict[str, Any] = {
        "category": category_snap,
        "reason": effective_reason,
        "deleted_version_count": len(storage_paths),
    }
    if sensitivity_snap != "CONFIDENTIAL" and category_snap != "UFM":
        delete_details["title"] = title_snap
        if active_filename_snap:
            delete_details["filename"] = active_filename_snap

    record_audit(
        db,
        action="DOCUMENT_DELETED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=target_id,
        version_id=active_ver_snap,
        sensitivity_snapshot=sensitivity_snap,
        owner_id_snapshot=owner_snap,
        group_snapshot=group_snap,
        details=delete_details,
    )
    db.commit()

    for rel_path in storage_paths:
        safe_unlink_or_queue(db, rel_path)

    return {"deleted_document_id": str(target_id), "deleted_versions": len(storage_paths)}
