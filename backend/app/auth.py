from __future__ import annotations

import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
import sqlalchemy as sa
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import (
    ROLES,
    STUDENT_ALLOWED_CATEGORIES,
    AppError,
    AuditLog,
    Document,
    DocumentVersion,
    User,
    get_db,
    get_settings,
    normalize_roll,
    normalize_username,
    parse_uuid,
    record_audit,
    utcnow,
)

_password_hasher = PasswordHasher()
_bearer_scheme = HTTPBearer(auto_error=False)

auth_router = APIRouter(tags=["auth"])
users_router = APIRouter(tags=["users"])


class _InMemoryLoginLimiter:
    """Thread-safe per-process sliding-window rate limiter for login attempts.

    Limitation: counts are maintained in memory per API worker process and are
    not shared across multiple horizontally scaled API processes.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def check_and_record(self, key: str, max_attempts: int, window_seconds: int) -> bool:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._attempts[key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= max_attempts:
                return False
            dq.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()


login_limiter = _InMemoryLoginLimiter()
signup_limiter = _InMemoryLoginLimiter()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user_id: uuid.UUID) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_ttl_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> uuid.UUID:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp", "iat"]},
        )
        return uuid.UUID(str(payload["sub"]))
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise AppError(401, "INVALID_TOKEN", "Invalid or expired authentication token") from exc


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError(401, "AUTHENTICATION_REQUIRED", "Authentication required")

    user_id = decode_access_token(credentials.credentials)
    user = db.get(User, user_id)
    if user is None:
        raise AppError(401, "INVALID_TOKEN", "Invalid or expired authentication token")
    if not user.active:
        raise AppError(401, "ACCOUNT_DISABLED", "User account is disabled")
    if user.role not in ROLES:
        raise AppError(403, "INVALID_ROLE", "Account role is not permitted")
    return user


# --- Centralized RBAC visibility & action policies ---


def visible_documents(user: User, include_archived: bool = False) -> sa.ColumnElement[bool]:
    """Return a SQLAlchemy predicate restricting documents visible to `user`."""
    if not user.active:
        return sa.false()

    if user.role == "ADMIN":
        if include_archived:
            return sa.true()
        return Document.archived_at.is_(None)

    if user.role == "STAFF":
        clauses: list[sa.ColumnElement[bool]] = [
            Document.category != "UFM",
            sa.or_(
                Document.sensitivity.in_(("PUBLIC", "INTERNAL", "RESTRICTED")),
                sa.and_(
                    Document.sensitivity == "UNKNOWN",
                    Document.owner_id == user.id,
                ),
            ),
        ]
        if not include_archived:
            clauses.append(Document.archived_at.is_(None))
        return sa.and_(*clauses)

    if user.role == "FACULTY":
        clauses = [
            Document.category != "UFM",
            sa.or_(
                sa.and_(
                    Document.group_name.in_(("FACULTY", "DEPARTMENT")),
                    Document.sensitivity.in_(("PUBLIC", "INTERNAL")),
                    Document.status == "READY",
                ),
                sa.and_(
                    Document.owner_id == user.id,
                    Document.sensitivity != "CONFIDENTIAL",
                ),
            ),
        ]
        if not include_archived:
            clauses.append(Document.archived_at.is_(None))
        return sa.and_(*clauses)

    if user.role == "VIEWER":
        return sa.and_(
            Document.archived_at.is_(None),
            Document.category != "UFM",
            Document.group_name.in_(("FACULTY", "DEPARTMENT")),
            Document.sensitivity.in_(("PUBLIC", "INTERNAL")),
            Document.status == "READY",
            Document.active_version_id.is_not(None),
        )

    if user.role == "STUDENT":
        if not user.identity_verified:
            return sa.false()
        norm_roll = normalize_roll(user.roll_number)
        if not norm_roll:
            return sa.false()
        return sa.and_(
            Document.archived_at.is_(None),
            Document.group_name.in_(("STUDENT", "DEPARTMENT")),
            Document.category.in_(STUDENT_ALLOWED_CATEGORIES),
            Document.category != "UFM",
            Document.student_roll == norm_roll,
            Document.status == "READY",
            Document.active_version_id.is_not(None),
            Document.student_visible.is_(True),
            Document.sensitivity.in_(("PUBLIC", "INTERNAL", "RESTRICTED")),
            sa.func.jsonb_array_length(Document.sensitivity_flags) == 0,
        )

    return sa.false()


def get_visible_document_or_404(
    db: Session,
    user: User,
    doc_id: uuid.UUID,
    include_archived: bool = False,
) -> Document:
    doc = db.scalar(
        sa.select(Document).where(Document.id == doc_id, visible_documents(user, include_archived=include_archived))
    )
    if doc is None:
        raise AppError(404, "DOCUMENT_NOT_FOUND", "Document not found")
    return doc


def can_upload(user: User) -> bool:
    return user.active and user.role in ("ADMIN", "STAFF", "FACULTY")


def can_edit_or_review(user: User, doc: Document) -> bool:
    if not user.active:
        return False
    if user.role == "ADMIN":
        return True
    if user.role == "STAFF":
        return doc.category != "UFM" and doc.sensitivity in ("PUBLIC", "INTERNAL", "RESTRICTED")
    if user.role == "FACULTY":
        return (
            doc.owner_id == user.id
            and doc.group_name == "FACULTY"
            and doc.category != "UFM"
            and doc.sensitivity in ("PUBLIC", "INTERNAL")
        )
    return False


def can_archive_or_restore(user: User, doc: Document) -> bool:
    return can_edit_or_review(user, doc)


def can_manage_versions(user: User, doc: Document) -> bool:
    return can_edit_or_review(user, doc)


def can_view_job(db: Session, user: User, doc: Document, version: DocumentVersion) -> bool:
    if not user.active:
        return False
    if user.role == "ADMIN":
        return True
    if user.role in ("STUDENT", "VIEWER"):
        return False
    if version.uploaded_by == user.id or doc.owner_id == user.id:
        if doc.category == "UFM" or doc.sensitivity == "CONFIDENTIAL":
            return False
        return True
    visible = db.scalar(sa.select(Document.id).where(Document.id == doc.id, visible_documents(user, include_archived=True)))
    return visible is not None


def require_admin(user: User) -> None:
    if not user.active or user.role != "ADMIN":
        raise AppError(403, "FORBIDDEN", "Administrator privileges required")


def visible_audit_logs_filter(user: User) -> sa.ColumnElement[bool]:
    if not user.active:
        return sa.false()
    if user.role == "ADMIN":
        return sa.true()
    if user.role == "STAFF":
        hidden_existing_doc = sa.exists(
            sa.select(Document.id).where(
                Document.id == AuditLog.document_id,
                sa.or_(
                    Document.category == "UFM",
                    Document.sensitivity.in_(("CONFIDENTIAL", "UNKNOWN")),
                ),
            )
        )
        return sa.and_(
            AuditLog.document_id.is_not(None),
            AuditLog.action.notin_(("USER_CREATED", "ROLE_CHANGED")),
            AuditLog.sensitivity_snapshot.in_(("PUBLIC", "INTERNAL", "RESTRICTED")),
            sa.func.coalesce(AuditLog.details["category"].astext, "") != "UFM",
            sa.not_(hidden_existing_doc),
        )
    return sa.false()


# --- Schemas & Auth / User Admin Endpoints ---


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class SignupRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(min_length=1, max_length=128)
    portal: str = Field(default="STUDENT", max_length=32)
    roll_number: str | None = Field(default=None, max_length=64)


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    roll_number: str | None
    active: bool
    identity_verified: bool
    created_at: datetime


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(min_length=1, max_length=128)
    role: str
    roll_number: str | None = Field(default=None, max_length=64)
    active: bool = True
    identity_verified: bool = True


class UserUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: str | None = None
    roll_number: str | None = Field(default=None, max_length=64)
    active: bool | None = None
    identity_verified: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=256)


def serialize_user(user: User) -> UserOut:
    return UserOut(
        id=str(user.id),
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        roll_number=user.roll_number,
        active=user.active,
        identity_verified=bool(user.identity_verified),
        created_at=user.created_at,
    )


@auth_router.post("/auth/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> LoginResponse:
    settings = get_settings()
    client_host = request.client.host if request.client else "unknown"
    norm_user = normalize_username(payload.username)
    limiter_key = f"{client_host}:{norm_user}"

    if not login_limiter.check_and_record(
        limiter_key,
        max_attempts=settings.login_rate_limit_max,
        window_seconds=settings.login_rate_limit_window_seconds,
    ):
        raise AppError(429, "RATE_LIMITED", "Too many login attempts. Please try again later.")

    user = db.scalar(sa.select(User).where(User.username == norm_user))
    if user is None or not verify_password(user.password_hash, payload.password):
        raise AppError(401, "INVALID_CREDENTIALS", "Invalid username or password")
    if not user.active:
        raise AppError(401, "INVALID_CREDENTIALS", "Invalid username or password")

    token = create_access_token(user.id)
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.jwt_ttl_minutes * 60,
        user=serialize_user(user),
    )


@auth_router.post("/auth/signup", response_model=LoginResponse, status_code=201)
def signup(
    payload: SignupRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> LoginResponse:
    settings = get_settings()
    client_host = request.client.host if request.client else "unknown"
    norm_user = normalize_username(payload.username)
    if len(norm_user) < 2:
        raise AppError(400, "INVALID_USERNAME", "Username must be at least 2 characters")

    display_name = payload.display_name.strip()
    if not display_name:
        raise AppError(400, "INVALID_DISPLAY_NAME", "Display name is required")

    if not signup_limiter.check_and_record(
        client_host,
        max_attempts=settings.login_rate_limit_max,
        window_seconds=settings.login_rate_limit_window_seconds,
    ):
        raise AppError(429, "RATE_LIMITED", "Too many signup attempts. Please try again later.")

    if payload.portal.strip().upper() != "STUDENT":
        raise AppError(
            403,
            "SIGNUP_STUDENT_ONLY",
            "Public signup is only available for student accounts. Department and admin accounts are provisioned by an administrator.",
        )

    role = "STUDENT"
    norm_roll = normalize_roll(payload.roll_number)
    if not norm_roll:
        raise AppError(400, "ROLL_NUMBER_REQUIRED", "Student accounts require a valid roll number")

    if db.scalar(sa.select(User.id).where(User.username == norm_user)) is not None:
        raise AppError(409, "USERNAME_EXISTS", "Username already exists")
    if norm_roll and db.scalar(sa.select(User.id).where(User.roll_number == norm_roll)) is not None:
        raise AppError(409, "ROLL_NUMBER_EXISTS", "Roll number already assigned to another account")

    user = User(
        username=norm_user,
        password_hash=hash_password(payload.password),
        display_name=display_name,
        role=role,
        roll_number=norm_roll,
        active=True,
        identity_verified=False,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        action="USER_CREATED",
        actor_id=user.id,
        actor_label="SELF_SIGNUP",
        details={
            "target_user_id": str(user.id),
            "username": user.username,
            "role": user.role,
            "portal": payload.portal,
            "active": user.active,
            "identity_verified": False,
        },
    )
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id)
    return LoginResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.jwt_ttl_minutes * 60,
        user=serialize_user(user),
    )


@auth_router.get("/auth/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    return serialize_user(current_user)


@users_router.get("/users", response_model=list[UserOut])
def list_users(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[UserOut]:
    require_admin(current_user)
    users = db.scalars(sa.select(User).order_by(User.created_at.asc())).all()
    return [serialize_user(u) for u in users]


@users_router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserOut:
    require_admin(current_user)
    role = payload.role.strip().upper()
    if role not in ROLES:
        raise AppError(400, "INVALID_ROLE", f"Role must be one of {', '.join(ROLES)}")

    norm_username = normalize_username(payload.username)
    norm_roll = normalize_roll(payload.roll_number)
    if role == "STUDENT" and not norm_roll:
        raise AppError(400, "ROLL_NUMBER_REQUIRED", "Student accounts require a verified roll_number")

    if db.scalar(sa.select(User.id).where(User.username == norm_username)) is not None:
        raise AppError(409, "USERNAME_EXISTS", "Username already exists")
    if norm_roll and db.scalar(sa.select(User.id).where(User.roll_number == norm_roll)) is not None:
        raise AppError(409, "ROLL_NUMBER_EXISTS", "Roll number already assigned to another account")

    user = User(
        username=norm_username,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        role=role,
        roll_number=norm_roll,
        active=payload.active,
        identity_verified=payload.identity_verified,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        action="USER_CREATED",
        actor_id=current_user.id,
        actor_label=current_user.username,
        details={
            "target_user_id": str(user.id),
            "username": user.username,
            "role": user.role,
            "active": user.active,
            "identity_verified": user.identity_verified,
        },
    )
    db.commit()
    db.refresh(user)
    return serialize_user(user)


@users_router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    payload: UserUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserOut:
    require_admin(current_user)
    target_id = parse_uuid(user_id, "user_id")
    user = db.get(User, target_id)
    if user is None:
        raise AppError(404, "USER_NOT_FOUND", "User not found")

    old_role = user.role
    old_active = user.active
    old_roll = user.roll_number
    old_verified = bool(user.identity_verified)

    new_role = payload.role.strip().upper() if payload.role is not None else user.role
    if new_role not in ROLES:
        raise AppError(400, "INVALID_ROLE", f"Role must be one of {', '.join(ROLES)}")

    new_roll = normalize_roll(payload.roll_number) if "roll_number" in payload.model_fields_set else user.roll_number
    if new_role == "STUDENT" and not new_roll:
        raise AppError(400, "ROLL_NUMBER_REQUIRED", "Student accounts require a verified roll_number")

    if new_roll and new_roll != user.roll_number:
        conflict = db.scalar(sa.select(User.id).where(User.roll_number == new_roll, User.id != user.id))
        if conflict is not None:
            raise AppError(409, "ROLL_NUMBER_EXISTS", "Roll number already assigned to another account")

    if user.id == current_user.id and payload.active is False:
        raise AppError(400, "SELF_DISABLE_DENIED", "Administrators cannot disable their own account")

    if payload.display_name is not None:
        user.display_name = payload.display_name.strip()
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    if payload.active is not None:
        user.active = payload.active
    if payload.identity_verified is not None:
        user.identity_verified = payload.identity_verified
    user.role = new_role
    user.roll_number = new_roll

    if old_role != user.role or old_active != user.active or old_roll != user.roll_number or old_verified != user.identity_verified:
        record_audit(
            db,
            action="ROLE_CHANGED",
            actor_id=current_user.id,
            actor_label=current_user.username,
            details={
                "target_user_id": str(user.id),
                "username": user.username,
                "old_role": old_role,
                "new_role": user.role,
                "old_active": old_active,
                "new_active": user.active,
                "old_roll_number": old_roll,
                "new_roll_number": user.roll_number,
                "old_identity_verified": old_verified,
                "new_identity_verified": bool(user.identity_verified),
            },
        )

    db.commit()
    db.refresh(user)
    return serialize_user(user)
