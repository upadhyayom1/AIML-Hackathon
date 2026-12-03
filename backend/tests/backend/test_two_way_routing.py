from __future__ import annotations

import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app import auth as auth_mod
from app import db as db_mod
from app import main as main_mod
from app import worker as worker_mod

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://campusvault:campusvault_dev_pw@localhost:5432/campusvault_test",
)


def _unit_vec(index: int = 0) -> list[float]:
    v = [0.0] * 384
    v[index % 384] = 1.0
    return v


def _make_pdf_bytes(marker: str = "Sample CampusVault PDF") -> bytes:
    return (
        f"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
        f"% {marker}\n%%EOF\n"
    ).encode("utf-8")


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def routing_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-key-at-least-32-bytes-long")
    db_mod.reset_db_cache()
    auth_mod.login_limiter.reset()
    auth_mod.signup_limiter.reset()

    try:
        db_mod.apply_schema(TEST_DATABASE_URL)
    except Exception as exc:
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")

    factory = db_mod.get_session_factory(TEST_DATABASE_URL)
    with factory() as s:
        s.execute(sa.text("UPDATE documents SET active_version_id = NULL, pending_version_id = NULL, student_visible = FALSE"))
        s.execute(sa.text("DELETE FROM notifications"))
        s.execute(sa.text("DELETE FROM jobs"))
        s.execute(sa.text("DELETE FROM document_versions"))
        s.execute(sa.text("DELETE FROM documents"))
        s.execute(sa.text("DELETE FROM users"))
        s.commit()

    db_mod.seed_demo_users(TEST_DATABASE_URL)
    client = TestClient(main_mod.create_app())
    return {"client": client, "factory": factory}


def _fake_process(category: str, group: str, sensitivity: str, text: str, student_roll: str | None = None, status: str = "READY"):
    def _fn(_file_path, _mime_type, candidates):
        return {
            "category": category,
            "group": group,
            "classification_score": 0.94,
            "category_scores": {category: 0.94},
            "classification_evidence": [{"page_number": 1, "text": text[:120], "score": 0.94}],
            "sensitivity": sensitivity,
            "sensitivity_flags": [],
            "status": status,
            "review_reasons": [],
            "title": f"{category} Document",
            "pages": [{"page_number": 1, "text": text, "ocr_confidence": 0.95, "method": "PYMUPDF"}],
            "embeddings": [{"chunk_index": 0, "page_number": 1, "text": text[:200], "embedding": _unit_vec(0)}],
            "metadata": {"student_roll": student_roll} if student_roll else {},
            "field_evidence": {},
            "entities": [],
            "relationships": [],
        }
    return _fn


def _run_one_job(factory, monkeypatch, fake_fn):
    monkeypatch.setattr(worker_mod, "get_intelligence_callable", lambda name: fake_fn if name == "process_document" else None)
    claimed = worker_mod.claim_next_job(factory)
    assert claimed is not None
    worker_mod.execute_claimed_job(factory, claimed)


def test_two_way_admin_to_student_and_access_isolation(routing_env, monkeypatch):
    client: TestClient = routing_env["client"]
    factory = routing_env["factory"]
    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    stu1_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]
    stu2_tok = _login(client, "student2", "StudentDemo!2025")["access_token"]

    # Test 1: Admin uploads student internship certificate
    up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        data={"intended_recipient_type": "STUDENT"},
        files=[("files", ("Rahul_Internship_Certificate.pdf", _make_pdf_bytes("22BTCS088"), "application/pdf"))],
    )
    assert up.status_code == 202
    doc_id = up.json()["items"][0]["document_id"]

    _run_one_job(
        factory,
        monkeypatch,
        _fake_process("INTERNSHIP", "STUDENT", "RESTRICTED", "Internship certificate for Rahul Sharma 22BTCS088", "22BTCS088"),
    )

    # Not visible to student1 before admin approval
    assert client.get("/api/student/documents", headers=_auth_header(stu1_tok)).json() == []

    # Admin confirms and publishes
    pub = client.post(
        f"/api/routing/documents/{doc_id}/publish",
        headers=_auth_header(admin_tok),
        json={"reason": "Verified Rahul Sharma internship"},
    )
    assert pub.status_code == 200
    assert pub.json()["student_visible"] is True

    # Visible in student1's My Documents + notification received
    s1_docs = client.get("/api/student/documents", headers=_auth_header(stu1_tok)).json()
    assert len(s1_docs) == 1 and s1_docs[0]["id"] == doc_id
    notifs = client.get("/api/notifications", headers=_auth_header(stu1_tok)).json()
    assert notifs["unread_count"] >= 1

    # Test 5: Student2 cannot access student1's document
    assert client.get("/api/student/documents", headers=_auth_header(stu2_tok)).json() == []
    assert client.get(f"/api/documents/{doc_id}", headers=_auth_header(stu2_tok)).status_code == 404
    assert client.get(f"/api/documents/{doc_id}/file", headers=_auth_header(stu2_tok)).status_code == 404


