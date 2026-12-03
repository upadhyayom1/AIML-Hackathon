from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import (
    can_edit_or_review,
    get_current_user,
    get_visible_document_or_404,
    require_admin,
    visible_documents,
)
from app.db import (
    STUDENT_ALLOWED_CATEGORIES,
    AppError,
    Document,
    DocumentVersion,
    Job,
    User,
    get_category_groups,
    get_db,
    get_settings,
    normalize_roll,
    parse_uuid,
    record_audit,
    utcnow,
)
from app.documents import (
    VersionOut,
    _move_staged_file,
    _sanitize_filename,
    _stage_uploaded_file,
    _validate_student_visible_preconditions,
    resolve_storage_file,
    serialize_version,
)
from app.graph import reconcile_document_graph
from app.notifications import create_notification, notify_department_staff
from app.routing import apply_initial_upload_routing, resolve_student_by_roll

routing_router = APIRouter(tags=["routing"])


# --- Schemas ---


class StudentDirectoryItem(BaseModel):
    id: str
    username: str
    display_name: str
    roll_number: str | None
    identity_verified: bool
    active: bool


class RoutingDocumentOut(BaseModel):
    id: str
    title: str
    filename: str
    category: str
    group: str
    sensitivity: str
    status: str
    student_roll: str | None
    student_name: str | None
    uploaded_by: str | None
    uploader_name: str | None
    uploader_role: str | None
    owner_student_id: str | None
    recipient_student_id: str | None
    intended_recipient_type: str
    submission_type: str
    routing_status: str
    review_status: str
    review_remarks: str | None
    internal_remarks: str | None
    assigned_reviewer_id: str | None
    assigned_reviewer_name: str | None
    approved_by: str | None
    approved_at: datetime | None
    published_at: datetime | None
    student_visible: bool
    detected_student_rolls: list[str]
    review_reasons: list[Any]
    active_version_id: str | None
    pending_version_id: str | None
    version_count: int
    is_new: bool
    created_at: datetime
    updated_at: datetime


class StudentSubmissionOut(BaseModel):
    id: str
    title: str
    filename: str
    category: str
    submission_type: str
    intended_recipient_type: str
    routing_status: str
    review_status: str
    review_remarks: str | None
    student_roll: str | None
    student_visible: bool
    ai_status: str
    versions: list[VersionOut]
    created_at: datetime
    updated_at: datetime


class RoutingSummaryOut(BaseModel):
    incoming_submissions: int
    pending_reviews: int
    published_student_documents: int
    unassigned_documents: int
    correction_requests: int


class StudentSummaryOut(BaseModel):
    my_documents: int
    my_submissions: int
    pending_corrections: int
    new_documents: int
    unread_notifications: int


class AssignStudentRequest(BaseModel):
    student_id: str | None = None
    student_roll: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=1, max_length=500)
    approve_publication: bool = False


class PublishDocumentRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    student_id: str | None = None
    student_roll: str | None = Field(default=None, max_length=64)


class WithdrawDocumentRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class SubmissionReviewRequest(BaseModel):
    action: str  # APPROVE | REJECT | REQUEST_CORRECTION | UNDER_REVIEW
    remarks: str | None = Field(default=None, max_length=1000)
    internal_remarks: str | None = Field(default=None, max_length=1000)
    category: str | None = None
    publish_to_student: bool = False
    assigned_reviewer_id: str | None = None


# --- Helpers ---


def _require_dept_reviewer(user: User) -> None:
    if not user.active or user.role not in ("ADMIN", "STAFF"):
        raise AppError(403, "FORBIDDEN", "Department staff or administrator privileges required")


def _require_student(user: User) -> None:
    if not user.active or user.role != "STUDENT":
        raise AppError(403, "FORBIDDEN", "Student account privileges required")


