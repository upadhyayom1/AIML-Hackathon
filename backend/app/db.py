from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import uuid
from collections.abc import Generator
from datetime import date, datetime, timezone
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import psycopg
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

ROLES = ("ADMIN", "FACULTY", "STAFF", "VIEWER", "STUDENT")
GROUPS = ("FACULTY", "DEPARTMENT", "STUDENT", "UNKNOWN")
SENSITIVITIES = ("PUBLIC", "INTERNAL", "RESTRICTED", "CONFIDENTIAL", "UNKNOWN")
DOCUMENT_STATUSES = ("PROCESSING", "READY", "NEEDS_REVIEW", "FAILED")
JOB_STATUSES = (
    "QUEUED",
    "VALIDATING",
    "OCR",
    "CLASSIFYING",
    "EXTRACTING",
    "EMBEDDING",
    "LINKING",
    "COMMITTING",
    "COMPLETED",
    "FAILED",
)
ACTIVE_JOB_STATUSES = (
    "QUEUED",
    "VALIDATING",
    "OCR",
    "CLASSIFYING",
    "EXTRACTING",
    "EMBEDDING",
    "LINKING",
    "COMMITTING",
)
ENTITY_TYPES = (
    "STUDENT",
    "FACULTY",
    "PERSON",
    "GRANT",
    "PROJECT",
    "ORGANIZATION",
    "PATENT",
    "PAPER",
    "TOPIC",
)
RELATION_TYPES = (
    "FUNDS",
    "AWARDED_BY",
    "LEADS",
    "AUTHORED",
    "INVENTED",
    "ACKNOWLEDGES_GRANT",
    "SUPERVISES",
    "WORKED_ON",
    "INTERNED_AT",
    "RELATED_TO",
    "POSSIBLE_SAME_AS",
)
AUDIT_ACTIONS = (
    "DOCUMENT_UPLOADED",
    "OCR_STARTED",
    "OCR_COMPLETED",
    "OCR_FAILED",
    "DOCUMENT_CLASSIFIED",
    "METADATA_UPDATED",
    "REVIEWED",
    "VERSION_CREATED",
    "VERSION_PROMOTED",
    "VERSION_DELETED",
    "DOCUMENT_ARCHIVED",
    "DOCUMENT_RESTORED",
    "DOCUMENT_DELETED",
    "USER_CREATED",
    "ROLE_CHANGED",
    "STUDENT_SUBMISSION_CREATED",
    "CORRECTION_UPLOADED",
    "OWNERSHIP_ASSIGNED",
    "RECIPIENT_CHANGED",
    "SUBMISSION_APPROVED",
    "SUBMISSION_REJECTED",
    "CORRECTION_REQUESTED",
    "DOCUMENT_PUBLISHED",
    "DOCUMENT_WITHDRAWN",
    "DOCUMENT_DOWNLOADED",
    "ROUTING_UPDATED",
    "REVIEWER_ASSIGNED",
)
STUDENT_ALLOWED_CATEGORIES = ("INTERNSHIP", "SCHOLARSHIP", "BT_PROJECT", "MBA_RECORD", "OFFICIAL_NOTICE")
SUBMISSION_TYPES = ("ADMIN_TO_STUDENT", "STUDENT_TO_DEPARTMENT", "STUDENT_SELF", "DEPARTMENT_RECORD")
INTENDED_RECIPIENT_TYPES = ("STUDENT", "DEPARTMENT", "SELF", "UNKNOWN")
ROUTING_STATUSES = (
    "PROCESSING",
    "NEEDS_OWNER_VERIFICATION",
    "UNASSIGNED",
    "PENDING_ADMIN_APPROVAL",
    "STUDENT_VISIBLE",
    "INCOMING_SUBMISSION",
    "UNDER_REVIEW",
    "NEEDS_CORRECTION",
    "APPROVED",
    "REJECTED",
    "WITHDRAWN",
    "DEPARTMENT_LIBRARY",
)
REVIEW_STATUSES = ("PENDING", "SUBMITTED", "PROCESSING", "UNDER_REVIEW", "NEEDS_CORRECTION", "APPROVED", "REJECTED")

