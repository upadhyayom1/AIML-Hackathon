from __future__ import annotations

import csv
import io
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

import intelligence
from app import auth as auth_mod
from app import db as db_mod
from app import main as main_mod
from app import worker as worker_mod

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://campusvault:campusvault_dev_pw@localhost:5432/campusvault_test",
)


def _unit_vec(index: int, value: float = 1.0) -> list[float]:
    v = [0.0] * 384
    v[index % 384] = value
    return v


def _make_pdf_bytes(marker: str = "Sample CampusVault PDF") -> bytes:
    return (
        f"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"
        f"% {marker}\n%%EOF\n"
    ).encode("utf-8")


def _make_png_bytes(marker: bytes = b"PNGDATA") -> bytes:
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + marker


def _make_jpeg_bytes(marker: bytes = b"JPGDATA") -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF" + marker


def _make_tiff_bytes(marker: bytes = b"TIFFDATA") -> bytes:
    return b"II*\x00\x08\x00\x00\x00" + marker


def _make_webp_bytes(marker: bytes = b"WEBPDATA") -> bytes:
    return b"RIFF\x24\x00\x00\x00WEBP" + marker


@pytest.fixture(scope="session")
def pg_schema_ready():
    os.environ["DATABASE_URL"] = TEST_DATABASE_URL
    os.environ["JWT_SECRET"] = "test-jwt-secret-key-at-least-32-bytes-long"
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    db_mod.reset_db_cache()
    db_mod.apply_schema(TEST_DATABASE_URL)
    yield


@pytest.fixture()
def env_setup(pg_schema_ready, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setenv("STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("JWT_SECRET", "test-jwt-secret-key-at-least-32-bytes-long")
    monkeypatch.setenv("JWT_TTL_MINUTES", "60")
    monkeypatch.setenv("MAX_FILE_BYTES", "52428800")
    monkeypatch.setenv("MAX_BATCH", "20")
    monkeypatch.setenv("MAX_PAGES", "200")
    monkeypatch.setenv("WORKER_LEASE_SECONDS", "120")
    monkeypatch.setenv("WORKER_HEARTBEAT_SECONDS", "2")
    monkeypatch.setenv("WORKER_MAX_ATTEMPTS", "3")

    db_mod.reset_db_cache()
    auth_mod.login_limiter.reset()
    auth_mod.signup_limiter.reset()

    # Clean application tables cleanly between tests (audit_logs cannot be deleted due to trigger,
    # so tests assert on newly created audit records or unique IDs).
    factory = db_mod.get_session_factory(TEST_DATABASE_URL)
    with factory() as s:
        s.execute(sa.text("UPDATE documents SET active_version_id = NULL, pending_version_id = NULL, student_visible = FALSE"))
        s.execute(sa.text("DELETE FROM pending_file_deletions"))
        s.execute(sa.text("DELETE FROM relationship_evidence"))
        s.execute(sa.text("DELETE FROM relationships"))
        s.execute(sa.text("DELETE FROM document_entities"))
        s.execute(sa.text("DELETE FROM entities"))
        s.execute(sa.text("DELETE FROM jobs"))
        s.execute(sa.text("DELETE FROM document_embeddings"))
        s.execute(sa.text("DELETE FROM document_pages"))
        s.execute(sa.text("DELETE FROM document_versions"))
        s.execute(sa.text("DELETE FROM documents"))
        s.execute(sa.text("DELETE FROM users"))
        s.commit()

    db_mod.seed_demo_users(TEST_DATABASE_URL)

    # Ensure intelligence attributes are reset cleanly per test
    for attr in ("process_document", "embed_query", "build_links"):
        if hasattr(intelligence, attr):
            monkeypatch.delattr(intelligence, attr, raising=False)

    app = main_mod.create_app()
    with TestClient(app) as client:
        yield {
            "client": client,
            "factory": factory,
            "storage_dir": storage_dir,
        }


def _login(client: TestClient, username: str, password: str) -> dict:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Authentication & User Management Tests
# ---------------------------------------------------------------------------


def test_auth_login_roles_expired_disabled_and_rate_limit(env_setup):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]

    # Unauthenticated access rejected
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/documents").status_code == 401

    # Generic invalid credentials
    bad = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
    assert bad.status_code == 401
    assert bad.json()["code"] == "INVALID_CREDENTIALS"

    # Successful login for all 5 roles
    admin_login = _login(client, "admin", "AdminDemo!2025")
    staff_login = _login(client, "staff", "StaffDemo!2025")
    faculty_login = _login(client, "faculty", "FacultyDemo!2025")
    viewer_login = _login(client, "viewer", "ViewerDemo!2025")
    stu1_login = _login(client, "student1", "StudentDemo!2025")
    stu2_login = _login(client, "student2", "StudentDemo!2025")

    assert admin_login["user"]["role"] == "ADMIN"
    assert staff_login["user"]["role"] == "STAFF"
    assert faculty_login["user"]["role"] == "FACULTY"
    assert viewer_login["user"]["role"] == "VIEWER"
    assert stu1_login["user"]["role"] == "STUDENT"
    assert stu1_login["user"]["roll_number"] == "22BTCS088"
    assert stu2_login["user"]["roll_number"] == "22BTCS099"

    # Password hash never exposed
    assert "password_hash" not in admin_login["user"]

    # Expired JWT rejected
    expired_token = jwt.encode(
        {
            "sub": admin_login["user"]["id"],
            "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
        },
        db_mod.get_settings().jwt_secret,
        algorithm="HS256",
    )
    assert client.get("/api/auth/me", headers=_auth_header(expired_token)).status_code == 401

    # Non-admin user admin attempts rejected
    assert client.get("/api/users", headers=_auth_header(staff_login["access_token"])).status_code == 403
    assert (
        client.post(
            "/api/users",
            headers=_auth_header(stu1_login["access_token"]),
            json={
                "username": "rogue",
                "password": "Password123!",
                "display_name": "Rogue",
                "role": "ADMIN",
            },
        ).status_code
        == 403
    )

    # Admin creates new viewer & promotes to STAFF; current DB role checked on every request
    created = client.post(
        "/api/users",
        headers=_auth_header(admin_login["access_token"]),
        json={
            "username": "newuser",
            "password": "StrongPassword!1",
            "display_name": "New User",
            "role": "VIEWER",
        },
    )
    assert created.status_code == 201
    new_uid = created.json()["id"]
    new_login = _login(client, "newuser", "StrongPassword!1")
    new_tok = new_login["access_token"]

    # Promote to STAFF via admin PATCH; existing token reflects new DB role immediately
    patched = client.patch(
        f"/api/users/{new_uid}",
        headers=_auth_header(admin_login["access_token"]),
        json={"role": "STAFF"},
    )
    assert patched.status_code == 200
    me = client.get("/api/auth/me", headers=_auth_header(new_tok))
    assert me.status_code == 200
    assert me.json()["role"] == "STAFF"

    # Disable account -> existing JWT immediately rejected & login rejected
    disabled = client.patch(
        f"/api/users/{new_uid}",
        headers=_auth_header(admin_login["access_token"]),
        json={"active": False},
    )
    assert disabled.status_code == 200
    assert client.get("/api/auth/me", headers=_auth_header(new_tok)).status_code == 401
    assert client.post("/api/auth/login", json={"username": "newuser", "password": "StrongPassword!1"}).status_code == 401

    # Rate limit check
    auth_mod.login_limiter.reset()
    for _ in range(10):
        r = client.post("/api/auth/login", json={"username": "ratelimit_user", "password": "bad"})
        assert r.status_code == 401
    limited = client.post("/api/auth/login", json={"username": "ratelimit_user", "password": "bad"})
    assert limited.status_code == 429

    # Audit logs recorded USER_CREATED and ROLE_CHANGED
    with factory() as s:
        actions = set(
            s.scalars(
                sa.select(db_mod.AuditLog.action).where(
                    db_mod.AuditLog.action.in_(("USER_CREATED", "ROLE_CHANGED"))
                )
            ).all()
        )
        assert "USER_CREATED" in actions
        assert "ROLE_CHANGED" in actions


def test_auth_signup_portals_and_rbac_guards(env_setup):
    client: TestClient = env_setup["client"]
    auth_mod.signup_limiter.reset()

    # Student signup requires roll_number
    missing_roll = client.post(
        "/api/auth/signup",
        json={
            "username": "stu_noroll",
            "password": "StrongPassword!1",
            "display_name": "Student No Roll",
            "portal": "STUDENT",
        },
    )
    assert missing_roll.status_code == 400
    assert missing_roll.json()["code"] == "ROLL_NUMBER_REQUIRED"

    # Student signup succeeds & opens STUDENT role
    stu_resp = client.post(
        "/api/auth/signup",
        json={
            "username": "stu_new",
            "password": "StrongPassword!1",
            "display_name": "Riya Verma",
            "portal": "STUDENT",
            "roll_number": "22btcs105",
        },
    )
    assert stu_resp.status_code == 201, stu_resp.text
    stu_data = stu_resp.json()
    assert stu_data["user"]["role"] == "STUDENT"
    assert stu_data["user"]["roll_number"] == "22BTCS105"
    assert client.get("/api/auth/me", headers=_auth_header(stu_data["access_token"])).status_code == 200
    assert client.get("/api/audit", headers=_auth_header(stu_data["access_token"])).status_code == 403

    # Department / admin signup rejected (student signup only)
    dept_attempt = client.post(
        "/api/auth/signup",
        json={
            "username": "rogue_admin",
            "password": "StrongPassword!1",
            "display_name": "Rogue Admin",
            "portal": "DEPARTMENT",
        },
    )
    assert dept_attempt.status_code == 403
    assert dept_attempt.json()["code"] == "SIGNUP_STUDENT_ONLY"

    admin_attempt = client.post(
        "/api/auth/signup",
        json={
            "username": "rogue_admin2",
            "password": "StrongPassword!1",
            "display_name": "Rogue Admin",
            "portal": "ADMIN",
        },
    )
    assert admin_attempt.status_code == 403
    assert admin_attempt.json()["code"] == "SIGNUP_STUDENT_ONLY"

    # Existing department/admin users sign in via /auth/login
    admin_login = _login(client, "admin", "AdminDemo!2025")
    assert admin_login["user"]["role"] == "ADMIN"
    assert client.get("/api/audit", headers=_auth_header(admin_login["access_token"])).status_code == 200

    # Duplicate student username rejected
    dup = client.post(
        "/api/auth/signup",
        json={
            "username": "stu_new",
            "password": "StrongPassword!1",
            "display_name": "Duplicate",
            "portal": "STUDENT",
            "roll_number": "22BTCS106",
        },
    )
    assert dup.status_code == 409
    assert dup.json()["code"] == "USERNAME_EXISTS"


# ---------------------------------------------------------------------------
# 2. Upload, Batch Isolation, Duplicate Privacy, Worker, Leases & Fencing
# ---------------------------------------------------------------------------


def test_upload_formats_limits_batch_partial_and_duplicate_privacy(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]
    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    staff_tok = _login(client, "staff", "StaffDemo!2025")["access_token"]
    stu_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]
    viewer_tok = _login(client, "viewer", "ViewerDemo!2025")["access_token"]

    # Student and Viewer cannot upload
    for tok in (stu_tok, viewer_tok):
        r = client.post(
            "/api/documents/upload",
            headers=_auth_header(tok),
            files=[("files", ("doc.pdf", _make_pdf_bytes(), "application/pdf"))],
        )
        assert r.status_code == 403

    # Unsupported format / spoofed magic bytes rejected
    bad_sig = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("malware.pdf", b"MZ\x90\x00<html>bad</html>", "application/pdf"))],
    )
    assert bad_sig.status_code == 400
    assert bad_sig.json()["code"] == "INVALID_FILE_SIGNATURE"

    bad_ext = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("script.html", b"<script>alert(1)</script>", "text/html"))],
    )
    assert bad_ext.status_code == 400
    assert bad_ext.json()["code"] == "UNSUPPORTED_FILE_TYPE"

    # Oversized file rejected cleanly
    monkeypatch.setenv("MAX_FILE_BYTES", "128")
    db_mod.get_settings.cache_clear()
    too_big = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("big.pdf", _make_pdf_bytes("X" * 200), "application/pdf"))],
    )
    assert too_big.status_code == 413
    assert too_big.json()["code"] == "FILE_TOO_LARGE"
    monkeypatch.setenv("MAX_FILE_BYTES", "52428800")
    db_mod.get_settings.cache_clear()

    # Batch upload across all supported formats + one invalid file -> 202 with per-item results
    batch = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[
            ("files", ("a.pdf", _make_pdf_bytes("A"), "application/pdf")),
            ("files", ("b.png", _make_png_bytes(b"B"), "image/png")),
            ("files", ("c.jpg", _make_jpeg_bytes(b"C"), "image/jpeg")),
            ("files", ("d.tif", _make_tiff_bytes(b"D"), "image/tiff")),
            ("files", ("e.webp", _make_webp_bytes(b"E"), "image/webp")),
            ("files", ("bad.exe", b"MZ1234", "application/octet-stream")),
        ],
    )
    assert batch.status_code == 202
    items = batch.json()["items"]
    assert len(items) == 6
    assert [i["status"] for i in items[:5]] == ["QUEUED"] * 5
    assert items[5]["status"] == "REJECTED"
    assert items[5]["error_code"] == "UNSUPPORTED_FILE_TYPE"

    # Authorized duplicate detection
    dup_bytes = _make_pdf_bytes("DUPLICATE_CONTENT_TEST")
    first_up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("secret_ufm.pdf", dup_bytes, "application/pdf"))],
    )
    assert first_up.status_code == 202
    first_doc_id = first_up.json()["items"][0]["document_id"]

    # Admin sees duplicate warning and gets 409 unless allow_duplicate=true
    dup_reject = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("copy.pdf", dup_bytes, "application/pdf"))],
    )
    assert dup_reject.status_code == 409
    assert dup_reject.json()["code"] == "DUPLICATE_DOCUMENT"

    dup_allow = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        data={"allow_duplicate": "true"},
        files=[("files", ("copy_allowed.pdf", dup_bytes, "application/pdf"))],
    )
    assert dup_allow.status_code == 202
    assert dup_allow.json()["items"][0]["duplicate_warning"] is True
    assert dup_allow.json()["items"][0]["duplicate_document_id"] == first_doc_id

    # Mark first_doc confidential UFM -> STAFF must NOT receive duplicate warning (no existence leak!)
    with factory() as s:
        doc = s.get(db_mod.Document, uuid.UUID(first_doc_id))
        doc.category = "UFM"
        doc.group_name = "DEPARTMENT"
        doc.sensitivity = "CONFIDENTIAL"
        doc.status = "READY"
        s.commit()

    staff_same_bytes = client.post(
        "/api/documents/upload",
        headers=_auth_header(staff_tok),
        files=[("files", ("innocent_upload.pdf", dup_bytes, "application/pdf"))],
    )
    assert staff_same_bytes.status_code == 202
    assert "duplicate_warning" not in staff_same_bytes.json()["items"][0]