def _serialize_routing_doc(
    db: Session,
    doc: Document,
    *,
    include_internal_remarks: bool = True,
) -> RoutingDocumentOut:
    student_user: User | None = None
    target_sid = doc.recipient_student_id or doc.owner_student_id
    if target_sid is not None:
        student_user = db.get(User, target_sid)
    elif doc.student_roll:
        student_user = resolve_student_by_roll(db, doc.student_roll)

    uploader_user = db.get(User, doc.uploaded_by) if doc.uploaded_by else db.get(User, doc.owner_id)
    reviewer_user = db.get(User, doc.assigned_reviewer_id) if doc.assigned_reviewer_id else None

    versions = db.scalars(
        sa.select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_number.desc())
    ).all()
    latest_ver = versions[0] if versions else None
    filename = latest_ver.original_filename if latest_ver else doc.title

    is_new = bool(
        doc.student_visible
        and doc.published_at is not None
        and doc.published_at >= utcnow() - timedelta(days=7)
    )

    return RoutingDocumentOut(
        id=str(doc.id),
        title=doc.title,
        filename=filename,
        category=doc.category,
        group=doc.group_name,
        sensitivity=doc.sensitivity,
        status=doc.status,
        student_roll=doc.student_roll,
        student_name=student_user.display_name if student_user else None,
        uploaded_by=str(doc.uploaded_by or doc.owner_id),
        uploader_name=uploader_user.display_name if uploader_user else None,
        uploader_role=doc.uploader_role or (uploader_user.role if uploader_user else None),
        owner_student_id=str(doc.owner_student_id) if doc.owner_student_id else None,
        recipient_student_id=str(doc.recipient_student_id) if doc.recipient_student_id else None,
        intended_recipient_type=doc.intended_recipient_type,
        submission_type=doc.submission_type,
        routing_status=doc.routing_status,
        review_status=doc.review_status,
        review_remarks=doc.review_remarks,
        internal_remarks=doc.internal_remarks if include_internal_remarks else None,
        assigned_reviewer_id=str(doc.assigned_reviewer_id) if doc.assigned_reviewer_id else None,
        assigned_reviewer_name=reviewer_user.display_name if reviewer_user else None,
        approved_by=str(doc.approved_by) if doc.approved_by else None,
        approved_at=doc.approved_at,
        published_at=doc.published_at,
        student_visible=bool(doc.student_visible),
        detected_student_rolls=list(doc.detected_student_rolls or []),
        review_reasons=list(doc.review_reasons or []),
        active_version_id=str(doc.active_version_id) if doc.active_version_id else None,
        pending_version_id=str(doc.pending_version_id) if doc.pending_version_id else None,
        version_count=len(versions),
        is_new=is_new,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _serialize_student_submission(db: Session, doc: Document) -> StudentSubmissionOut:
    rows = db.execute(
        sa.select(DocumentVersion, Job)
        .outerjoin(Job, Job.version_id == DocumentVersion.id)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_number.desc())
    ).all()
    versions = [serialize_version(ver, job) for ver, job in rows]
    latest_filename = rows[0][0].original_filename if rows else doc.title
    return StudentSubmissionOut(
        id=str(doc.id),
        title=doc.title,
        filename=latest_filename,
        category=doc.category,
        submission_type=doc.submission_type,
        intended_recipient_type=doc.intended_recipient_type,
        routing_status=doc.routing_status,
        review_status=doc.review_status,
        review_remarks=doc.review_remarks,
        student_roll=doc.student_roll,
        student_visible=bool(doc.student_visible),
        ai_status=doc.status,
        versions=versions,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


# --- Student Portal Endpoints ---


@routing_router.get("/student/summary", response_model=StudentSummaryOut)
def get_student_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StudentSummaryOut:
    _require_student(current_user)
    from app.db import Notification

    my_docs = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(visible_documents(current_user))
        )
        or 0
    )
    new_docs = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                visible_documents(current_user),
                Document.published_at.is_not(None),
                Document.published_at >= utcnow() - timedelta(days=7),
            )
        )
        or 0
    )
    my_subs = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                Document.archived_at.is_(None),
                Document.owner_student_id == current_user.id,
                Document.submission_type.in_(("STUDENT_TO_DEPARTMENT", "STUDENT_SELF")),
            )
        )
        or 0
    )
    pending_corrections = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                Document.archived_at.is_(None),
                Document.owner_student_id == current_user.id,
                Document.submission_type.in_(("STUDENT_TO_DEPARTMENT", "STUDENT_SELF")),
                Document.review_status == "NEEDS_CORRECTION",
            )
        )
        or 0
    )
    unread_notifs = int(
        db.scalar(
            sa.select(sa.func.count(Notification.id)).where(
                Notification.user_id == current_user.id,
                Notification.is_read.is_(False),
            )
        )
        or 0
    )
    return StudentSummaryOut(
        my_documents=my_docs,
        my_submissions=my_subs,
        pending_corrections=pending_corrections,
        new_documents=new_docs,
        unread_notifications=unread_notifs,
    )