# Confirmed 14-category taxonomy derived from the official dataset templates.
# Demo grant sanctions (non-recurring capital grant with Principal Investigator) belong in
# GRANT_SANCTION -> FACULTY; departmental recurring allocations belong in RECURRING_GRANT -> DEPARTMENT.
BASE_CATEGORY_GROUPS: dict[str, str] = {
    "INTERNSHIP": "STUDENT",
    "SCHOLARSHIP": "STUDENT",
    "BT_PROJECT": "STUDENT",
    "MBA_RECORD": "STUDENT",
    "RESEARCH_PAPER": "FACULTY",
    "PATENT": "FACULTY",
    "GRANT_SANCTION": "FACULTY",
    "PROJECT_PROPOSAL": "FACULTY",
    "GRANT_UTILIZATION": "FACULTY",
    "SUPERVISION_REGISTER": "FACULTY",
    "PHD_PROGRESS": "FACULTY",
    "OFFICIAL_NOTICE": "DEPARTMENT",
    "RECURRING_GRANT": "DEPARTMENT",
    "UFM": "DEPARTMENT",
    "UNKNOWN": "UNKNOWN",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://campusvault:campusvault_dev_pw@localhost:5432/campusvault"
    jwt_secret: str = "dev-only-jwt-secret-change-in-production-32bytes"
    jwt_ttl_minutes: int = 60
    storage_dir: str = "./storage"
    model_dir: str = "./models"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_file_bytes: int = 52428800
    max_batch: int = 20
    max_pages: int = 200
    worker_poll_seconds: float = 1.0
    worker_lease_seconds: int = 120
    worker_heartbeat_seconds: int = 20
    worker_max_attempts: int = 3
    taxonomy_file: str | None = None
    login_rate_limit_max: int = 10
    login_rate_limit_window_seconds: int = 60
    semantic_max_concurrency: int = 2
    semantic_timeout_seconds: float = 5.0

    seed_admin_password: str = "AdminDemo!2025"
    seed_staff_password: str = "StaffDemo!2025"
    seed_faculty_password: str = "FacultyDemo!2025"
    seed_viewer_password: str = "ViewerDemo!2025"
    seed_student_password: str = "StudentDemo!2025"

    assistant_llm_provider: str = "extractive"
    assistant_llm_model: str = "gemini-flash-latest"
    assistant_llm_api_key: str = ""

    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def storage_root(self) -> Path:
        root = Path(self.storage_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        return root


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def get_category_groups() -> dict[str, str]:
    mapping = dict(BASE_CATEGORY_GROUPS)
    tax_file = get_settings().taxonomy_file
    if tax_file:
        path = Path(tax_file)
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key, group in loaded.items():
                    code = str(key).strip().upper()
                    grp = str(group).strip().upper()
                    if code and grp in GROUPS:
                        mapping[code] = grp
    return mapping


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def normalize_username(username: str) -> str:
    return re.sub(r"\s+", "", username.strip()).lower()


def normalize_roll(roll: str | None) -> str | None:
    if roll is None:
        return None
    cleaned = re.sub(r"[\s\-_]+", "", roll.strip()).upper()
    return cleaned or None


def normalize_identifier(identifier: str | None) -> str | None:
    if identifier is None:
        return None
    cleaned = re.sub(r"\s+", "", identifier.strip()).upper()
    return cleaned or None


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"\s+", " ", text).strip()


class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.extra = extra or {}


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(sa.Text, unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(sa.Text, nullable=False)
    display_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    role: Mapped[str] = mapped_column(sa.Text, nullable=False)
    roll_number: Mapped[str | None] = mapped_column(sa.Text, unique=True, nullable=True)
    active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    identity_verified: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False)
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    pending_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    category: Mapped[str] = mapped_column(sa.Text, nullable=False, default="UNKNOWN")
    group_name: Mapped[str] = mapped_column(sa.Text, nullable=False, default="UNKNOWN")
    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    sensitivity: Mapped[str] = mapped_column(sa.Text, nullable=False, default="UNKNOWN")
    sensitivity_flags: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, default="PROCESSING")
    review_reasons: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    classification_score: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    category_scores: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    classification_evidence: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    field_evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    student_roll: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    document_date: Mapped[date | None] = mapped_column(sa.Date, nullable=True)
    amount: Mapped[Decimal | None] = mapped_column(sa.Numeric, nullable=True)
    reference_number: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    student_visible: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True)
    uploader_role: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    owner_student_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True)
    recipient_student_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True)
    intended_recipient_type: Mapped[str] = mapped_column(sa.Text, nullable=False, default="DEPARTMENT")
    submission_type: Mapped[str] = mapped_column(sa.Text, nullable=False, default="DEPARTMENT_RECORD")
    routing_status: Mapped[str] = mapped_column(sa.Text, nullable=False, default="DEPARTMENT_LIBRARY")
    review_status: Mapped[str] = mapped_column(sa.Text, nullable=False, default="PENDING")
    review_remarks: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    internal_remarks: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    assigned_reviewer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    detected_student_rolls: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    archived_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)

    versions: Mapped[list[DocumentVersion]] = relationship(
        "DocumentVersion",
        back_populates="document",
        foreign_keys="DocumentVersion.document_id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DocumentVersion(Base):
    __tablename__ = "document_versions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(sa.Text, nullable=False)
    storage_path: Mapped[str] = mapped_column(sa.Text, unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    document: Mapped[Document] = relationship(
        "Document",
        back_populates="versions",
        foreign_keys=[document_id],
    )
    job: Mapped[Job | None] = relationship(
        "Job",
        back_populates="version",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DocumentPage(Base):
    __tablename__ = "document_pages"

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    page_number: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    ocr_confidence: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
    method: Mapped[str] = mapped_column(sa.Text, nullable=False, default="UNKNOWN")
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        sa.Computed("to_tsvector('simple', coalesce(text, ''))", persisted=True),
    )


class DocumentEmbedding(Base):
    __tablename__ = "document_embeddings"

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    chunk_index: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    page_number: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, default="QUEUED")
    progress: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    available_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)

    version: Mapped[DocumentVersion] = relationship("DocumentVersion", back_populates="job")


