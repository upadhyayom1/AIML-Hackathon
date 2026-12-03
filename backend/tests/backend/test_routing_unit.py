from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.db import Document, User
from app.routing import apply_initial_upload_routing, extract_roll_numbers, route_after_processing


def _make_user(role: str, roll: str | None = None, username: str = "u1") -> User:
    return User(
        id=uuid.uuid4(),
        username=username,
        password_hash="hash",
        display_name=username.title(),
        role=role,
        roll_number=roll,
        active=True,
        identity_verified=True,
    )


def _make_doc(owner_id: uuid.UUID, *, category: str = "INTERNSHIP", group_name: str = "STUDENT", sensitivity: str = "RESTRICTED") -> Document:
    return Document(
        id=uuid.uuid4(),
        owner_id=owner_id,
        category=category,
        group_name=group_name,
        title="Test Doc",
        sensitivity=sensitivity,
        sensitivity_flags=[],
        status="READY",
        review_reasons=[],
        metadata_json={},
        student_visible=False,
        detected_student_rolls=[],
    )


def test_extract_roll_numbers_deduplicates_and_normalizes():
    pages = [
        {"page_number": 1, "text": "Internship certificate for Rahul Sharma (22btcs088) and co-author 22BTCS099."},
        {"page_number": 2, "text": "Verified roll 22BTCS088."},
    ]
    rolls = extract_roll_numbers(pages, validated_roll="22btcs088")
    assert rolls == ["22BTCS088", "22BTCS099"]


def test_admin_upload_single_student_proposes_recipient_without_autopublish():
    admin = _make_user("ADMIN", username="admin")
    rahul = _make_user("STUDENT", roll="22BTCS088", username="rahul")
    doc = _make_doc(admin.id, category="INTERNSHIP", group_name="STUDENT", sensitivity="RESTRICTED")

    apply_initial_upload_routing(doc=doc, db=MagicMock(), uploader=admin, intended_recipient_type="STUDENT")

    db = MagicMock()
    db.scalar.return_value = rahul
    route_after_processing(db, doc, detected_rolls=["22BTCS088"])

    assert doc.recipient_student_id == rahul.id
    assert doc.owner_student_id == rahul.id
    assert doc.student_roll == "22BTCS088"
    assert doc.routing_status == "PENDING_ADMIN_APPROVAL"
    assert doc.student_visible is False


def test_multiple_student_rolls_routes_to_unassigned_needs_review():
    admin = _make_user("ADMIN", username="admin")
    doc = _make_doc(admin.id, category="BT_PROJECT", group_name="STUDENT", sensitivity="INTERNAL")
    apply_initial_upload_routing(doc=doc, db=MagicMock(), uploader=admin)

    db = MagicMock()
    route_after_processing(db, doc, detected_rolls=["22BTCS088", "22BTCS099"])

    assert doc.student_roll is None
    assert doc.owner_student_id is None
    assert doc.recipient_student_id is None
    assert doc.status == "NEEDS_REVIEW"
    assert doc.routing_status == "UNASSIGNED"
    assert doc.student_visible is False
    assert any("Multiple student roll numbers" in str(r) for r in doc.review_reasons)


def test_unrecognized_roll_routes_to_unassigned():
    admin = _make_user("ADMIN", username="admin")
    doc = _make_doc(admin.id, category="SCHOLARSHIP", group_name="STUDENT", sensitivity="RESTRICTED")
    apply_initial_upload_routing(doc=doc, db=MagicMock(), uploader=admin, intended_recipient_type="STUDENT")

    db = MagicMock()
    db.scalar.return_value = None
    route_after_processing(db, doc, detected_rolls=["99UNKNOWN01"])

    assert doc.owner_student_id is None
    assert doc.routing_status == "UNASSIGNED"
    assert doc.status == "NEEDS_REVIEW"
    assert doc.student_visible is False


def test_student_submission_locks_ownership_and_routes_to_incoming():
    rahul = _make_user("STUDENT", roll="22BTCS088", username="rahul")
    doc = _make_doc(rahul.id, category="INTERNSHIP", group_name="STUDENT", sensitivity="INTERNAL")
    apply_initial_upload_routing(doc=doc, db=MagicMock(), uploader=rahul, intended_recipient_type="DEPARTMENT")

    assert doc.submission_type == "STUDENT_TO_DEPARTMENT"
    assert doc.owner_student_id == rahul.id
    assert doc.student_roll == "22BTCS088"

    # Even if OCR detects a different roll number in the PDF, student ownership is preserved!
    db = MagicMock()
    db.get.return_value = rahul
    route_after_processing(db, doc, detected_rolls=["22BTCS099"])

    assert doc.owner_student_id == rahul.id
    assert doc.student_roll == "22BTCS088"
    assert doc.routing_status == "INCOMING_SUBMISSION"
    assert doc.review_status == "SUBMITTED"
    assert doc.student_visible is False


def test_confidential_ufm_document_never_assigned_to_student_portal():
    admin = _make_user("ADMIN", username="admin")
    doc = _make_doc(admin.id, category="UFM", group_name="DEPARTMENT", sensitivity="CONFIDENTIAL")
    apply_initial_upload_routing(doc=doc, db=MagicMock(), uploader=admin, intended_recipient_type="STUDENT")

    db = MagicMock()
    route_after_processing(db, doc, detected_rolls=["22BTCS088"])

    assert doc.student_visible is False
    assert doc.routing_status == "DEPARTMENT_LIBRARY"