@routing_router.get("/student/documents", response_model=list[RoutingDocumentOut])
def list_student_documents(
    category: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RoutingDocumentOut]:
    _require_student(current_user)
    stmt = sa.select(Document).where(visible_documents(current_user))
    if category:
        stmt = stmt.where(Document.category == category.strip().upper())
    docs = db.scalars(stmt.order_by(Document.published_at.desc().nullslast(), Document.updated_at.desc())).all()
    return [_serialize_routing_doc(db, d, include_internal_remarks=False) for d in docs]


@routing_router.get("/student/submissions", response_model=list[StudentSubmissionOut])
def list_student_submissions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[StudentSubmissionOut]:
    _require_student(current_user)
    docs = db.scalars(
        sa.select(Document)
        .where(
            Document.archived_at.is_(None),
            Document.owner_student_id == current_user.id,
            Document.submission_type.in_(("STUDENT_TO_DEPARTMENT", "STUDENT_SELF")),
        )
        .order_by(Document.updated_at.desc())
    ).all()
    return [_serialize_student_submission(db, d) for d in docs]


@routing_router.post("/student/submissions", status_code=202)
def create_student_submission(
    file: UploadFile = File(...),
    category: str | None = Form(default=None),
    intended_recipient: str = Form(default="DEPARTMENT"),
    title: str | None = Form(default=None),
    notes: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    _require_student(current_user)
    if not normalize_roll(current_user.roll_number):
        raise AppError(400, "ROLL_NUMBER_REQUIRED", "Your student account requires a roll number before submitting documents")

    settings = get_settings()
    cat_groups = get_category_groups()
    chosen_cat = "UNKNOWN"
    chosen_group = "STUDENT"
    if category and category.strip():
        cand = category.strip().upper()
        if cand in STUDENT_ALLOWED_CATEGORIES and cand in cat_groups:
            chosen_cat = cand
            chosen_group = cat_groups[cand]

    tmp_path: Path | None = None
    moved_rel_path: str | None = None
    try:
        tmp_path, safe_name, ext, mime_type, size_bytes, sha256_hex = _stage_uploaded_file(
            file,
            max_bytes=settings.max_file_bytes,
        )
        doc_id = uuid.uuid4()
        version_id = uuid.uuid4()
        moved_rel_path = _move_staged_file(tmp_path, doc_id, version_id, ext)
        tmp_path = None

        doc_title = (title or "").strip()[:300] or Path(safe_name).stem or safe_name
        meta: dict[str, Any] = {}
        if chosen_cat != "UNKNOWN":
            meta["submitted_category"] = chosen_cat
        if notes and notes.strip():
            meta["student_notes"] = notes.strip()[:500]

        doc = Document(
            id=doc_id,
            owner_id=current_user.id,
            category=chosen_cat,
            group_name=chosen_group,
            title=doc_title,
            sensitivity="UNKNOWN",
            status="PROCESSING",
            metadata_json=meta,
            student_visible=False,
        )
        apply_initial_upload_routing(
            db,
            doc,
            current_user,
            intended_recipient_type=intended_recipient,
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
            action="STUDENT_SUBMISSION_CREATED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc_id,
            version_id=version_id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=current_user.id,
            group_snapshot=doc.group_name,
            details={
                "filename": safe_name,
                "student_roll": doc.student_roll,
                "submission_type": doc.submission_type,
                "intended_recipient_type": doc.intended_recipient_type,
                "category": chosen_cat,
            },
        )
        if doc.submission_type == "STUDENT_TO_DEPARTMENT":
            notify_department_staff(
                db,
                document_id=doc_id,
                type="SUBMISSION_RECEIVED",
                title="New student submission received",
                message=f"{current_user.display_name} ({doc.student_roll}) submitted '{doc.title}'.",
            )
            create_notification(
                db,
                user_id=current_user.id,
                document_id=doc_id,
                type="SUBMISSION_RECEIVED",
                title="Submission received by department",
                message=f"Your document '{doc.title}' has been submitted to the department review queue.",
            )
        db.commit()
        db.refresh(doc)
        return JSONResponse(
            status_code=202,
            content={
                "document": _serialize_student_submission(db, doc).model_dump(mode="json"),
                "job_id": str(job.id),
            },
        )
    except AppError:
        db.rollback()
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if moved_rel_path is not None:
            resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
        raise
    except Exception as exc:
        db.rollback()
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if moved_rel_path is not None:
            resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
        raise AppError(500, "SUBMISSION_FAILED", "Failed to store student submission") from exc
    finally:
        try:
            file.file.close()
        except Exception:
            pass


@routing_router.post("/student/submissions/{doc_id}/resubmit", status_code=202)
def resubmit_student_correction(
    doc_id: str,
    file: UploadFile = File(...),
    notes: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    _require_student(current_user)
    target_id = parse_uuid(doc_id, "document_id")
    doc = db.scalar(
        sa.select(Document)
        .where(
            Document.id == target_id,
            Document.archived_at.is_(None),
            Document.owner_student_id == current_user.id,
            Document.submission_type.in_(("STUDENT_TO_DEPARTMENT", "STUDENT_SELF")),
        )
        .with_for_update()
    )
    if doc is None:
        raise AppError(404, "SUBMISSION_NOT_FOUND", "Submission not found")
    if doc.review_status != "NEEDS_CORRECTION":
        raise AppError(409, "CORRECTION_NOT_REQUESTED", "Corrections can only be uploaded when status is NEEDS_CORRECTION")
    if doc.pending_version_id is not None:
        raise AppError(409, "PENDING_VERSION_EXISTS", "A previous upload is still processing")

    settings = get_settings()
    tmp_path: Path | None = None
    moved_rel_path: str | None = None
    try:
        tmp_path, safe_name, ext, mime_type, size_bytes, sha256_hex = _stage_uploaded_file(
            file,
            max_bytes=settings.max_file_bytes,
        )
        max_ver = int(
            db.scalar(
                sa.select(sa.func.coalesce(sa.func.max(DocumentVersion.version_number), 0)).where(
                    DocumentVersion.document_id == doc.id
                )
            )
            or 0
        )
        next_ver_num = max_ver + 1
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

        old_review_status = doc.review_status
        doc.pending_version_id = version_id
        doc.review_status = "PROCESSING"
        doc.routing_status = "INCOMING_SUBMISSION"
        doc.student_visible = False
        if notes and notes.strip():
            meta = dict(doc.metadata_json or {})
            meta["student_resubmission_notes"] = notes.strip()[:500]
            doc.metadata_json = meta
        doc.updated_at = utcnow()

        job = Job(version_id=version_id, status="QUEUED", progress=0)
        db.add(job)
        db.flush()

        record_audit(
            db,
            action="CORRECTION_UPLOADED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc.id,
            version_id=version_id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=current_user.id,
            group_snapshot=doc.group_name,
            details={
                "version_number": next_ver_num,
                "filename": safe_name,
                "old_review_status": old_review_status,
                "new_review_status": doc.review_status,
            },
        )
        notify_department_staff(
            db,
            document_id=doc.id,
            type="CORRECTED_RESUBMITTED",
            title="Student uploaded a corrected document",
            message=f"{current_user.display_name} ({doc.student_roll}) uploaded v{next_ver_num} for '{doc.title}'.",
        )
        db.commit()
        db.refresh(doc)
        return JSONResponse(
            status_code=202,
            content={
                "document": _serialize_student_submission(db, doc).model_dump(mode="json"),
                "job_id": str(job.id),
            },
        )
    except AppError:
        db.rollback()
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if moved_rel_path is not None:
            resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
        raise
    except Exception as exc:
        db.rollback()
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        if moved_rel_path is not None:
            resolve_storage_file(moved_rel_path).unlink(missing_ok=True)
        raise AppError(500, "RESUBMIT_FAILED", "Failed to upload corrected version") from exc
    finally:
        try:
            file.file.close()
        except Exception:
            pass


@routing_router.get("/student/submissions/{doc_id}/file")
def download_own_submission_file(
    doc_id: str,
    version_id: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    _require_student(current_user)
    target_id = parse_uuid(doc_id, "document_id")
    doc = db.scalar(
        sa.select(Document).where(
            Document.id == target_id,
            Document.archived_at.is_(None),
            Document.owner_student_id == current_user.id,
            Document.submission_type.in_(("STUDENT_TO_DEPARTMENT", "STUDENT_SELF")),
        )
    )
    if doc is None:
        raise AppError(404, "SUBMISSION_NOT_FOUND", "Submission not found")

    ver: DocumentVersion | None = None
    if version_id:
        vid = parse_uuid(version_id, "version_id")
        ver = db.scalar(sa.select(DocumentVersion).where(DocumentVersion.id == vid, DocumentVersion.document_id == doc.id))
    elif doc.active_version_id:
        ver = db.get(DocumentVersion, doc.active_version_id)
    elif doc.pending_version_id:
        ver = db.get(DocumentVersion, doc.pending_version_id)
    else:
        ver = db.scalar(
            sa.select(DocumentVersion)
            .where(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.version_number.desc())
        )
    if ver is None:
        raise AppError(404, "FILE_NOT_FOUND", "Document file not found")

    file_path = resolve_storage_file(ver.storage_path)
    if not file_path.is_file():
        raise AppError(404, "FILE_NOT_FOUND", "Document file not found on storage")

    return FileResponse(
        path=str(file_path),
        media_type=ver.mime_type,
        filename=ver.original_filename,
    )


# --- Admin / Department Portal Routing Endpoints ---


@routing_router.get("/routing/students", response_model=list[StudentDirectoryItem])
def search_students(
    q: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[StudentDirectoryItem]:
    _require_dept_reviewer(current_user)
    stmt = sa.select(User).where(User.role == "STUDENT", User.active.is_(True))
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where(
            sa.or_(
                User.display_name.ilike(term),
                User.username.ilike(term),
                User.roll_number.ilike(term),
            )
        )
    students = db.scalars(stmt.order_by(User.roll_number.asc().nullslast(), User.display_name.asc()).limit(100)).all()
    return [
        StudentDirectoryItem(
            id=str(s.id),
            username=s.username,
            display_name=s.display_name,
            roll_number=s.roll_number,
            identity_verified=bool(s.identity_verified),
            active=bool(s.active),
        )
        for s in students
    ]


@routing_router.get("/routing/summary", response_model=RoutingSummaryOut)
def get_routing_summary(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RoutingSummaryOut:
    _require_dept_reviewer(current_user)
    vis = visible_documents(current_user)

    incoming = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                vis,
                Document.submission_type == "STUDENT_TO_DEPARTMENT",
            )
        )
        or 0
    )
    pending_reviews = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                vis,
                sa.or_(
                    Document.status == "NEEDS_REVIEW",
                    Document.routing_status.in_(("INCOMING_SUBMISSION", "UNDER_REVIEW", "PENDING_ADMIN_APPROVAL")),
                ),
            )
        )
        or 0
    )
    published = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                vis,
                Document.student_visible.is_(True),
            )
        )
        or 0
    )
    unassigned = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                vis,
                Document.routing_status.in_(("UNASSIGNED", "NEEDS_OWNER_VERIFICATION")),
            )
        )
        or 0
    )
    corrections = int(
        db.scalar(
            sa.select(sa.func.count(Document.id)).where(
                vis,
                Document.review_status == "NEEDS_CORRECTION",
            )
        )
        or 0
    )
    return RoutingSummaryOut(
        incoming_submissions=incoming,
        pending_reviews=pending_reviews,
        published_student_documents=published,
        unassigned_documents=unassigned,
        correction_requests=corrections,
    )


