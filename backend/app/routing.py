from __future__ import annotations

import re
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.db import (
    STUDENT_ALLOWED_CATEGORIES,
    Document,
    User,
    normalize_roll,
)
from app.notifications import notify_department_staff

# Matches typical university roll numbers such as 22BTCS088, 21MBA014, 23CS1024
ROLL_PATTERN = re.compile(r"\b\d{2}[A-Z]{2,6}\d{2,5}\b", re.IGNORECASE)


def extract_roll_numbers(
    pages: list[dict[str, Any]],
    validated_roll: str | None = None,
    entities: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Extract and deduplicate normalized student roll numbers from OCR pages, metadata, and entities."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(raw: str | None) -> None:
        norm = normalize_roll(raw)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)

    _add(validated_roll)

    for ent in entities or []:
        if str(ent.get("type") or "").upper() == "STUDENT":
            _add(ent.get("identifier"))

    for page in pages:
        text = str(page.get("text") or "")
        for match in ROLL_PATTERN.findall(text):
            _add(match)

    return found


def resolve_student_by_roll(db: Session, roll_number: str | None) -> User | None:
    """Resolve an active STUDENT user by their normalized roll number."""
    norm = normalize_roll(roll_number)
    if not norm:
        return None
    return db.scalar(
        sa.select(User).where(
            User.role == "STUDENT",
            User.active.is_(True),
            User.roll_number == norm,
        )
    )


def _append_review_reason(doc: Document, reason: str) -> None:
    reasons = list(doc.review_reasons or [])
    if reason not in reasons:
        reasons.append(reason)
        doc.review_reasons = reasons


def apply_initial_upload_routing(
    db: Session,
    doc: Document,
    uploader: User,
    *,
    intended_recipient_type: str | None = None,
    recipient_student_id: uuid.UUID | None = None,
    student_roll: str | None = None,
) -> None:
    """Apply initial ownership and routing metadata when a document is uploaded."""
    doc.uploaded_by = uploader.id
    doc.uploader_role = uploader.role
    doc.student_visible = False

    if uploader.role == "STUDENT":
        norm_roll = normalize_roll(uploader.roll_number)
        doc.owner_id = uploader.id
        doc.owner_student_id = uploader.id
        doc.recipient_student_id = None
        doc.student_roll = norm_roll
        rec = (intended_recipient_type or "DEPARTMENT").strip().upper()
        if rec == "SELF":
            doc.intended_recipient_type = "SELF"
            doc.submission_type = "STUDENT_SELF"
        else:
            doc.intended_recipient_type = "DEPARTMENT"
            doc.submission_type = "STUDENT_TO_DEPARTMENT"
        doc.routing_status = "PROCESSING"
        doc.review_status = "PROCESSING"
        return

    rec_type = (intended_recipient_type or "").strip().upper()
    norm_roll = normalize_roll(student_roll)

    if rec_type == "STUDENT" or recipient_student_id is not None or norm_roll is not None:
        doc.intended_recipient_type = "STUDENT"
        doc.submission_type = "ADMIN_TO_STUDENT"
        doc.routing_status = "PROCESSING"
        doc.review_status = "PENDING"
        target_student: User | None = None
        if recipient_student_id is not None:
            target_student = db.get(User, recipient_student_id)
        elif norm_roll is not None:
            target_student = resolve_student_by_roll(db, norm_roll)

        if target_student is not None and target_student.role == "STUDENT":
            doc.recipient_student_id = target_student.id
            doc.owner_student_id = target_student.id
            doc.student_roll = normalize_roll(target_student.roll_number)
        elif norm_roll is not None:
            doc.student_roll = norm_roll
    else:
        doc.intended_recipient_type = "DEPARTMENT"
        doc.submission_type = "DEPARTMENT_RECORD"
        doc.routing_status = "DEPARTMENT_LIBRARY"
        doc.review_status = "PENDING"