class Entity(Base):
    __tablename__ = "entities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    canonical_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    identifier: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)


class DocumentEntity(Base):
    __tablename__ = "document_entities"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    mention_name: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    evidence: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    confidence: Mapped[float] = mapped_column(sa.Float, nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, default="CONFIRMED")


class Relationship(Base):
    __tablename__ = "relationships"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    relation_type: Mapped[str] = mapped_column(sa.Text, nullable=False)


class RelationshipEvidence(Base):
    __tablename__ = "relationship_evidence"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    relationship_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("relationships.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("document_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_number: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    evidence: Mapped[str] = mapped_column(sa.Text, nullable=False, default="")
    confidence: Mapped[float] = mapped_column(sa.Float, nullable=False)
    status: Mapped[str] = mapped_column(sa.Text, nullable=False, default="CONFIRMED")
    is_user_assertion: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    actor_label: Mapped[str] = mapped_column(sa.Text, nullable=False)
    action: Mapped[str] = mapped_column(sa.Text, nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    sensitivity_snapshot: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    owner_id_snapshot: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    group_snapshot: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        sa.ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=True,
    )
    type: Mapped[str] = mapped_column(sa.Text, nullable=False)
    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    message: Mapped[str] = mapped_column(sa.Text, nullable=False)
    is_read: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)


class PendingFileDeletion(Base):
    __tablename__ = "pending_file_deletions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    storage_path: Mapped[str] = mapped_column(sa.Text, nullable=False)
    attempts: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True), nullable=False, default=utcnow)


_engine: sa.Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_engine_url: str | None = None