def test_student_submission_correction_and_confidential_guard(routing_env, monkeypatch):
    client: TestClient = routing_env["client"]
    factory = routing_env["factory"]
    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    stu1_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]

    # Test 2 & 6: Student submits document -> Admin requests correction -> Student resubmits preserving v1
    sub = client.post(
        "/api/student/submissions",
        headers=_auth_header(stu1_tok),
        data={"category": "INTERNSHIP", "title": "Summer Internship"},
        files={"file": ("intern_v1.pdf", _make_pdf_bytes("v1"), "application/pdf")},
    )
    assert sub.status_code == 202
    doc_id = sub.json()["document"]["id"]
    _run_one_job(factory, monkeypatch, _fake_process("INTERNSHIP", "STUDENT", "INTERNAL", "Internship report v1", "22BTCS088"))

    inc = client.get("/api/routing/incoming-submissions", headers=_auth_header(admin_tok)).json()
    assert any(d["id"] == doc_id for d in inc)

    req_corr = client.post(
        f"/api/routing/submissions/{doc_id}/review",
        headers=_auth_header(admin_tok),
        json={"action": "REQUEST_CORRECTION", "remarks": "Missing company stamp", "internal_remarks": "Internal check"},
    )
    assert req_corr.status_code == 200
    assert req_corr.json()["review_status"] == "NEEDS_CORRECTION"

    # Student sees remarks, NEVER internal_remarks
    stu_subs = client.get("/api/student/submissions", headers=_auth_header(stu1_tok)).json()
    assert stu_subs[0]["review_remarks"] == "Missing company stamp"
    assert "internal_remarks" not in stu_subs[0]

    resub = client.post(
        f"/api/student/submissions/{doc_id}/resubmit",
        headers=_auth_header(stu1_tok),
        files={"file": ("intern_v2.pdf", _make_pdf_bytes("v2"), "application/pdf")},
    )
    assert resub.status_code == 202
    assert len(resub.json()["document"]["versions"]) == 2
    _run_one_job(factory, monkeypatch, _fake_process("INTERNSHIP", "STUDENT", "INTERNAL", "Internship report v2 stamped", "22BTCS088"))

    # Test 7: Confidential UFM document is never published to student
    ufm = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        data={"intended_recipient_type": "STUDENT"},
        files=[("files", ("ufm.pdf", _make_pdf_bytes("UFM 22BTCS088"), "application/pdf"))],
    )
    assert ufm.status_code == 202
    ufm_id = ufm.json()["items"][0]["document_id"]
    _run_one_job(factory, monkeypatch, _fake_process("UFM", "DEPARTMENT", "CONFIDENTIAL", "UFM case 22BTCS088", "22BTCS088"))

    pub_ufm = client.post(
        f"/api/routing/documents/{ufm_id}/publish",
        headers=_auth_header(admin_tok),
        json={"reason": "Attempt publish", "student_roll": "22BTCS088"},
    )
    assert pub_ufm.status_code == 400
    assert client.get("/api/student/documents", headers=_auth_header(stu1_tok)).json() == []