def test_worker_processing_failure_retry_lease_fencing_and_api_responsiveness(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]
    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]

    # 1. Without intelligence.process_document, worker fails cleanly with INTELLIGENCE_UNAVAILABLE
    up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("missing_ai.pdf", _make_pdf_bytes("NO_AI"), "application/pdf"))],
    )
    assert up.status_code == 202
    job_id = up.json()["items"][0]["job_id"]
    doc_id = up.json()["items"][0]["document_id"]

    assert worker_mod.process_once(factory) is True
    job_resp = client.get(f"/api/jobs/{job_id}", headers=_auth_header(admin_tok)).json()
    assert job_resp["status"] == "FAILED"
    assert job_resp["error_code"] == "INTELLIGENCE_UNAVAILABLE"
    assert job_resp["document_status"] == "FAILED"

    # 2. Simulate deliberately slow intelligence in background worker thread while API stays responsive
    started_event = threading.Event()
    allow_finish_event = threading.Event()
    observed_stages: list[tuple[str, int]] = []

    def slow_process_document(path: str, progress, candidates):
        progress("VALIDATING", 5)
        observed_stages.append(("VALIDATING", 5))
        progress("OCR", 35)
        observed_stages.append(("OCR", 35))
        started_event.set()
        assert allow_finish_event.wait(timeout=10.0)
        progress("CLASSIFYING", 60)
        progress("EXTRACTING", 75)
        progress("EMBEDDING", 85)
        progress("LINKING", 92)
        return {
            "category": "OFFICIAL_NOTICE",
            "group": "DEPARTMENT",
            "classification_score": 0.91,
            "category_scores": {"OFFICIAL_NOTICE": 0.91},
            "classification_evidence": [{"page_number": 1, "text": "Official Notice", "rule": "heading"}],
            "sensitivity": "INTERNAL",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Exam Schedule Notice",
            "metadata": {"document_date": "2025-08-14", "reference_number": "NOTICE/2025/01"},
            "field_evidence": {},
            "pages": [{"page_number": 1, "text": "Official notice exam schedule", "ocr_confidence": 0.95, "method": "DIGITAL"}],
            "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Official notice exam schedule", "embedding": _unit_vec(0)}],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", slow_process_document, raising=False)

    # Retry the failed job
    retried = client.post(f"/api/jobs/{job_id}/retry", headers=_auth_header(admin_tok))
    assert retried.status_code == 200
    assert retried.json()["status"] == "QUEUED"

    worker_thread = threading.Thread(target=lambda: worker_mod.process_once(factory), daemon=True)
    worker_thread.start()
    assert started_event.wait(timeout=5.0)

    # While OCR is blocked in worker, API endpoints remain responsive!
    t0 = time.monotonic()
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/search?q=schedule", headers=_auth_header(admin_tok)).status_code == 200
    mid_job = client.get(f"/api/jobs/{job_id}", headers=_auth_header(admin_tok)).json()
    assert mid_job["status"] == "OCR"
    assert mid_job["progress"] == 35
    extra_up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("concurrent.pdf", _make_pdf_bytes("CONC"), "application/pdf"))],
    )
    assert extra_up.status_code == 202
    assert (time.monotonic() - t0) < 2.0

    allow_finish_event.set()
    worker_thread.join(timeout=5.0)

    done_job = client.get(f"/api/jobs/{job_id}", headers=_auth_header(admin_tok)).json()
    assert done_job["status"] == "COMPLETED"
    assert done_job["progress"] == 100
    assert done_job["document_status"] == "READY"

    # 3. Lease expiration recovery & stale worker fencing
    up2_job_id = uuid.UUID(extra_up.json()["items"][0]["job_id"])
    up2_doc_id = uuid.UUID(extra_up.json()["items"][0]["document_id"])
    up2_ver_id = uuid.UUID(extra_up.json()["items"][0]["version_id"])

    claimed = worker_mod.claim_next_job(factory)
    assert claimed is not None
    assert claimed["job_id"] == up2_job_id

    # Simulate crashed worker whose lease expired
    with factory() as s:
        j = s.get(db_mod.Job, up2_job_id)
        j.lease_until = db_mod.utcnow() - timedelta(minutes=5)
        s.commit()

    reclaimed = worker_mod.reclaim_expired_leases(factory)
    assert reclaimed == 1
    with factory() as s:
        j = s.get(db_mod.Job, up2_job_id)
        assert j.status == "QUEUED"
        assert j.lease_token is None
        assert j.available_at > db_mod.utcnow() - timedelta(seconds=5)
        j.available_at = db_mod.utcnow() - timedelta(seconds=1)
        s.commit()

    # Old stale lease token MUST NOT be allowed to commit!
    with pytest.raises(worker_mod.LeaseLostError):
        worker_mod.commit_intelligence_result(
            factory,
            job_id=up2_job_id,
            version_id=up2_ver_id,
            document_id=up2_doc_id,
            lease_token=claimed["lease_token"],
            validated=worker_mod.validate_intelligence_result(
                slow_process_document("", lambda *a: None, lambda *a: []),
                {},
                max_pages=200,
            ),
            allowed_candidates={},
        )

    # New claim succeeds and commits idempotently
    assert worker_mod.process_once(factory) is True
    assert client.get(f"/api/jobs/{up2_job_id}", headers=_auth_header(admin_tok)).json()["status"] == "COMPLETED"