@routing_router.get("/routing/incoming-submissions", response_model=list[RoutingDocumentOut])
def list_incoming_submissions(
    review_status: str | None = Query(default=None),
    category: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RoutingDocumentOut]:
    _require_dept_reviewer(current_user)
    stmt = sa.select(Document).where(
        visible_documents(current_user),
        Document.submission_type == "STUDENT_TO_DEPARTMENT",
    )
    if review_status:
        stmt = stmt.where(Document.review_status == review_status.strip().upper())
    if category:
        stmt = stmt.where(Document.category == category.strip().upper())
    docs = db.scalars(stmt.order_by(Document.updated_at.desc()).limit(200)).all()
    return [_serialize_routing_doc(db, d, include_internal_remarks=True) for d in docs]


@routing_router.get("/routing/student-distribution", response_model=list[RoutingDocumentOut])
def list_student_distribution(
    routing_status: str | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RoutingDocumentOut]:
    _require_dept_reviewer(current_user)
    stmt = sa.select(Document).where(
        visible_documents(current_user),
        sa.or_(
            Document.submission_type == "ADMIN_TO_STUDENT",
            sa.and_(
                Document.group_name == "STUDENT",
                Document.submission_type != "STUDENT_TO_DEPARTMENT",
            ),
        ),
    )
    if routing_status:
        stmt = stmt.where(Document.routing_status == routing_status.strip().upper())
    docs = db.scalars(stmt.order_by(Document.updated_at.desc()).limit(200)).all()
    return [_serialize_routing_doc(db, d, include_internal_remarks=True) for d in docs]


