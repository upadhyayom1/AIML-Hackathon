from __future__ import annotations

import calendar
import concurrent.futures
import csv
import io
import math
import re
import threading
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user, visible_audit_logs_filter, visible_documents
from app.db import (
    AppError,
    AuditLog,
    Document,
    DocumentEmbedding,
    DocumentPage,
    DocumentVersion,
    User,
    get_db,
    get_intelligence_callable,
    get_settings,
    normalize_roll,
    parse_uuid,
)

search_router = APIRouter(tags=["search"])
audit_router = APIRouter(tags=["audit"])

_SEMANTIC_SEMAPHORE = threading.BoundedSemaphore(value=2)
_MONTH_NAMES: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def parse_flexible_date(value: str) -> tuple[date, date] | None:
    """Parse ISO dates, day-first numeric dates, or month-year ranges."""
    s = value.strip()
    if not s:
        return None

    # ISO YYYY-MM-DD
    m_iso = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            dt = date(y, mo, d)
            return dt, dt
        except ValueError:
            return None

    # Day-first DD/MM/YYYY or DD-MM-YYYY
    m_dmy = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
    if m_dmy:
        d, mo, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        try:
            dt = date(y, mo, d)
            return dt, dt
        except ValueError:
            return None

    # YYYY-MM or YYYY/MM
    m_ym = re.fullmatch(r"(\d{4})[/-](\d{1,2})", s)
    if m_ym:
        y, mo = int(m_ym.group(1)), int(m_ym.group(2))
        if 1 <= mo <= 12:
            last_day = calendar.monthrange(y, mo)[1]
            return date(y, mo, 1), date(y, mo, last_day)
        return None

    # Month YYYY (e.g. "August 2025", "Aug 2025")
    m_mon = re.fullmatch(r"([A-Za-z]+)\s+(\d{4})", s)
    if m_mon:
        mon_num = _MONTH_NAMES.get(m_mon.group(1).lower())
        y = int(m_mon.group(2))
        if mon_num is not None and 1 <= y <= 9999:
            last_day = calendar.monthrange(y, mon_num)[1]
            return date(y, mon_num, 1), date(y, mon_num, last_day)

    return None


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula prefixes and convert cell values to safe UTF-8 strings."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        text = value.isoformat()
    elif isinstance(value, date):
        text = value.isoformat()
    else:
        text = str(value)

    stripped = text.lstrip(" ")
    if text and (text[0] in ("=", "+", "-", "@", "\t", "\r") or (stripped and stripped[0] in ("=", "+", "-", "@"))):
        return "'" + text
    return text


def _safe_snippet(text: str | None) -> str | None:
    if text is None:
        return None
    # Strip raw angle brackets to prevent accidental HTML rendering if displayed unescaped
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _validate_query_embedding(vec: Any) -> list[float] | None:
    if not isinstance(vec, list) or len(vec) != 384:
        return None
    floats: list[float] = []
    norm_sq = 0.0
    for x in vec:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(float(x)):
            return None
        fx = float(x)
        floats.append(fx)
        norm_sq += fx * fx
    if norm_sq <= 1e-12:
        return None
    return floats


def _compute_query_embedding(query_text: str) -> tuple[list[float] | None, str, str | None]:
    embed_fn = get_intelligence_callable("embed_query")
    if embed_fn is None:
        return None, "INTELLIGENCE_UNAVAILABLE", "Semantic search unavailable; returned lexical results"

    settings = get_settings()
    acquired = _SEMANTIC_SEMAPHORE.acquire(timeout=0.5)
    if not acquired:
        return None, "SEMANTIC_BUSY", "Semantic search busy; returned lexical results"
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(embed_fn, query_text[:1000])
            raw_vec = fut.result(timeout=settings.semantic_timeout_seconds)
        validated = _validate_query_embedding(raw_vec)
        if validated is None:
            return None, "INVALID_QUERY_EMBEDDING", "Semantic embedding invalid; returned lexical results"
        return validated, "OK", None
    except concurrent.futures.TimeoutError:
        return None, "SEMANTIC_TIMEOUT", "Semantic search timed out; returned lexical results"
    except Exception:
        return None, "SEMANTIC_ERROR", "Semantic search unavailable; returned lexical results"
    finally:
        _SEMANTIC_SEMAPHORE.release()