# ---------------------------------------------------------------------------
# 3. Student Privacy, Search, Semantic Fallback, Graph & Lifecycle
# ---------------------------------------------------------------------------


def test_student_privacy_search_csv_and_graph_isolation(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]

    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    staff_tok = _login(client, "staff", "StaffDemo!2025")["access_token"]
    stu1_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]
    stu2_tok = _login(client, "student2", "StudentDemo!2025")["access_token"]

    # Prepare intelligence stub producing distinct document types based on PDF marker
    def stub_process(path: str, progress, candidates):
        raw = Path(path).read_bytes().decode("utf-8", errors="ignore")
        if "STU1_INTERNSHIP" in raw:
            mentions = [
                {
                    "key": "e_stu1",
                    "type": "STUDENT",
                    "canonical_name": "Student One",
                    "normalized_name": "student one",
                    "identifier": "22BTCS088",
                    "confidence": 0.99,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Roll No: 22BTCS088",
                },
                {
                    "key": "e_org1",
                    "type": "ORGANIZATION",
                    "canonical_name": "Acme Robotics",
                    "normalized_name": "acme robotics",
                    "identifier": "ORG:ACME",
                    "confidence": 0.95,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Interned at Acme Robotics",
                },
            ]
            candidates(mentions)
            return {
                "category": "INTERNSHIP",
                "group": "STUDENT",
                "classification_score": 0.92,
                "category_scores": {"INTERNSHIP": 0.92},
                "sensitivity": "RESTRICTED",
                "sensitivity_flags": [],
                "status": "READY",
                "review_reasons": [],
                "title": "Internship Certificate 22BTCS088",
                "metadata": {
                    "student_roll": "22BTCS088",
                    "document_date": "2025-08-14",
                    "organization": "Acme Robotics",
                },
                "pages": [{"page_number": 1, "text": "Internship certificate for 22BTCS088 at Acme Robotics =1+1", "ocr_confidence": 0.96, "method": "DIGITAL"}],
                "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Internship at Acme Robotics", "embedding": _unit_vec(1)}],
                "entities": mentions,
                "relationships": [
                    {
                        "source_key": "e_stu1",
                        "target_key": "e_org1",
                        "relation_type": "INTERNED_AT",
                        "confidence": 0.94,
                        "status": "CONFIRMED",
                        "page_number": 1,
                        "evidence": "Interned at Acme Robotics",
                    }
                ],
            }
        if "UFM_TRAP" in raw:
            # Confidential UFM doc mentioning student1's roll AND shared org with a confidential name
            mentions = [
                {
                    "key": "e_stu_ufm",
                    "type": "STUDENT",
                    "canonical_name": "DISCIPLINARY SUSPECT 22BTCS088",
                    "normalized_name": "disciplinary suspect 22btcs088",
                    "identifier": "22BTCS088",
                    "confidence": 0.99,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Unfair means case 22BTCS088",
                },
                {
                    "key": "e_secret_committee",
                    "type": "ORGANIZATION",
                    "canonical_name": "Confidential UFM Committee",
                    "normalized_name": "confidential ufm committee",
                    "identifier": "ORG:UFM_PANEL",
                    "confidence": 0.99,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "UFM Disciplinary Committee",
                },
            ]
            cands = candidates(mentions)
            existing_stu = next((c["id"] for c in cands if c.get("identifier") == "22BTCS088"), None)
            mentions[0]["existing_id"] = existing_stu
            return {
                "category": "UFM",
                "group": "DEPARTMENT",
                "classification_score": 0.97,
                "category_scores": {"UFM": 0.97},
                "sensitivity": "CONFIDENTIAL",
                "sensitivity_flags": ["UFM_DETECTED"],
                "status": "NEEDS_REVIEW",
                "review_reasons": ["CONFIDENTIAL_UFM"],
                "title": "UFM Malpractice Hearing 22BTCS088",
                "metadata": {"student_roll": "22BTCS088", "document_date": "2025-08-14"},
                "pages": [{"page_number": 1, "text": "Unfair means hearing for 22BTCS088 Internship trap", "ocr_confidence": 0.95, "method": "OCR"}],
                "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Unfair means hearing", "embedding": _unit_vec(1)}],
                "entities": mentions,
                "relationships": [
                    {
                        "source_key": "e_stu_ufm",
                        "target_key": "e_secret_committee",
                        "relation_type": "RELATED_TO",
                        "confidence": 0.9,
                        "status": "SUGGESTED",
                        "page_number": 1,
                        "evidence": "UFM Disciplinary Committee",
                    }
                ],
            }
        # Formula-injection title / faculty grant doc
        return {
            "category": "GRANT_SANCTION",
            "group": "FACULTY",
            "classification_score": 0.90,
            "category_scores": {"GRANT_SANCTION": 0.90},
            "sensitivity": "INTERNAL",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "=CMD|'/C calc'!A0",
            "metadata": {
                "document_date": "2025-08-14",
                "amount": "2500000.00",
                "reference_number": "DST/2025/104",
            },
            "pages": [{"page_number": 1, "text": "DST sanction order DST/2025/104 amount Rs 2500000", "ocr_confidence": None, "method": "DIGITAL"}],
            "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "DST sanction order", "embedding": _unit_vec(2)}],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", stub_process, raising=False)

    up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[
            ("files", ("stu1_intern.pdf", _make_pdf_bytes("STU1_INTERNSHIP"), "application/pdf")),
            ("files", ("ufm_case.pdf", _make_pdf_bytes("UFM_TRAP"), "application/pdf")),
            ("files", ("grant.pdf", _make_pdf_bytes("GRANT_DOC"), "application/pdf")),
        ],
    )
    assert up.status_code == 202
    up_items = {i["filename"]: i for i in up.json()["items"]}
    stu1_doc_id = up_items["stu1_intern.pdf"]["document_id"]
    ufm_doc_id = up_items["ufm_case.pdf"]["document_id"]
    grant_doc_id = up_items["grant.pdf"]["document_id"]

    while worker_mod.process_once(factory):
        pass

    # Before explicit student_visible approval, Student 1 STILL cannot see their own internship doc!
    assert client.get("/api/documents", headers=_auth_header(stu1_tok)).json()["total"] == 0
    assert client.get(f"/api/documents/{stu1_doc_id}", headers=_auth_header(stu1_tok)).status_code == 404

    # Admin approves student_visible=True on Student 1's internship doc
    stu1_doc = client.get(f"/api/documents/{stu1_doc_id}", headers=_auth_header(admin_tok)).json()
    rev = client.post(
        f"/api/documents/{stu1_doc_id}/review",
        headers=_auth_header(admin_tok),
        json={
            "expected_updated_at": stu1_doc["updated_at"],
            "reason": "Verified student owner and certificate",
            "status": "READY",
            "student_visible": True,
        },
    )
    assert rev.status_code == 200
    assert rev.json()["student_visible"] is True

    # Student 1 sees ONLY their approved internship doc; UFM & Grant remain invisible
    stu1_list = client.get("/api/documents", headers=_auth_header(stu1_tok)).json()
    assert stu1_list["total"] == 1
    assert stu1_list["items"][0]["id"] == stu1_doc_id

    # Student 2 sees NOTHING and gets 404 on Student 1's doc, file, pages, versions, job, graph
    assert client.get("/api/documents", headers=_auth_header(stu2_tok)).json()["total"] == 0
    assert client.get(f"/api/documents/{stu1_doc_id}", headers=_auth_header(stu2_tok)).status_code == 404
    assert client.get(f"/api/documents/{stu1_doc_id}/file", headers=_auth_header(stu2_tok)).status_code == 404
    assert client.get(f"/api/documents/{stu1_doc_id}/pages/1", headers=_auth_header(stu2_tok)).status_code == 404
    assert client.get(f"/api/documents/{stu1_doc_id}/versions", headers=_auth_header(stu2_tok)).status_code == 404
    assert client.get(f"/api/jobs/{up_items['stu1_intern.pdf']['job_id']}", headers=_auth_header(stu1_tok)).status_code == 404

    # UFM document is invisible to Student 1 AND Staff!
    assert client.get(f"/api/documents/{ufm_doc_id}", headers=_auth_header(stu1_tok)).status_code == 404
    assert client.get(f"/api/documents/{ufm_doc_id}", headers=_auth_header(staff_tok)).status_code == 404
    assert client.get(f"/api/documents/{ufm_doc_id}/file", headers=_auth_header(staff_tok)).status_code == 404

    # Search isolation: Student 1 searching "22BTCS088" or "Internship" gets ONLY stu1_doc_id, never UFM
    s_stu1 = client.get("/api/search?q=22BTCS088", headers=_auth_header(stu1_tok)).json()
    assert s_stu1["total"] == 1
    assert s_stu1["items"][0]["document_id"] == stu1_doc_id
    assert "[[MATCH]]" in (s_stu1["items"][0]["snippet"] or "")

    # Student 2 search returns 0
    s_stu2 = client.get("/api/search?q=22BTCS088", headers=_auth_header(stu2_tok)).json()
    assert s_stu2["total"] == 0

    # Flexible date searches (ISO, day-first DD/MM/YYYY, Month YYYY) and combined filters
    assert client.get("/api/search?q=14/08/2025", headers=_auth_header(admin_tok)).json()["total"] == 3
    assert client.get("/api/search?q=August+2025", headers=_auth_header(admin_tok)).json()["total"] == 3
    assert (
        client.get(
            "/api/search?date_from=01/08/2025&date_to=August+2025&amount_min=2000000&category=GRANT_SANCTION",
            headers=_auth_header(admin_tok),
        ).json()["total"]
        == 1
    )
    assert client.get("/api/search?filename=grant.pdf", headers=_auth_header(admin_tok)).json()["total"] == 1

    # Semantic search explicit fallback when embed_query is unavailable
    sem_fallback = client.get("/api/search?q=robotics+internship&semantic=true", headers=_auth_header(admin_tok)).json()
    assert sem_fallback["semantic_requested"] is True
    assert sem_fallback["semantic_used"] is False
    assert sem_fallback["semantic_fallback"] is True

    # Semantic search when embed_query is available
    monkeypatch.setattr(intelligence, "embed_query", lambda text: _unit_vec(2), raising=False)
    sem_ok = client.get("/api/search?q=financial+sanction&semantic=true", headers=_auth_header(admin_tok)).json()
    assert sem_ok["semantic_used"] is True
    assert sem_ok["semantic_fallback"] is False
    assert sem_ok["items"][0]["document_id"] == grant_doc_id

    # CSV export formula injection protection + authorization
    csv_admin = client.get("/api/search/export", headers=_auth_header(admin_tok))
    assert csv_admin.status_code == 200
    rows = list(csv.reader(io.StringIO(csv_admin.text)))
    titles = [r[1] for r in rows[1:]]
    assert "'=CMD|'/C calc'!A0" in titles

    csv_stu1 = client.get("/api/search/export", headers=_auth_header(stu1_tok))
    stu1_rows = list(csv.reader(io.StringIO(csv_stu1.text)))
    assert len(stu1_rows) == 2  # header + 1 doc only

    # Knowledge graph privacy: Student 1 graph must NOT expose Confidential UFM Committee node,
    # UFM edge, or the confidential canonical label "DISCIPLINARY SUSPECT 22BTCS088"!
    stu1_graph = client.get(f"/api/graph?document_id={stu1_doc_id}", headers=_auth_header(stu1_tok)).json()
    node_labels = {n["label"] for n in stu1_graph["nodes"]}
    assert "Student One" in node_labels
    assert "Acme Robotics" in node_labels
    assert "Confidential UFM Committee" not in node_labels
    assert "DISCIPLINARY SUSPECT 22BTCS088" not in node_labels
    assert len(stu1_graph["edges"]) == 1
    assert stu1_graph["edges"][0]["type"] == "INTERNED_AT"

    # Audit access forbidden for student; staff cannot see UFM audit entries!
    assert client.get("/api/audit", headers=_auth_header(stu1_tok)).status_code == 403
    assert client.get("/api/audit/export", headers=_auth_header(stu1_tok)).status_code == 403
    staff_audit = client.get("/api/audit", headers=_auth_header(staff_tok)).json()
    assert all(item["document_id"] != ufm_doc_id for item in staff_audit["items"])
    admin_audit = client.get("/api/audit", headers=_auth_header(admin_tok)).json()
    assert any(item["document_id"] == ufm_doc_id for item in admin_audit["items"])