@routing_router.get("/routing/unassigned", response_model=list[RoutingDocumentOut])
def list_unassigned_documents(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RoutingDocumentOut]:
    _require_dept_reviewer(current_user)
    docs = db.scalars(
        sa.select(Document)
        .where(
            visible_documents(current_user),
            Document.routing_status.in_(("UNASSIGNED", "NEEDS_OWNER_VERIFICATION")),
        )
        .order_by(Document.updated_at.desc())
        .limit(200)
    ).all()
    return [_serialize_routing_doc(db, d, include_internal_remarks=True) for d in docs]


@routing_router.post("/routing/documents/{doc_id}/assign-student", response_model=RoutingDocumentOut)
def assign_document_student(
    doc_id: str,
    payload: AssignStudentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RoutingDocumentOut:
    _require_dept_reviewer(current_user)
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_edit_or_review(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to assign this document")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None

    student: User | None = None
    if payload.student_id:
        sid = parse_uuid(payload.student_id, "student_id")
        student = db.get(User, sid)
    elif payload.student_roll:
        student = resolve_student_by_roll(db, payload.student_roll)
    else:
        raise AppError(400, "STUDENT_REQUIRED", "Provide student_id or student_roll")

    if student is None or student.role != "STUDENT" or not student.active:
        raise AppError(404, "STUDENT_NOT_FOUND", "Target active student account not found")
    norm_roll = normalize_roll(student.roll_number)
    if not norm_roll:
        raise AppError(400, "ROLL_NUMBER_REQUIRED", "Target student account has no verified roll number")

    old_roll = doc.student_roll
    old_recipient = str(doc.recipient_student_id) if doc.recipient_student_id else None

    doc.owner_student_id = student.id
    doc.recipient_student_id = student.id
    doc.student_roll = norm_roll
    doc.intended_recipient_type = "STUDENT"
    if doc.submission_type != "STUDENT_TO_DEPARTMENT":
        doc.submission_type = "ADMIN_TO_STUDENT"
    doc.routing_status = "PENDING_ADMIN_APPROVAL"
    if doc.status == "NEEDS_REVIEW" and doc.active_version_id is not None:
        doc.status = "READY"
        doc.review_reasons = []

    if payload.approve_publication:
        _validate_student_visible_preconditions(doc)
        doc.student_visible = True
        doc.approved_by = current_user.id
        doc.approved_at = utcnow()
        doc.published_at = utcnow()
        doc.routing_status = "STUDENT_VISIBLE"
        doc.review_status = "APPROVED"

    doc.updated_at = utcnow()
    reconcile_document_graph(db, doc, identity_or_category_changed=(old_roll != norm_roll))

    record_audit(
        db,
        action="OWNERSHIP_ASSIGNED" if old_recipient is None else "RECIPIENT_CHANGED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={
            "reason": payload.reason.strip(),
            "old_student_roll": old_roll,
            "new_student_roll": norm_roll,
            "old_recipient_student_id": old_recipient,
            "new_recipient_student_id": str(student.id),
            "published": bool(payload.approve_publication),
        },
    )

    if payload.approve_publication:
        record_audit(
            db,
            action="DOCUMENT_PUBLISHED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc.id,
            version_id=doc.active_version_id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={"student_roll": norm_roll, "recipient_student_id": str(student.id)},
        )
        create_notification(
            db,
            user_id=student.id,
            document_id=doc.id,
            type="DOCUMENT_PUBLISHED",
            title="New document available in My Documents",
            message=f"'{doc.title}' ({doc.category}) has been approved and published to your portal.",
        )

    db.commit()
    db.refresh(doc)
    return _serialize_routing_doc(db, doc, include_internal_remarks=True)


@routing_router.post("/routing/documents/{doc_id}/publish", response_model=RoutingDocumentOut)
def publish_document_to_student(
    doc_id: str,
    payload: PublishDocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RoutingDocumentOut:
    _require_dept_reviewer(current_user)
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_edit_or_review(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to publish this document")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None

    if doc.category == "UFM" or doc.sensitivity == "CONFIDENTIAL":
        raise AppError(400, "CONFIDENTIAL_PUBLISH_DENIED", "Confidential or UFM documents can never be published to students")

    student: User | None = None
    if payload.student_id:
        student = db.get(User, parse_uuid(payload.student_id, "student_id"))
    elif payload.student_roll:
        student = resolve_student_by_roll(db, payload.student_roll)
    elif doc.recipient_student_id:
        student = db.get(User, doc.recipient_student_id)
    elif doc.owner_student_id:
        student = db.get(User, doc.owner_student_id)
    elif doc.student_roll:
        student = resolve_student_by_roll(db, doc.student_roll)

    if student is None or student.role != "STUDENT" or not student.active:
        raise AppError(400, "MISSING_STUDENT_ROLL", "A verified active student recipient is required before publishing")

    norm_roll = normalize_roll(student.roll_number)
    if not norm_roll:
        raise AppError(400, "MISSING_STUDENT_ROLL", "Target student has no roll number")

    doc.owner_student_id = student.id
    doc.recipient_student_id = student.id
    doc.student_roll = norm_roll
    doc.intended_recipient_type = "STUDENT"
    if doc.status == "NEEDS_REVIEW" and doc.active_version_id is not None:
        doc.status = "READY"
        doc.review_reasons = []

    _validate_student_visible_preconditions(doc)
    now = utcnow()
    doc.student_visible = True
    doc.approved_by = current_user.id
    doc.approved_at = now
    doc.published_at = now
    doc.routing_status = "STUDENT_VISIBLE"
    doc.review_status = "APPROVED"
    doc.updated_at = now

    reconcile_document_graph(db, doc, identity_or_category_changed=True)
    record_audit(
        db,
        action="DOCUMENT_PUBLISHED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={
            "reason": payload.reason.strip(),
            "student_roll": norm_roll,
            "recipient_student_id": str(student.id),
        },
    )
    create_notification(
        db,
        user_id=student.id,
        document_id=doc.id,
        type="DOCUMENT_PUBLISHED",
        title="New document available in My Documents",
        message=f"'{doc.title}' ({doc.category}) has been approved and shared with you.",
    )
    db.commit()
    db.refresh(doc)
    return _serialize_routing_doc(db, doc, include_internal_remarks=True)


@routing_router.post("/routing/documents/{doc_id}/withdraw", response_model=RoutingDocumentOut)
def withdraw_document_from_student(
    doc_id: str,
    payload: WithdrawDocumentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RoutingDocumentOut:
    _require_dept_reviewer(current_user)
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_edit_or_review(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to withdraw this document")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None

    was_visible = bool(doc.student_visible)
    doc.student_visible = False
    doc.routing_status = "WITHDRAWN"
    doc.updated_at = utcnow()

    record_audit(
        db,
        action="DOCUMENT_WITHDRAWN",
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={"reason": payload.reason.strip(), "was_visible": was_visible},
    )
    if was_visible and (doc.recipient_student_id or doc.owner_student_id):
        sid = doc.recipient_student_id or doc.owner_student_id
        assert sid is not None
        create_notification(
            db,
            user_id=sid,
            document_id=doc.id,
            type="DOCUMENT_WITHDRAWN",
            title="Document withdrawn by department",
            message=f"Access to '{doc.title}' was withdrawn by the department. Reason: {payload.reason.strip()}",
        )
    db.commit()
    db.refresh(doc)
    return _serialize_routing_doc(db, doc, include_internal_remarks=True)


@routing_router.post("/routing/submissions/{doc_id}/review", response_model=RoutingDocumentOut)
def review_student_submission(
    doc_id: str,
    payload: SubmissionReviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RoutingDocumentOut:
    _require_dept_reviewer(current_user)
    target_id = parse_uuid(doc_id, "document_id")
    doc = get_visible_document_or_404(db, current_user, target_id, include_archived=False)
    if not can_edit_or_review(current_user, doc):
        raise AppError(403, "FORBIDDEN", "You do not have permission to review this submission")

    doc = db.scalar(sa.select(Document).where(Document.id == target_id).with_for_update())
    assert doc is not None

    action = payload.action.strip().upper()
    if action not in ("APPROVE", "REJECT", "REQUEST_CORRECTION", "UNDER_REVIEW"):
        raise AppError(400, "INVALID_REVIEW_ACTION", "Action must be APPROVE, REJECT, REQUEST_CORRECTION, or UNDER_REVIEW")

    remarks = (payload.remarks or "").strip() or None
    if action in ("REJECT", "REQUEST_CORRECTION") and not remarks:
        raise AppError(400, "REMARKS_REQUIRED", "Remarks are required when rejecting or requesting corrections")

    if payload.category:
        cat_groups = get_category_groups()
        new_cat = payload.category.strip().upper()
        if new_cat not in cat_groups:
            raise AppError(400, "INVALID_CATEGORY", f"Unknown category '{new_cat}'")
        doc.category = new_cat
        doc.group_name = cat_groups[new_cat]
        if new_cat == "UFM":
            doc.sensitivity = "CONFIDENTIAL"
            doc.student_visible = False

    if payload.assigned_reviewer_id:
        rev_id = parse_uuid(payload.assigned_reviewer_id, "assigned_reviewer_id")
        reviewer = db.get(User, rev_id)
        if reviewer is None or not reviewer.active or reviewer.role not in ("ADMIN", "STAFF"):
            raise AppError(400, "INVALID_REVIEWER", "Assigned reviewer must be an active ADMIN or STAFF user")
        doc.assigned_reviewer_id = reviewer.id
        record_audit(
            db,
            action="REVIEWER_ASSIGNED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            document_id=doc.id,
            version_id=doc.active_version_id,
            sensitivity_snapshot=doc.sensitivity,
            owner_id_snapshot=doc.owner_id,
            group_snapshot=doc.group_name,
            details={"assigned_reviewer_id": str(reviewer.id), "assigned_reviewer": reviewer.username},
        )

    old_review_status = doc.review_status
    if remarks is not None:
        doc.review_remarks = remarks
    if payload.internal_remarks is not None:
        doc.internal_remarks = payload.internal_remarks.strip() or None

    now = utcnow()
    student_id = doc.owner_student_id or doc.recipient_student_id
    audit_action = "REVIEWED"
    notif_type: str | None = None
    notif_title = ""
    notif_msg = ""

    if action == "UNDER_REVIEW":
        doc.review_status = "UNDER_REVIEW"
        doc.routing_status = "UNDER_REVIEW"
    elif action == "REQUEST_CORRECTION":
        doc.review_status = "NEEDS_CORRECTION"
        doc.routing_status = "NEEDS_CORRECTION"
        doc.student_visible = False
        audit_action = "CORRECTION_REQUESTED"
        notif_type = "CORRECTION_REQUESTED"
        notif_title = "Correction requested on your submission"
        notif_msg = f"The department requested a correction on '{doc.title}': {remarks}"
    elif action == "REJECT":
        doc.review_status = "REJECTED"
        doc.routing_status = "REJECTED"
        doc.student_visible = False
        audit_action = "SUBMISSION_REJECTED"
        notif_type = "SUBMISSION_REJECTED"
        notif_title = "Submission rejected"
        notif_msg = f"Your submission '{doc.title}' was rejected: {remarks}"
    elif action == "APPROVE":
        doc.review_status = "APPROVED"
        doc.routing_status = "APPROVED"
        doc.approved_by = current_user.id
        doc.approved_at = now
        if doc.status == "NEEDS_REVIEW" and doc.active_version_id is not None:
            doc.status = "READY"
            doc.review_reasons = []
        audit_action = "SUBMISSION_APPROVED"
        notif_type = "SUBMISSION_APPROVED"
        notif_title = "Submission approved"
        notif_msg = f"Your submission '{doc.title}' has been approved by the department."
        if payload.publish_to_student and doc.category != "UFM" and doc.sensitivity != "CONFIDENTIAL":
            if doc.sensitivity == "UNKNOWN":
                doc.sensitivity = "INTERNAL"
            _validate_student_visible_preconditions(doc)
            doc.student_visible = True
            doc.published_at = now
            doc.routing_status = "STUDENT_VISIBLE"

    doc.updated_at = now
    record_audit(
        db,
        action=audit_action,
        actor_id=current_user.id,
        actor_label=current_user.username,
        document_id=doc.id,
        version_id=doc.active_version_id,
        sensitivity_snapshot=doc.sensitivity,
        owner_id_snapshot=doc.owner_id,
        group_snapshot=doc.group_name,
        details={
            "action": action,
            "old_review_status": old_review_status,
            "new_review_status": doc.review_status,
            "remarks": remarks,
            "published_to_student": bool(doc.student_visible),
        },
    )
    if notif_type and student_id is not None:
        create_notification(
            db,
            user_id=student_id,
            document_id=doc.id,
            type=notif_type,
            title=notif_title,
            message=notif_msg,
        )
    db.commit()
    db.refresh(doc)
    return _serialize_routing_doc(db, doc, include_internal_remarks=True)