def get_engine(database_url: str | None = None) -> sa.Engine:
    global _engine, _session_factory, _engine_url
    url = database_url or get_settings().database_url
    if _engine is None or _engine_url != url:
        if _engine is not None:
            _engine.dispose()
        _engine = sa.create_engine(
            url,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=10,
            future=True,
        )
        _session_factory = sessionmaker(bind=_engine, autoflush=False, autocommit=False, expire_on_commit=False)
        _engine_url = url
    return _engine


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    get_engine(database_url)
    assert _session_factory is not None
    return _session_factory


def get_db() -> Generator[Session, None, None]:
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def reset_db_cache() -> None:
    global _engine, _session_factory, _engine_url
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None
    _engine_url = None
    get_settings.cache_clear()


def record_audit(
    db: Session,
    *,
    action: str,
    actor_id: uuid.UUID | None,
    actor_label: str,
    document_id: uuid.UUID | None = None,
    version_id: uuid.UUID | None = None,
    sensitivity_snapshot: str | None = None,
    owner_id_snapshot: uuid.UUID | None = None,
    group_snapshot: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor_id=actor_id,
        actor_label=actor_label,
        action=action,
        document_id=document_id,
        version_id=version_id,
        sensitivity_snapshot=sensitivity_snapshot,
        owner_id_snapshot=owner_id_snapshot,
        group_snapshot=group_snapshot,
        details=details or {},
    )
    db.add(entry)
    return entry


def get_intelligence_callable(name: str) -> Any | None:
    """Safely look up Harsh's intelligence function without failing if not yet implemented."""
    import importlib

    try:
        mod = importlib.import_module("intelligence")
    except Exception:
        return None
    fn = getattr(mod, name, None)
    return fn if callable(fn) else None


def parse_uuid(value: str, field_name: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError) as exc:
        raise AppError(400, "INVALID_UUID", f"Invalid {field_name}") from exc


def apply_schema(database_url: str | None = None, schema_path: Path | None = None) -> None:
    url = (database_url or get_settings().database_url).replace("postgresql+psycopg://", "postgresql://")
    sql_path = schema_path or (Path(__file__).resolve().parent.parent / "schema.sql")
    sql_text = sql_path.read_text(encoding="utf-8")
    with psycopg.connect(url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql_text)


def seed_demo_users(database_url: str | None = None) -> list[dict[str, str]]:
    from app.auth import hash_password

    settings = get_settings()
    factory = get_session_factory(database_url)
    demo_specs = [
        ("admin", settings.seed_admin_password, "System Administrator", "ADMIN", None),
        ("staff", settings.seed_staff_password, "Department Staff", "STAFF", None),
        ("faculty", settings.seed_faculty_password, "Faculty Member", "FACULTY", None),
        ("viewer", settings.seed_viewer_password, "Department Viewer", "VIEWER", None),
        ("student1", settings.seed_student_password, "Student One", "STUDENT", "22BTCS088"),
        ("student2", settings.seed_student_password, "Student Two", "STUDENT", "22BTCS099"),
    ]
    created_or_existing: list[dict[str, str]] = []
    with factory() as db:
        for username, password, display_name, role, roll in demo_specs:
            norm_user = normalize_username(username)
            norm_roll = normalize_roll(roll)
            existing = db.scalar(sa.select(User).where(User.username == norm_user))
            if existing is None:
                user = User(
                    username=norm_user,
                    password_hash=hash_password(password),
                    display_name=display_name,
                    role=role,
                    roll_number=norm_roll,
                    active=True,
                    identity_verified=True,
                )
                db.add(user)
                db.flush()
                record_audit(
                    db,
                    action="USER_CREATED",
                    actor_id=None,
                    actor_label="SYSTEM_SEED",
                    details={"user_id": str(user.id), "username": user.username, "role": user.role},
                )
                created_or_existing.append({"username": user.username, "role": user.role, "status": "created"})
            else:
                created_or_existing.append({"username": existing.username, "role": existing.role, "status": "exists"})
        db.commit()
    return created_or_existing


def _cli() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "init":
        apply_schema()
        print("Schema applied successfully.")
    elif cmd == "seed":
        res = seed_demo_users()
        print(json.dumps(res, indent=2))
    else:
        print("Usage: python -m app.db [init|seed]", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    _cli()