# ---------------------------------------------------------------------------
# 4. Knowledge Graph Linking Across Upload Order & Lifecycle (v2, Archive, Delete)
# ---------------------------------------------------------------------------


def test_graph_upload_order_linking_and_document_lifecycle(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]
    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    staff_tok = _login(client, "staff", "StaffDemo!2025")["access_token"]

    # Paper mentioning DST/2025/104 uploaded BEFORE Grant Sanction Letter
    def graph_stub(path: str, progress, candidates):
        raw = Path(path).read_bytes().decode("utf-8", errors="ignore")
        if "PAPER_V1" in raw:
            mentions = [
                {
                    "key": "p1",
                    "type": "PAPER",
                    "canonical_name": "Edge AI Paper",
                    "normalized_name": "edge ai paper",
                    "identifier": "DOI:10.1000/xyz",
                    "confidence": 0.95,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Edge AI Paper",
                },
                {
                    "key": "g1",
                    "type": "GRANT",
                    "canonical_name": "DST Grant 104",
                    "normalized_name": "dst grant 104",
                    "identifier": "DST/2025/104",
                    "confidence": 0.96,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Acknowledges DST/2025/104",
                },
            ]
            cands = candidates(mentions)
            return {
                "category": "RESEARCH_PAPER",
                "group": "FACULTY",
                "classification_score": 0.93,
                "category_scores": {"RESEARCH_PAPER": 0.93},
                "sensitivity": "INTERNAL",
                "sensitivity_flags": [],
                "status": "READY",
                "review_reasons": [],
                "title": "Edge AI Paper",
                "metadata": {"document_date": "2025-05-01", "reference_number": "DOI:10.1000/xyz"},
                "pages": [{"page_number": 1, "text": "Edge AI Paper acknowledges grant DST/2025/104", "ocr_confidence": None, "method": "DIGITAL"}],
                "embeddings": [],
                "entities": mentions,
                "relationships": [
                    {
                        "source_key": "p1",
                        "target_key": "g1",
                        "relation_type": "ACKNOWLEDGES_GRANT",
                        "confidence": 0.93,
                        "status": "CONFIRMED",
                        "page_number": 1,
                        "evidence": "Acknowledges DST/2025/104",
                    }
                ],
            }
        if "GRANT_LETTER" in raw:
            mentions = [
                {
                    "key": "g2",
                    "type": "GRANT",
                    "canonical_name": "DST Research Grant",
                    "normalized_name": "dst research grant",
                    "identifier": "DST/2025/104",
                    "confidence": 0.98,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Sanction DST/2025/104",
                },
                {
                    "key": "proj",
                    "type": "PROJECT",
                    "canonical_name": "Smart Campus AI",
                    "normalized_name": "smart campus ai",
                    "identifier": "PROJ:SMART-CAMPUS",
                    "confidence": 0.94,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Project Smart Campus AI",
                },
            ]
            cands = candidates(mentions)
            existing_grant = next((c["id"] for c in cands if c.get("identifier") == "DST/2025/104"), None)
            assert existing_grant is not None
            mentions[0]["existing_id"] = existing_grant
            return {
                "category": "GRANT_SANCTION",
                "group": "FACULTY",
                "classification_score": 0.95,
                "category_scores": {"GRANT_SANCTION": 0.95},
                "sensitivity": "INTERNAL",
                "sensitivity_flags": [],
                "status": "READY",
                "review_reasons": [],
                "title": "DST Sanction Order",
                "metadata": {"document_date": "2025-02-10", "reference_number": "DST/2025/104"},
                "pages": [{"page_number": 1, "text": "Sanction DST/2025/104 funds Smart Campus AI", "ocr_confidence": None, "method": "DIGITAL"}],
                "embeddings": [],
                "entities": mentions,
                "relationships": [
                    {
                        "source_key": "g2",
                        "target_key": "proj",
                        "relation_type": "FUNDS",
                        "confidence": 0.95,
                        "status": "CONFIRMED",
                        "page_number": 1,
                        "evidence": "Sanction DST/2025/104 funds Smart Campus AI",
                    }
                ],
            }
        if "PAPER_V2" in raw:
            mentions = [
                {
                    "key": "p2",
                    "type": "PAPER",
                    "canonical_name": "Edge AI Paper v2",
                    "normalized_name": "edge ai paper v2",
                    "identifier": "DOI:10.1000/xyz",
                    "confidence": 0.97,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Edge AI Paper v2",
                }
            ]
            candidates(mentions)
            return {
                "category": "RESEARCH_PAPER",
                "group": "FACULTY",
                "classification_score": 0.96,
                "category_scores": {"RESEARCH_PAPER": 0.96},
                "sensitivity": "INTERNAL",
                "sensitivity_flags": [],
                "status": "READY",
                "review_reasons": [],
                "title": "Edge AI Paper v2",
                "metadata": {"document_date": "2025-06-01", "reference_number": "DOI:10.1000/xyz"},
                "pages": [{"page_number": 1, "text": "Updated paper text v2", "ocr_confidence": None, "method": "DIGITAL"}],
                "embeddings": [],
                "entities": mentions,
                "relationships": [],
            }
        raise ValueError("Corrupt v3 failure")

    monkeypatch.setattr(intelligence, "process_document", graph_stub, raising=False)

    up_paper = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("paper.pdf", _make_pdf_bytes("PAPER_V1"), "application/pdf"))],
    )
    paper_id = up_paper.json()["items"][0]["document_id"]
    assert worker_mod.process_once(factory) is True

    up_grant = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("grant.pdf", _make_pdf_bytes("GRANT_LETTER"), "application/pdf"))],
    )
    grant_id = up_grant.json()["items"][0]["document_id"]
    assert worker_mod.process_once(factory) is True

    # Both documents share the exact same DST/2025/104 entity & show up as related!
    related = client.get(f"/api/documents/{paper_id}/related", headers=_auth_header(admin_tok)).json()
    assert len(related) == 1
    assert related[0]["document_id"] == grant_id

    # Graph traversal from paper reaches grant and Smart Campus AI project
    g = client.get(f"/api/graph?document_id={paper_id}&depth=2", headers=_auth_header(admin_tok)).json()
    edge_types = {e["type"] for e in g["edges"]}
    assert "ACKNOWLEDGES_GRANT" in edge_types
    assert "FUNDS" in edge_types

    # Metadata correction + optimistic concurrency + audit old/new
    paper_doc = client.get(f"/api/documents/{paper_id}", headers=_auth_header(admin_tok)).json()
    stale = client.patch(
        f"/api/documents/{paper_id}/metadata",
        headers=_auth_header(admin_tok),
        json={
            "expected_updated_at": "2020-01-01T00:00:00Z",
            "reason": "stale check",
            "title": "Should Fail",
        },
    )
    assert stale.status_code == 409

    edited = client.patch(
        f"/api/documents/{paper_id}/metadata",
        headers=_auth_header(admin_tok),
        json={
            "expected_updated_at": paper_doc["updated_at"],
            "reason": "Fix paper title",
            "title": "Edge AI Paper (Corrected)",
        },
    )
    assert edited.status_code == 200
    assert edited.json()["title"] == "Edge AI Paper (Corrected)"

    # Upload revision v2 -> retains v1 bytes, promotes v2, excludes v1 graph evidence
    v1_bytes = _make_pdf_bytes("PAPER_V1")
    v2_up = client.post(
        f"/api/documents/{paper_id}/versions",
        headers=_auth_header(admin_tok),
        files=("file", ("paper_v2.pdf", _make_pdf_bytes("PAPER_V2"), "application/pdf"))
        if False
        else {"file": ("paper_v2.pdf", _make_pdf_bytes("PAPER_V2"), "application/pdf")},
    )
    assert v2_up.status_code == 202
    v2_ver_id = v2_up.json()["version_id"]
    assert worker_mod.process_once(factory) is True

    versions = client.get(f"/api/documents/{paper_id}/versions", headers=_auth_header(admin_tok)).json()
    assert [v["version_number"] for v in versions] == [2, 1]
    v1_ver_id = versions[1]["id"]

    # v1 bytes still downloadable via version_id and Range request works!
    v1_dl = client.get(f"/api/documents/{paper_id}/file?version_id={v1_ver_id}", headers=_auth_header(admin_tok))
    assert v1_dl.status_code == 200
    assert v1_dl.content == v1_bytes

    ranged = client.get(
        f"/api/documents/{paper_id}/file",
        headers={**_auth_header(admin_tok), "Range": "bytes=0-7"},
    )
    assert ranged.status_code == 206
    assert ranged.content == b"%PDF-1.4"

    # v3 fails -> v2 remains active!
    v3_up = client.post(
        f"/api/documents/{paper_id}/versions",
        headers=_auth_header(admin_tok),
        files={"file": ("paper_v3_bad.pdf", _make_pdf_bytes("PAPER_V3_FAIL"), "application/pdf")},
    )
    assert v3_up.status_code == 202
    assert worker_mod.process_once(factory) is True
    after_v3 = client.get(f"/api/documents/{paper_id}", headers=_auth_header(admin_tok)).json()
    assert after_v3["active_version_id"] == v2_ver_id

    # Cannot delete active version; can delete historical v1
    assert (
        client.delete(
            f"/api/documents/{paper_id}/versions/{v2_ver_id}",
            headers=_auth_header(admin_tok),
        ).status_code
        == 409
    )
    assert (
        client.delete(
            f"/api/documents/{paper_id}/versions/{v1_ver_id}",
            headers=_auth_header(admin_tok),
        ).status_code
        == 200
    )

    # Archive removes from list/search/graph; restore brings back
    assert client.post(f"/api/documents/{grant_id}/archive", headers=_auth_header(admin_tok)).status_code == 200
    assert client.get(f"/api/documents/{grant_id}", headers=_auth_header(admin_tok)).status_code == 404
    assert client.get(f"/api/graph?document_id={grant_id}", headers=_auth_header(admin_tok)).status_code == 404
    assert client.post(f"/api/documents/{grant_id}/restore", headers=_auth_header(admin_tok)).status_code == 200
    assert client.get(f"/api/documents/{grant_id}", headers=_auth_header(admin_tok)).status_code == 200

    # Permanent deletion: staff forbidden (403); admin succeeds; files unlinked; audit survives!
    assert (
        client.request(
            "DELETE",
            f"/api/documents/{paper_id}",
            headers=_auth_header(staff_tok),
            json={"confirm": True, "reason": "Unauthorized attempt"},
        ).status_code
        == 403
    )

    del_resp = client.request(
        "DELETE",
        f"/api/documents/{paper_id}",
        headers=_auth_header(admin_tok),
        json={"confirm": True, "reason": "Duplicate obsolete paper"},
    )
    assert del_resp.status_code == 200
    assert client.get(f"/api/documents/{paper_id}", headers=_auth_header(admin_tok)).status_code == 404

    # Audit log survived deletion AND PostgreSQL trigger blocks UPDATE/DELETE on audit_logs!
    with factory() as s:
        del_audit = s.scalar(
            sa.select(db_mod.AuditLog).where(
                db_mod.AuditLog.document_id == uuid.UUID(paper_id),
                db_mod.AuditLog.action == "DOCUMENT_DELETED",
            )
        )
        assert del_audit is not None
        assert del_audit.details["reason"] == "Duplicate obsolete paper"

        with pytest.raises(Exception):
            s.execute(sa.text("DELETE FROM audit_logs WHERE id = :id"), {"id": del_audit.id})
        s.rollback()
        with pytest.raises(Exception):
            s.execute(sa.text("UPDATE audit_logs SET actor_label = 'TAMPERED' WHERE id = :id"), {"id": del_audit.id})
        s.rollback()