class SearchResultItem(BaseModel):
    document_id: str
    title: str
    category: str
    group: str
    sensitivity: str
    status: str
    student_roll: str | None
    document_date: date | None
    amount: str | None
    reference_number: str | None
    original_filename: str | None
    matched_page: int | None
    snippet: str | None
    score: float
    created_at: datetime


class SearchResponse(BaseModel):
    items: list[SearchResultItem]
    total: int
    limit: int
    offset: int
    semantic_requested: bool
    semantic_used: bool
    semantic_fallback: bool
    semantic_status: str
    semantic_message: str | None = None


def _build_prefix_tsquery(q_clean: str) -> str | None:
    tokens = re.findall(r"[A-Za-z0-9]{2,}", q_clean)
    if not tokens:
        return None
    return " & ".join(f"{tok}:*" for tok in tokens[:10])


def _extract_excerpt(text: str, needle: str, radius: int = 90) -> str:
    idx = text.lower().find(needle.lower())
    if idx < 0:
        return text[: radius * 2]
    start = max(0, idx - radius)
    end = min(len(text), idx + len(needle) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    matched = text[idx : idx + len(needle)]
    before = text[start:idx]
    after = text[idx + len(needle) : end]
    return f"{prefix}{before}[[MATCH]]{matched}[[/MATCH]]{after}{suffix}"


def _execute_search(
    db: Session,
    user: User,
    *,
    q: str | None,
    category: str | None,
    group: str | None,
    date_from: str | None,
    date_to: str | None,
    amount_min: Decimal | None,
    amount_max: Decimal | None,
    roll: str | None,
    filename: str | None,
    reference_number: str | None,
    status: str | None,
    semantic: bool,
    sort: str,
    limit: int,
    offset: int,
    include_archived: bool = False,
) -> SearchResponse:
    allow_archived = include_archived and user.role == "ADMIN"
    base_filters: list[sa.ColumnElement[bool]] = [
        visible_documents(user, include_archived=allow_archived),
        Document.active_version_id.is_not(None),
    ]

    if category:
        base_filters.append(Document.category == category.strip().upper())
    if group:
        base_filters.append(Document.group_name == group.strip().upper())
    if status:
        base_filters.append(Document.status == status.strip().upper())
    if roll:
        norm_roll = normalize_roll(roll)
        if norm_roll:
            base_filters.append(Document.student_roll == norm_roll)
    if filename:
        base_filters.append(DocumentVersion.original_filename.ilike(f"%{filename.strip()}%"))
    if reference_number:
        base_filters.append(Document.reference_number.ilike(f"%{reference_number.strip()}%"))
    if date_from:
        parsed_from = parse_flexible_date(date_from)
        if parsed_from is None:
            raise AppError(400, "INVALID_DATE_FROM", f"Could not parse date_from '{date_from}'")
        base_filters.append(Document.document_date >= parsed_from[0])
    if date_to:
        parsed_to = parse_flexible_date(date_to)
        if parsed_to is None:
            raise AppError(400, "INVALID_DATE_TO", f"Could not parse date_to '{date_to}'")
        base_filters.append(Document.document_date <= parsed_to[1])
    if amount_min is not None:
        base_filters.append(Document.amount >= amount_min)
    if amount_max is not None:
        base_filters.append(Document.amount <= amount_max)

    # Fetch authorized filtered candidate documents first (before ranking/pagination)
    doc_rows = db.execute(
        sa.select(Document, DocumentVersion.original_filename)
        .join(DocumentVersion, DocumentVersion.id == Document.active_version_id)
        .where(*base_filters)
    ).all()

    if not doc_rows:
        return SearchResponse(
            items=[],
            total=0,
            limit=limit,
            offset=offset,
            semantic_requested=semantic,
            semantic_used=False,
            semantic_fallback=False,
            semantic_status="SKIPPED" if not semantic else "NO_CANDIDATES",
        )

    doc_map: dict[uuid.UUID, tuple[Document, str]] = {d.id: (d, fname) for d, fname in doc_rows}
    version_to_doc: dict[uuid.UUID, uuid.UUID] = {
        d.active_version_id: d.id for d, _ in doc_rows if d.active_version_id is not None
    }
    authorized_version_ids = list(version_to_doc.keys())

    q_clean = q.strip() if q else ""
    semantic_used = False
    semantic_fallback = False
    semantic_status = "NOT_REQUESTED"
    semantic_message: str | None = None

    # No text query -> filter-only listing with requested sorting
    if not q_clean:
        if semantic:
            semantic_status = "EMPTY_QUERY"
        ordered = list(doc_rows)
        if sort == "date_desc":
            ordered.sort(key=lambda r: (r[0].document_date or date.min, r[0].created_at), reverse=True)
        elif sort == "date_asc":
            ordered.sort(key=lambda r: (r[0].document_date or date.max, r[0].created_at))
        else:
            ordered.sort(key=lambda r: r[0].created_at, reverse=True)

        total = len(ordered)
        sliced = ordered[offset : offset + limit]
        return SearchResponse(
            items=[
                SearchResultItem(
                    document_id=str(d.id),
                    title=d.title,
                    category=d.category,
                    group=d.group_name,
                    sensitivity=d.sensitivity,
                    status=d.status,
                    student_roll=d.student_roll,
                    document_date=d.document_date,
                    amount=str(d.amount) if d.amount is not None else None,
                    reference_number=d.reference_number,
                    original_filename=fname,
                    matched_page=None,
                    snippet=None,
                    score=1.0,
                    created_at=d.created_at,
                )
                for d, fname in sliced
            ],
            total=total,
            limit=limit,
            offset=offset,
            semantic_requested=semantic,
            semantic_used=False,
            semantic_fallback=False,
            semantic_status=semantic_status,
        )

    # Lexical search: PostgreSQL FTS over authorized active pages + prefix/substring fallback
    tsq = sa.func.websearch_to_tsquery("simple", q_clean)
    prefix_expr = _build_prefix_tsquery(q_clean)
    if prefix_expr is not None:
        prefix_tsq = sa.func.to_tsquery("simple", prefix_expr)
        combined_tsq = sa.or_(DocumentPage.search_vector.op("@@")(tsq), DocumentPage.search_vector.op("@@")(prefix_tsq))
        rank_expr = sa.func.greatest(
            sa.func.ts_rank_cd(DocumentPage.search_vector, tsq),
            sa.func.ts_rank_cd(DocumentPage.search_vector, prefix_tsq) * 0.85,
        )
        headline_tsq = sa.case(
            (DocumentPage.search_vector.op("@@")(tsq), tsq),
            else_=prefix_tsq,
        )
    else:
        combined_tsq = DocumentPage.search_vector.op("@@")(tsq)
        rank_expr = sa.func.ts_rank_cd(DocumentPage.search_vector, tsq)
        headline_tsq = tsq

    headline_expr = sa.func.ts_headline(
        "simple",
        DocumentPage.text,
        headline_tsq,
        "StartSel=[[MATCH]], StopSel=[[/MATCH]], MaxWords=35, MinWords=10, ShortWord=3",
    )

    fts_rows = db.execute(
        sa.select(
            DocumentPage.version_id,
            DocumentPage.page_number,
            rank_expr.label("fts_rank"),
            headline_expr.label("headline"),
        )
        .where(
            DocumentPage.version_id.in_(authorized_version_ids),
            combined_tsq,
        )
        .order_by(rank_expr.desc(), DocumentPage.page_number.asc())
    ).all()

    lex_best: dict[uuid.UUID, tuple[float, int | None, str | None]] = {}
    for row in fts_rows:
        did = version_to_doc.get(row.version_id)
        if did is None:
            continue
        score_val = float(row.fts_rank or 0.0)
        if did not in lex_best or score_val > lex_best[did][0]:
            lex_best[did] = (score_val, int(row.page_number), _safe_snippet(row.headline))

    # Substring fallback on OCR page text when query didn't match tokenized FTS
    like_pat = f"%{q_clean}%"
    if len(q_clean) >= 2:
        substr_rows = db.execute(
            sa.select(DocumentPage.version_id, DocumentPage.page_number, DocumentPage.text)
            .where(
                DocumentPage.version_id.in_(authorized_version_ids),
                DocumentPage.text.ilike(like_pat),
            )
            .order_by(DocumentPage.page_number.asc())
            .limit(100)
        ).all()
        for row in substr_rows:
            did = version_to_doc.get(row.version_id)
            if did is None or did in lex_best:
                continue
            lex_best[did] = (0.25, int(row.page_number), _safe_snippet(_extract_excerpt(row.text or "", q_clean)))

    # Metadata / filename / title / flexible-date matching over authorized candidates
    q_date_range = parse_flexible_date(q_clean)
    meta_match_ids = db.scalars(
        sa.select(Document.id)
        .join(DocumentVersion, DocumentVersion.id == Document.active_version_id)
        .where(
            Document.id.in_(list(doc_map.keys())),
            sa.or_(
                Document.title.ilike(like_pat),
                DocumentVersion.original_filename.ilike(like_pat),
                Document.reference_number.ilike(like_pat),
                Document.student_roll.ilike(like_pat),
                sa.cast(Document.metadata_json, sa.Text).ilike(like_pat),
                (
                    sa.or_(
                        sa.and_(
                            Document.document_date >= q_date_range[0],
                            Document.document_date <= q_date_range[1],
                        ),
                        Document.metadata_json["document_date_partial"].astext
                        == f"{q_date_range[0].year:04d}-{q_date_range[0].month:02d}",
                    )
                    if q_date_range is not None
                    else sa.false()
                ),
            ),
        )
    ).all()

    for did in meta_match_ids:
        doc_obj, fname = doc_map[did]
        if did in lex_best:
            old_score, pnum, snip = lex_best[did]
            lex_best[did] = (old_score + 0.5, pnum, snip)
        else:
            matched_page: int | None = None
            snippet_text: str | None = None

            # Highlight matched date in OCR page text (or metadata summary) for flexible date searches
            if q_date_range is not None:
                date_needles: list[str] = []
                if doc_obj.document_date is not None:
                    d_val = doc_obj.document_date
                    date_needles.extend(
                        [
                            d_val.isoformat(),
                            d_val.strftime("%d/%m/%Y"),
                            d_val.strftime("%d-%m-%Y"),
                            f"{d_val.day} {d_val.strftime('%B %Y')}",
                            f"{d_val.day} {d_val.strftime('%b %Y')}",
                            d_val.strftime("%B %Y"),
                        ]
                    )
                elif isinstance(doc_obj.metadata_json, dict) and doc_obj.metadata_json.get("document_date_partial"):
                    date_needles.append(str(doc_obj.metadata_json["document_date_partial"]))
                date_needles.append(q_clean)

                if doc_obj.active_version_id is not None:
                    page_rows = db.execute(
                        sa.select(DocumentPage.page_number, DocumentPage.text)
                        .where(DocumentPage.version_id == doc_obj.active_version_id)
                        .order_by(DocumentPage.page_number.asc())
                    ).all()
                    for prow in page_rows:
                        ptext = prow.text or ""
                        lower_p = ptext.lower()
                        for needle in date_needles:
                            if needle and needle.lower() in lower_p:
                                matched_page = int(prow.page_number)
                                snippet_text = _extract_excerpt(ptext, needle)
                                break
                        if snippet_text is not None:
                            break

                if snippet_text is None:
                    date_display = (
                        doc_obj.document_date.isoformat()
                        if doc_obj.document_date is not None
                        else str((doc_obj.metadata_json or {}).get("document_date_partial") or q_clean)
                    )
                    snippet_text = f"Matched document date: [[MATCH]]{date_display}[[/MATCH]] — {doc_obj.title}"

            if snippet_text is None:
                # Highlight matching substring in title, filename, reference_number, or student_roll
                for candidate in (doc_obj.title, fname, doc_obj.reference_number, doc_obj.student_roll):
                    if candidate and q_clean.lower() in candidate.lower():
                        snippet_text = f"Matched metadata: {_extract_excerpt(candidate, q_clean, radius=60)}"
                        break
                if snippet_text is None:
                    snippet_text = f"Matched metadata/filename: {fname} — {doc_obj.title}"

            lex_best[did] = (0.5, matched_page, _safe_snippet(snippet_text))

    # Semantic search (pgvector cosine distance on authorized embeddings)
    sem_best: dict[uuid.UUID, tuple[float, int | None, str | None]] = {}
    if semantic:
        q_vec, semantic_status, semantic_message = _compute_query_embedding(q_clean)
        if q_vec is not None:
            semantic_used = True
            dist_expr = DocumentEmbedding.embedding.cosine_distance(q_vec)
            sem_rows = db.execute(
                sa.select(
                    DocumentEmbedding.version_id,
                    DocumentEmbedding.page_number,
                    DocumentEmbedding.text,
                    dist_expr.label("dist"),
                )
                .where(DocumentEmbedding.version_id.in_(authorized_version_ids))
                .order_by(dist_expr.asc())
                .limit(200)
            ).all()
            for row in sem_rows:
                did = version_to_doc.get(row.version_id)
                if did is None:
                    continue
                sim = max(0.0, 1.0 - float(row.dist))
                if sim < 0.18:
                    continue
                if did not in sem_best or sim > sem_best[did][0]:
                    excerpt = (row.text or "")[:220]
                    sem_best[did] = (sim, int(row.page_number), _safe_snippet(excerpt))
        else:
            semantic_fallback = True

    # Combine lexical + semantic via Reciprocal Rank Fusion (RRF)
    lex_ranked = sorted(lex_best.items(), key=lambda kv: kv[1][0], reverse=True)
    lex_rank_pos = {did: idx + 1 for idx, (did, _) in enumerate(lex_ranked)}

    sem_ranked = sorted(sem_best.items(), key=lambda kv: kv[1][0], reverse=True)
    sem_rank_pos = {did: idx + 1 for idx, (did, _) in enumerate(sem_ranked)}

    matched_ids = set(lex_rank_pos.keys()) | set(sem_rank_pos.keys())
    scored_results: list[tuple[float, Document, str, int | None, str | None]] = []
    rrf_k = 60.0
    for did in matched_ids:
        doc_obj, fname = doc_map[did]
        rrf_score = 0.0
        if did in lex_rank_pos:
            rrf_score += 1.0 / (rrf_k + lex_rank_pos[did])
        if did in sem_rank_pos:
            rrf_score += 1.0 / (rrf_k + sem_rank_pos[did])

        if did in lex_best and lex_best[did][2]:
            matched_page, snippet = lex_best[did][1], lex_best[did][2]
        elif did in sem_best:
            matched_page, snippet = sem_best[did][1], sem_best[did][2]
        else:
            matched_page, snippet = None, None

        scored_results.append((rrf_score, doc_obj, fname, matched_page, snippet))

    if sort == "date_desc":
        scored_results.sort(key=lambda x: (x[1].document_date or date.min, x[0]), reverse=True)
    elif sort == "date_asc":
        scored_results.sort(key=lambda x: (x[1].document_date or date.max, -x[0]))
    elif sort == "created_desc":
        scored_results.sort(key=lambda x: (x[1].created_at, x[0]), reverse=True)
    else:
        scored_results.sort(key=lambda x: (x[0], x[1].created_at), reverse=True)

    total = len(scored_results)
    sliced = scored_results[offset : offset + limit]
    items = [
        SearchResultItem(
            document_id=str(d.id),
            title=d.title,
            category=d.category,
            group=d.group_name,
            sensitivity=d.sensitivity,
            status=d.status,
            student_roll=d.student_roll,
            document_date=d.document_date,
            amount=str(d.amount) if d.amount is not None else None,
            reference_number=d.reference_number,
            original_filename=fname,
            matched_page=mpage,
            snippet=snip,
            score=round(sc, 6),
            created_at=d.created_at,
        )
        for sc, d, fname, mpage, snip in sliced
    ]

    return SearchResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        semantic_requested=semantic,
        semantic_used=semantic_used,
        semantic_fallback=semantic_fallback,
        semantic_status=semantic_status,
        semantic_message=semantic_message,
    )