def route_after_processing(
    db: Session,
    doc: Document,
    *,
    detected_rolls: list[str],
    is_resubmission: bool = False,
) -> None:
    """Centralized post-OCR document routing logic. Never auto-publishes to students."""
    doc.detected_student_rolls = list(detected_rolls)
    doc.student_visible = False  # Never auto-publish on worker completion

    # 1. Student-uploaded documents: ownership is locked to the authenticated student
    if doc.submission_type in ("STUDENT_TO_DEPARTMENT", "STUDENT_SELF") or doc.uploader_role == "STUDENT":
        owner_student = db.get(User, doc.owner_student_id) if doc.owner_student_id else db.get(User, doc.owner_id)
        if owner_student is not None and owner_student.role == "STUDENT":
            doc.owner_student_id = owner_student.id
            doc.student_roll = normalize_roll(owner_student.roll_number)

        if doc.submission_type == "STUDENT_SELF":
            doc.routing_status = "PENDING_ADMIN_APPROVAL"
            doc.review_status = "SUBMITTED"
        else:
            doc.submission_type = "STUDENT_TO_DEPARTMENT"
            doc.intended_recipient_type = "DEPARTMENT"
            doc.routing_status = "INCOMING_SUBMISSION"
            doc.review_status = "SUBMITTED"
            if is_resubmission:
                notify_department_staff(
                    db,
                    document_id=doc.id,
                    type="CORRECTED_RESUBMITTED",
                    title="Corrected student submission ready for review",
                    message=(
                        f"{owner_student.display_name if owner_student else 'A student'} "
                        f"({doc.student_roll or 'N/A'}) uploaded a corrected version of '{doc.title}'."
                    ),
                )
        return

    # 2. Admin / Staff / Faculty uploaded documents
    # Confidentiality guard: UFM or CONFIDENTIAL documents are never student-visible or auto-assigned to student portal
    if doc.category == "UFM" or doc.sensitivity == "CONFIDENTIAL":
        doc.student_visible = False
        doc.routing_status = "DEPARTMENT_LIBRARY"
        if doc.intended_recipient_type == "STUDENT":
            _append_review_reason(
                doc,
                "Confidential or UFM document cannot be published to student portal",
            )
        return

    # If multiple/conflicting student rolls detected and admin has not explicitly bound recipient_student_id
    if len(detected_rolls) > 1 and doc.recipient_student_id is None:
        doc.student_roll = None
        doc.owner_student_id = None
        doc.recipient_student_id = None
        doc.status = "NEEDS_REVIEW"
        doc.routing_status = "UNASSIGNED"
        _append_review_reason(
            doc,
            f"Multiple student roll numbers detected ({', '.join(detected_rolls)}); administrator confirmation required",
        )
        return

    # Resolve single student candidate
    candidate_student: User | None = None
    if doc.recipient_student_id is not None:
        candidate_student = db.get(User, doc.recipient_student_id)
    elif len(detected_rolls) == 1:
        candidate_student = resolve_student_by_roll(db, detected_rolls[0])
    elif doc.student_roll:
        candidate_student = resolve_student_by_roll(db, doc.student_roll)

    is_student_eligible_category = (
        doc.group_name == "STUDENT"
        or doc.category in STUDENT_ALLOWED_CATEGORIES
        or doc.intended_recipient_type == "STUDENT"
    )

    if candidate_student is not None and candidate_student.role == "STUDENT" and candidate_student.active:
        doc.recipient_student_id = candidate_student.id
        doc.owner_student_id = candidate_student.id
        doc.student_roll = normalize_roll(candidate_student.roll_number)
        if doc.uploader_role in ("ADMIN", "STAFF") and is_student_eligible_category:
            doc.intended_recipient_type = "STUDENT"
            doc.submission_type = "ADMIN_TO_STUDENT"
            doc.routing_status = "PENDING_ADMIN_APPROVAL"
            doc.review_status = "PENDING"
        else:
            doc.routing_status = "DEPARTMENT_LIBRARY"
        return

    # Unresolved student identity for a student-targeted or student-category document
    if is_student_eligible_category and (doc.intended_recipient_type == "STUDENT" or doc.group_name == "STUDENT"):
        doc.owner_student_id = None
        doc.recipient_student_id = None
        doc.routing_status = "UNASSIGNED"
        doc.status = "NEEDS_REVIEW"
        if len(detected_rolls) == 1:
            _append_review_reason(
                doc,
                f"Detected roll number '{detected_rolls[0]}' did not match an active student account",
            )
        else:
            _append_review_reason(
                doc,
                "Student owner could not be identified; assign a verified student roll number",
            )
        return

    doc.routing_status = "DEPARTMENT_LIBRARY"