def test_faculty_viewer_rbac_validation_guards_and_audit_csv(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]

    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    faculty_tok = _login(client, "faculty", "FacultyDemo!2025")["access_token"]
    viewer_tok = _login(client, "viewer", "ViewerDemo!2025")["access_token"]
    stu1_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]

    # 1. Invalid intelligence payloads rejected cleanly without partial persistence
    def bad_vec_stub(path: str, progress, candidates):
        return {
            "category": "RESEARCH_PAPER",
            "group": "FACULTY",
            "classification_score": 0.9,
            "category_scores": {"RESEARCH_PAPER": 0.9},
            "sensitivity": "INTERNAL",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Bad Vector Paper",
            "metadata": {},
            "pages": [{"page_number": 1, "text": "Text", "ocr_confidence": 0.9, "method": "DIGITAL"}],
            "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Text", "embedding": [0.1, 0.2]}],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", bad_vec_stub, raising=False)
    up_bad = client.post(
        "/api/documents/upload",
        headers=_auth_header(faculty_tok),
        files=[("files", ("badvec.pdf", _make_pdf_bytes("BAD_VEC"), "application/pdf"))],
    )
    assert up_bad.status_code == 202
    bad_job_id = up_bad.json()["items"][0]["job_id"]
    assert worker_mod.process_once(factory) is True
    j_bad = client.get(f"/api/jobs/{bad_job_id}", headers=_auth_header(faculty_tok)).json()
    assert j_bad["status"] == "FAILED"
    assert j_bad["error_code"] == "INVALID_VECTOR"

    # 2. Unauthorized existing_id injection rejected
    def spoofed_entity_id_stub(path: str, progress, candidates):
        return {
            "category": "RESEARCH_PAPER",
            "group": "FACULTY",
            "classification_score": 0.9,
            "category_scores": {"RESEARCH_PAPER": 0.9},
            "sensitivity": "INTERNAL",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Spoofed Entity Paper",
            "metadata": {},
            "pages": [{"page_number": 1, "text": "Text", "ocr_confidence": 0.9, "method": "DIGITAL"}],
            "embeddings": [],
            "entities": [
                {
                    "key": "e1",
                    "type": "FACULTY",
                    "canonical_name": "Prof X",
                    "normalized_name": "prof x",
                    "identifier": "FAC-01",
                    "existing_id": str(uuid.uuid4()),
                    "confidence": 0.95,
                    "status": "CONFIRMED",
                    "page_number": 1,
                    "evidence": "Prof X",
                }
            ],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", spoofed_entity_id_stub, raising=False)
    up_spoof = client.post(
        "/api/documents/upload",
        headers=_auth_header(faculty_tok),
        files=[("files", ("spoof.pdf", _make_pdf_bytes("SPOOF_ID"), "application/pdf"))],
    )
    spoof_job_id = up_spoof.json()["items"][0]["job_id"]
    assert worker_mod.process_once(factory) is True
    assert client.get(f"/api/jobs/{spoof_job_id}", headers=_auth_header(admin_tok)).json()["error_code"] == "UNAUTHORIZED_ENTITY_ID"

    # 3. Valid faculty paper visible to FACULTY and VIEWER; VIEWER cannot edit/archive; STUDENT cannot see
    def good_faculty_stub(path: str, progress, candidates):
        return {
            "category": "RESEARCH_PAPER",
            "group": "FACULTY",
            "classification_score": 0.92,
            "category_scores": {"RESEARCH_PAPER": 0.92},
            "sensitivity": "INTERNAL",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Faculty AI Survey",
            "metadata": {},
            "pages": [{"page_number": 1, "text": "Faculty AI survey content", "ocr_confidence": None, "method": "DIGITAL"}],
            "embeddings": [],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", good_faculty_stub, raising=False)
    up_fac = client.post(
        "/api/documents/upload",
        headers=_auth_header(faculty_tok),
        files=[("files", ("fac.pdf", _make_pdf_bytes("FAC_OK"), "application/pdf"))],
    )
    fac_doc_id = up_fac.json()["items"][0]["document_id"]
    assert worker_mod.process_once(factory) is True

    assert client.get(f"/api/documents/{fac_doc_id}", headers=_auth_header(viewer_tok)).status_code == 200
    assert client.get(f"/api/documents/{fac_doc_id}", headers=_auth_header(stu1_tok)).status_code == 404
    assert client.post(f"/api/documents/{fac_doc_id}/archive", headers=_auth_header(viewer_tok)).status_code == 403
    assert client.get("/api/audit", headers=_auth_header(faculty_tok)).status_code == 403
    assert client.get("/api/audit", headers=_auth_header(viewer_tok)).status_code == 403

    # 4. Student visibility automatically cleared when student_roll is edited
    def stu_doc_stub(path: str, progress, candidates):
        return {
            "category": "SCHOLARSHIP",
            "group": "STUDENT",
            "classification_score": 0.95,
            "category_scores": {"SCHOLARSHIP": 0.95},
            "sensitivity": "RESTRICTED",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Scholarship Letter",
            "metadata": {"student_roll": "22BTCS088"},
            "pages": [{"page_number": 1, "text": "Scholarship awarded to 22BTCS088", "ocr_confidence": 0.95, "method": "DIGITAL"}],
            "embeddings": [],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", stu_doc_stub, raising=False)
    up_sch = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("sch.pdf", _make_pdf_bytes("SCHOLARSHIP_OK"), "application/pdf"))],
    )
    sch_id = up_sch.json()["items"][0]["document_id"]
    assert worker_mod.process_once(factory) is True

    sch_doc = client.get(f"/api/documents/{sch_id}", headers=_auth_header(admin_tok)).json()
    rev = client.post(
        f"/api/documents/{sch_id}/review",
        headers=_auth_header(admin_tok),
        json={"expected_updated_at": sch_doc["updated_at"], "reason": "Approve", "student_visible": True},
    )
    assert rev.json()["student_visible"] is True
    assert client.get(f"/api/documents/{sch_id}", headers=_auth_header(stu1_tok)).status_code == 200

    # Change student_roll -> student_visible automatically cleared!
    edited = client.patch(
        f"/api/documents/{sch_id}/metadata",
        headers=_auth_header(admin_tok),
        json={
            "expected_updated_at": rev.json()["updated_at"],
            "reason": "=INJECT_TEST",
            "student_roll": "22BTCS099",
        },
    )
    assert edited.status_code == 200
    assert edited.json()["student_visible"] is False
    assert client.get(f"/api/documents/{sch_id}", headers=_auth_header(stu1_tok)).status_code == 404

    # Audit CSV export works and sanitizes formula-like fields
    audit_csv = client.get("/api/audit/export", headers=_auth_header(admin_tok))
    assert audit_csv.status_code == 200
    assert "METADATA_UPDATED" in audit_csv.text