@search_router.get("/search", response_model=SearchResponse)
def search_documents(
    q: str | None = Query(default=None),
    category: str | None = Query(default=None),
    group: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    amount_min: Decimal | None = Query(default=None),
    amount_max: Decimal | None = Query(default=None),
    roll: str | None = Query(default=None),
    filename: str | None = Query(default=None),
    reference_number: str | None = Query(default=None),
    status: str | None = Query(default=None),
    semantic: bool = Query(default=False),
    sort: str = Query(default="relevance"),
    include_archived: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchResponse:
    return _execute_search(
        db,
        current_user,
        q=q,
        category=category,
        group=group,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        roll=roll,
        filename=filename,
        reference_number=reference_number,
        status=status,
        semantic=semantic,
        sort=sort,
        limit=limit,
        offset=offset,
        include_archived=include_archived,
    )


@search_router.get("/search/export")
def export_search_csv(
    q: str | None = Query(default=None),
    category: str | None = Query(default=None),
    group: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    amount_min: Decimal | None = Query(default=None),
    amount_max: Decimal | None = Query(default=None),
    roll: str | None = Query(default=None),
    filename: str | None = Query(default=None),
    reference_number: str | None = Query(default=None),
    status: str | None = Query(default=None),
    semantic: bool = Query(default=False),
    sort: str = Query(default="relevance"),
    include_archived: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    result = _execute_search(
        db,
        current_user,
        q=q,
        category=category,
        group=group,
        date_from=date_from,
        date_to=date_to,
        amount_min=amount_min,
        amount_max=amount_max,
        roll=roll,
        filename=filename,
        reference_number=reference_number,
        status=status,
        semantic=semantic,
        sort=sort,
        limit=5000,
        offset=0,
        include_archived=include_archived,
    )

    def _generate_csv():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "document_id",
                "title",
                "category",
                "group",
                "sensitivity",
                "status",
                "student_roll",
                "document_date",
                "amount",
                "reference_number",
                "original_filename",
                "matched_page",
                "score",
                "created_at",
            ]
        )
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)

        for item in result.items:
            writer.writerow(
                [
                    sanitize_csv_cell(item.document_id),
                    sanitize_csv_cell(item.title),
                    sanitize_csv_cell(item.category),
                    sanitize_csv_cell(item.group),
                    sanitize_csv_cell(item.sensitivity),
                    sanitize_csv_cell(item.status),
                    sanitize_csv_cell(item.student_roll),
                    sanitize_csv_cell(item.document_date),
                    sanitize_csv_cell(item.amount),
                    sanitize_csv_cell(item.reference_number),
                    sanitize_csv_cell(item.original_filename),
                    sanitize_csv_cell(item.matched_page),
                    sanitize_csv_cell(item.score),
                    sanitize_csv_cell(item.created_at),
                ]
            )
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)

    return StreamingResponse(
        _generate_csv(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="campusvault-search-export.csv"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# --- Audit Retrieval & Export ---


class AuditLogOut(BaseModel):
    id: str
    actor_id: str | None
    actor_label: str
    action: str
    document_id: str | None
    version_id: str | None
    sensitivity_snapshot: str | None
    details: dict[str, Any]
    created_at: datetime


class AuditListResponse(BaseModel):
    items: list[AuditLogOut]
    total: int
    limit: int
    offset: int


def _query_audit_logs(
    db: Session,
    user: User,
    *,
    action: str | None,
    document_id: str | None,
    actor_id: str | None,
    date_from: str | None,
    date_to: str | None,
    limit: int,
    offset: int,
) -> tuple[list[AuditLog], int]:
    if user.role not in ("ADMIN", "STAFF"):
        raise AppError(403, "FORBIDDEN", "Audit logs are restricted to ADMIN and STAFF")

    filters: list[sa.ColumnElement[bool]] = [visible_audit_logs_filter(user)]
    if action:
        filters.append(AuditLog.action == action.strip().upper())
    if document_id:
        filters.append(AuditLog.document_id == parse_uuid(document_id, "document_id"))
    if actor_id:
        filters.append(AuditLog.actor_id == parse_uuid(actor_id, "actor_id"))
    if date_from:
        parsed_from = parse_flexible_date(date_from)
        if parsed_from is None:
            raise AppError(400, "INVALID_DATE_FROM", f"Could not parse date_from '{date_from}'")
        filters.append(sa.func.date(AuditLog.created_at) >= parsed_from[0])
    if date_to:
        parsed_to = parse_flexible_date(date_to)
        if parsed_to is None:
            raise AppError(400, "INVALID_DATE_TO", f"Could not parse date_to '{date_to}'")
        filters.append(sa.func.date(AuditLog.created_at) <= parsed_to[1])

    total = db.scalar(sa.select(sa.func.count(AuditLog.id)).where(*filters)) or 0
    rows = db.scalars(
        sa.select(AuditLog)
        .where(*filters)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), int(total)


@audit_router.get("/audit", response_model=AuditListResponse)
def list_audit_logs(
    action: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    actor_id: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuditListResponse:
    rows, total = _query_audit_logs(
        db,
        current_user,
        action=action,
        document_id=document_id,
        actor_id=actor_id,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
        offset=offset,
    )
    return AuditListResponse(
        items=[
            AuditLogOut(
                id=str(r.id),
                actor_id=str(r.actor_id) if r.actor_id else None,
                actor_label=r.actor_label,
                action=r.action,
                document_id=str(r.document_id) if r.document_id else None,
                version_id=str(r.version_id) if r.version_id else None,
                sensitivity_snapshot=r.sensitivity_snapshot,
                details=dict(r.details or {}),
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@audit_router.get("/audit/export")
def export_audit_csv(
    action: str | None = Query(default=None),
    document_id: str | None = Query(default=None),
    actor_id: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    rows, _ = _query_audit_logs(
        db,
        current_user,
        action=action,
        document_id=document_id,
        actor_id=actor_id,
        date_from=date_from,
        date_to=date_to,
        limit=5000,
        offset=0,
    )

    def _generate():
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "created_at",
                "actor_id",
                "actor_label",
                "action",
                "document_id",
                "version_id",
                "sensitivity_snapshot",
                "details",
            ]
        )
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate(0)

        for r in rows:
            writer.writerow(
                [
                    sanitize_csv_cell(r.id),
                    sanitize_csv_cell(r.created_at),
                    sanitize_csv_cell(r.actor_id),
                    sanitize_csv_cell(r.actor_label),
                    sanitize_csv_cell(r.action),
                    sanitize_csv_cell(r.document_id),
                    sanitize_csv_cell(r.version_id),
                    sanitize_csv_cell(r.sensitivity_snapshot),
                    sanitize_csv_cell(r.details),
                ]
            )
            yield buf.getvalue()
            buf.seek(0)
            buf.truncate(0)

    return StreamingResponse(
        _generate(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="campusvault-audit-export.csv"',
            "X-Content-Type-Options": "nosniff",
        },
    )