def test_student_identity_verification_page_image_and_highlighted_dates(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]
    auth_mod.signup_limiter.reset()
    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]

    # Self-registered student starts unverified (identity_verified=False)
    signup_resp = client.post(
        "/api/auth/signup",
        json={
            "username": "stu_verify_test",
            "password": "StrongPassword!1",
            "display_name": "Aarav Mehta",
            "portal": "STUDENT",
            "roll_number": "SYN-BT-055",
        },
    )
    assert signup_resp.status_code == 201
    stu_data = signup_resp.json()
    assert stu_data["user"]["identity_verified"] is False
    stu_tok = stu_data["access_token"]
    stu_id = stu_data["user"]["id"]

    def intern_stub(path: str, progress, candidates):
        return {
            "category": "INTERNSHIP",
            "group": "STUDENT",
            "classification_score": 0.94,
            "category_scores": {"INTERNSHIP": 0.94},
            "sensitivity": "RESTRICTED",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Internship Certificate - Aster Forge Labs",
            "metadata": {"student_roll": "SYN-BT-055", "document_date": "2024-09-01"},
            "pages": [{"page_number": 1, "text": "Industrial internship completion record Date: 2024-09-01 Student: Aarav Mehta (SYN-BT-055)", "ocr_confidence": 0.93, "method": "OCR"}],
            "embeddings": [],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", intern_stub, raising=False)
    up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[("files", ("intern_png.png", _make_png_bytes(), "image/png"))],
    )
    assert up.status_code == 202
    doc_id = up.json()["items"][0]["document_id"]
    assert worker_mod.process_once(factory) is True

    # Replace stored fake PNG bytes with a real valid 40x40 PNG so page/image endpoint can decode it
    from PIL import Image
    import io as _io
    buf = _io.BytesIO()
    Image.new("RGB", (40, 40), (245, 248, 245)).save(buf, format="PNG")
    with factory() as s:
        ver = s.scalar(sa.select(db_mod.DocumentVersion).where(db_mod.DocumentVersion.document_id == uuid.UUID(doc_id)))
        assert ver is not None
        Path(env_setup["storage_dir"] / ver.storage_path).write_bytes(buf.getvalue())

    doc = client.get(f"/api/documents/{doc_id}", headers=_auth_header(admin_tok)).json()
    rev = client.post(
        f"/api/documents/{doc_id}/review",
        headers=_auth_header(admin_tok),
        json={"expected_updated_at": doc["updated_at"], "reason": "Approve internship", "student_visible": True},
    )
    assert rev.status_code == 200

    # Even with student_visible=True, unverified self-signup student sees 0 real records!
    assert client.get("/api/documents", headers=_auth_header(stu_tok)).json()["total"] == 0
    assert client.get(f"/api/documents/{doc_id}", headers=_auth_header(stu_tok)).status_code == 404
    assert client.get(f"/api/documents/{doc_id}/pages/1/image", headers=_auth_header(stu_tok)).status_code == 404
    csv_unverified = client.get("/api/search/export", headers=_auth_header(stu_tok))
    assert len(list(csv.reader(io.StringIO(csv_unverified.text)))) == 1

    # Admin verifies student identity -> real records become available
    verify_resp = client.patch(
        f"/api/users/{stu_id}",
        headers=_auth_header(admin_tok),
        json={"identity_verified": True},
    )
    assert verify_resp.status_code == 200
    assert verify_resp.json()["identity_verified"] is True

    assert client.get("/api/documents", headers=_auth_header(stu_tok)).json()["total"] == 1
    img_resp = client.get(f"/api/documents/{doc_id}/pages/1/image", headers=_auth_header(stu_tok))
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"].startswith("image/png")
    assert img_resp.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Highlighted date search across DD/MM/YYYY and Month YYYY formats
    dmy_search = client.get("/api/search?q=01/09/2024", headers=_auth_header(admin_tok)).json()
    assert dmy_search["total"] == 1
    assert "[[MATCH]]" in (dmy_search["items"][0]["snippet"] or "")

    mon_search = client.get("/api/search?q=September+2024", headers=_auth_header(admin_tok)).json()
    assert mon_search["total"] == 1
    assert "[[MATCH]]" in (mon_search["items"][0]["snippet"] or "")

    # Admin permanent delete preserves title/filename/reason in audit record
    del_resp = client.request(
        "DELETE",
        f"/api/documents/{doc_id}",
        headers=_auth_header(admin_tok),
        json={"confirm": True, "reason": "Demo cleanup check"},
    )
    assert del_resp.status_code == 200
    del_audit = client.get(f"/api/audit?action=DOCUMENT_DELETED&document_id={doc_id}", headers=_auth_header(admin_tok)).json()
    assert del_audit["total"] == 1
    assert del_audit["items"][0]["details"]["reason"] == "Demo cleanup check"
    assert del_audit["items"][0]["details"]["title"] == "Internship Certificate - Aster Forge Labs"
    assert del_audit["items"][0]["details"]["filename"] == "intern_png.png"


def test_admin_only_delete_document_and_version(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]
    storage_dir: Path = env_setup["storage_dir"]

    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    staff_tok = _login(client, "staff", "StaffDemo!2025")["access_token"]
    faculty_tok = _login(client, "faculty", "FacultyDemo!2025")["access_token"]
    viewer_tok = _login(client, "viewer", "ViewerDemo!2025")["access_token"]
    stu1_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]

    def doc_stub(path: str, progress, candidates):
        return {
            "category": "OFFICIAL_NOTICE",
            "group": "DEPARTMENT",
            "classification_score": 0.92,
            "category_scores": {"OFFICIAL_NOTICE": 0.92},
            "sensitivity": "INTERNAL",
            "sensitivity_flags": [],
            "status": "READY",
            "review_reasons": [],
            "title": "Delete Verification Notice",
            "metadata": {"document_date": "2026-04-01", "reference_number": "NOT-DEL-01"},
            "pages": [{"page_number": 1, "text": "Notice body for deletion check", "ocr_confidence": 0.96, "method": "DIGITAL"}],
            "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Notice body for deletion check", "embedding": _unit_vec(12)}],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", doc_stub, raising=False)
    up_v1 = client.post(
        "/api/documents/upload",
        headers=_auth_header(staff_tok),
        files=[("files", ("notice_v1.pdf", _make_pdf_bytes("DEL_V1"), "application/pdf"))],
    )
    assert up_v1.status_code == 202
    doc_id = up_v1.json()["items"][0]["document_id"]
    v1_id = up_v1.json()["items"][0]["version_id"]
    assert worker_mod.process_once(factory) is True

    up_v2 = client.post(
        f"/api/documents/{doc_id}/versions",
        headers=_auth_header(staff_tok),
        files={"file": ("notice_v2.pdf", _make_pdf_bytes("DEL_V2"), "application/pdf")},
    )
    assert up_v2.status_code == 202
    v2_id = up_v2.json()["version_id"]
    assert worker_mod.process_once(factory) is True

    with factory() as s:
        v1_row = s.get(db_mod.DocumentVersion, uuid.UUID(v1_id))
        v2_row = s.get(db_mod.DocumentVersion, uuid.UUID(v2_id))
        assert v1_row is not None and v2_row is not None
        v1_file = storage_dir / v1_row.storage_path
        v2_file = storage_dir / v2_row.storage_path
        assert v1_file.exists() and v2_file.exists()

    # Non-admins cannot delete a file version
    for tok in (staff_tok, faculty_tok, viewer_tok, stu1_tok):
        assert client.delete(f"/api/documents/{doc_id}/versions/{v1_id}", headers=_auth_header(tok)).status_code == 403

    # Admin cannot delete the currently active version
    assert client.delete(f"/api/documents/{doc_id}/versions/{v2_id}", headers=_auth_header(admin_tok)).status_code == 409

    # Admin can delete historical version v1 (removes DB row + file, leaves VERSION_DELETED audit)
    del_v1 = client.delete(f"/api/documents/{doc_id}/versions/{v1_id}", headers=_auth_header(admin_tok))
    assert del_v1.status_code == 200
    assert not v1_file.exists()
    with factory() as s:
        assert s.get(db_mod.DocumentVersion, uuid.UUID(v1_id)) is None
        ver_audit = s.scalar(
            sa.select(db_mod.AuditLog).where(
                db_mod.AuditLog.document_id == uuid.UUID(doc_id),
                db_mod.AuditLog.action == "VERSION_DELETED",
            )
        )
        assert ver_audit is not None

    # Non-admins cannot delete the document record
    for tok in (staff_tok, faculty_tok, viewer_tok, stu1_tok):
        resp = client.request(
            "DELETE",
            f"/api/documents/{doc_id}",
            headers=_auth_header(tok),
            json={"confirm": True, "reason": "Unauthorized delete attempt"},
        )
        assert resp.status_code == 403

    # Admin permanently deletes document from DB and disk, leaving DOCUMENT_DELETED audit record
    del_doc = client.request(
        "DELETE",
        f"/api/documents/{doc_id}",
        headers=_auth_header(admin_tok),
        json={"confirm": True, "reason": "Verified admin deletion"},
    )
    assert del_doc.status_code == 200
    assert not v2_file.exists()

    with factory() as s:
        doc_uuid = uuid.UUID(doc_id)
        assert s.get(db_mod.Document, doc_uuid) is None
        assert s.scalar(sa.select(db_mod.DocumentVersion).where(db_mod.DocumentVersion.document_id == doc_uuid)) is None
        assert s.scalar(sa.select(db_mod.DocumentPage).where(db_mod.DocumentPage.version_id == uuid.UUID(v2_id))) is None
        assert s.scalar(sa.select(db_mod.DocumentEmbedding).where(db_mod.DocumentEmbedding.version_id == uuid.UUID(v2_id))) is None

        doc_audit = s.scalar(
            sa.select(db_mod.AuditLog).where(
                db_mod.AuditLog.document_id == doc_uuid,
                db_mod.AuditLog.action == "DOCUMENT_DELETED",
            )
        )
        assert doc_audit is not None
        assert doc_audit.details["reason"] == "Verified admin deletion"


def test_assistant_strict_context_isolation_and_structured_contract(env_setup, monkeypatch):
    client: TestClient = env_setup["client"]
    factory = env_setup["factory"]

    admin_tok = _login(client, "admin", "AdminDemo!2025")["access_token"]
    stu1_tok = _login(client, "student1", "StudentDemo!2025")["access_token"]

    def multi_stub(path: str, progress, candidates):
        raw = Path(path).read_bytes()
        if b"DOC_A" in raw:
            return {
                "category": "GRANT_SANCTION",
                "group": "FACULTY",
                "classification_score": 0.94,
                "category_scores": {"GRANT_SANCTION": 0.94},
                "sensitivity": "INTERNAL",
                "sensitivity_flags": [],
                "status": "READY",
                "review_reasons": [],
                "title": "Alpha Grant Sanction",
                "metadata": {
                    "document_date": "2024-08-14",
                    "amount": "500000.00",
                    "reference_number": "GR-ALPHA-01",
                    "faculty_name": "Dr. Asha Rao",
                },
                "pages": [{"page_number": 1, "text": "Alpha Grant GR-ALPHA-01 for Dr. Asha Rao amount 500000.", "ocr_confidence": 0.97, "method": "DIGITAL"}],
                "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Alpha Grant GR-ALPHA-01 for Dr. Asha Rao amount 500000.", "embedding": _unit_vec(1)}],
                "entities": [{"type": "FACULTY", "name": "Dr. Asha Rao", "canonical_name": "Dr. Asha Rao", "page_number": 1, "confidence": 0.95}],
                "relationships": [],
            }
        if b"DOC_B" in raw:
            return {
                "category": "UNKNOWN",
                "group": "DEPARTMENT",
                "classification_score": 0.41,
                "category_scores": {"UNKNOWN": 0.41},
                "sensitivity": "RESTRICTED",
                "sensitivity_flags": [],
                "status": "NEEDS_REVIEW",
                "review_reasons": ["Low classification confidence"],
                "title": "Beta Draft Document",
                "metadata": {
                    "document_date": "2024-09-01",
                    "reference_number": "REF-BETA-02",
                },
                "pages": [{"page_number": 1, "text": "Beta Draft REF-BETA-02 dated 2024-09-01.", "ocr_confidence": 0.89, "method": "DIGITAL"}],
                "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Beta Draft REF-BETA-02 dated 2024-09-01.", "embedding": _unit_vec(2)}],
                "entities": [{"type": "FACULTY", "name": "Dr. Asha Rao", "canonical_name": "Dr. Asha Rao", "page_number": 1, "confidence": 0.90}],
                "relationships": [],
            }
        return {
            "category": "UFM",
            "group": "DEPARTMENT",
            "classification_score": 0.95,
            "category_scores": {"UFM": 0.95},
            "sensitivity": "CONFIDENTIAL",
            "sensitivity_flags": ["DISCIPLINARY"],
            "status": "READY",
            "review_reasons": [],
            "title": "Confidential UFM Record",
            "metadata": {"document_date": "2025-01-10", "reference_number": "UFM-999"},
            "pages": [{"page_number": 1, "text": "Confidential UFM-999 disciplinary case.", "ocr_confidence": 0.95, "method": "DIGITAL"}],
            "embeddings": [{"chunk_index": 0, "page_number": 1, "text": "Confidential UFM-999 disciplinary case.", "embedding": _unit_vec(3)}],
            "entities": [],
            "relationships": [],
        }

    monkeypatch.setattr(intelligence, "process_document", multi_stub, raising=False)

    up = client.post(
        "/api/documents/upload",
        headers=_auth_header(admin_tok),
        files=[
            ("files", ("doc_a.pdf", _make_pdf_bytes("DOC_A"), "application/pdf")),
            ("files", ("doc_b.pdf", _make_pdf_bytes("DOC_B"), "application/pdf")),
            ("files", ("doc_c_ufm.pdf", _make_pdf_bytes("DOC_C"), "application/pdf")),
        ],
    )
    assert up.status_code == 202
    doc_a_id, doc_b_id, doc_c_id = [it["document_id"] for it in up.json()["items"]]
    for _ in range(3):
        assert worker_mod.process_once(factory) is True

    # 1. Single-document strict isolation: graph expansion OFF by default must not leak doc_b or doc_c
    q1 = client.post(
        "/api/assistant/query",
        headers=_auth_header(admin_tok),
        json={"question": "Summarize this document", "document_ids": [doc_a_id]},
    )
    assert q1.status_code == 200
    body1 = q1.json()
    assert body1["answer_type"] == "summary"
    assert body1["verification_status"] == "verified_evidence"
    assert body1["scope"]["graph_expansion_enabled"] is False
    assert [d["id"] for d in body1["scoped_documents"]] == [doc_a_id]
    assert all(c["document_id"] == doc_a_id for c in body1["citations"])

    # 2. Multi-document comparison returns structured table data, flags needs_verification for UNKNOWN/NEEDS_REVIEW
    q2 = client.post(
        "/api/assistant/query",
        headers=_auth_header(admin_tok),
        json={"question": "Compare dates, amounts, and references", "document_ids": [doc_a_id, doc_b_id]},
    )
    assert q2.status_code == 200
    body2 = q2.json()
    assert body2["answer_type"] == "comparison"
    assert body2["verification_status"] == "needs_verification"
    assert len(body2["limitations"]) >= 1
    assert {d["id"] for d in body2["scoped_documents"]} == {doc_a_id, doc_b_id}
    assert doc_c_id not in {c["document_id"] for c in body2["citations"]}
    assert body2["structured"] is not None
    assert len(body2["structured"]["documents"]) == 2
    amount_row = next(f for f in body2["structured"]["fields"] if f["name"] == "Amount")
    val_b = next(v for v in amount_row["values"] if v["document_id"] == doc_b_id)
    assert val_b["value"] is None

    # 3. Context change does not reuse previous document contents via history
    q3 = client.post(
        "/api/assistant/query",
        headers=_auth_header(admin_tok),
        json={
            "question": "What is the grant amount?",
            "document_ids": [doc_b_id],
            "history": [
                {"role": "user", "content": "What is the grant amount?", "document_ids": [doc_a_id]},
                {"role": "assistant", "content": "500000.00", "document_ids": [doc_a_id]},
            ],
        },
    )
    assert q3.status_code == 200
    body3 = q3.json()
    assert "500000" not in body3["answer"]
    assert all(c["document_id"] == doc_b_id for c in body3["citations"])

    # 4. Student RBAC blocks unauthorized UFM/confidential documents
    q_stu = client.post(
        "/api/assistant/query",
        headers=_auth_header(stu1_tok),
        json={"question": "What is UFM-999?", "document_ids": [doc_c_id]},
    )
    assert q_stu.status_code == 200
    assert q_stu.json()["insufficient_evidence"] is True
    assert q_stu.json()["scoped_documents"] == []
