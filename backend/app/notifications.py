from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import AppError, Notification, User, get_db, parse_uuid

notifications_router = APIRouter(tags=["notifications"])


class NotificationOut(BaseModel):
    id: str
    user_id: str
    document_id: str | None
    type: str
    title: str
    message: str
    is_read: bool
    created_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationOut]
    unread_count: int
    total: int


def serialize_notification(n: Notification) -> NotificationOut:
    return NotificationOut(
        id=str(n.id),
        user_id=str(n.user_id),
        document_id=str(n.document_id) if n.document_id else None,
        type=n.type,
        title=n.title,
        message=n.message,
        is_read=bool(n.is_read),
        created_at=n.created_at,
    )


def create_notification(
    db: Session,
    *,
    user_id: uuid.UUID,
    document_id: uuid.UUID | None,
    type: str,
    title: str,
    message: str,
) -> Notification:
    """Create an in-app notification for a specific user."""
    notif = Notification(
        user_id=user_id,
        document_id=document_id,
        type=type,
        title=title[:200],
        message=message[:1000],
        is_read=False,
    )
    db.add(notif)
    return notif


def notify_department_staff(
    db: Session,
    *,
    document_id: uuid.UUID | None,
    type: str,
    title: str,
    message: str,
    roles: tuple[str, ...] = ("ADMIN", "STAFF"),
) -> list[Notification]:
    """Send an in-app notification to all active authorized department staff."""
    staff_ids = db.scalars(
        sa.select(User.id).where(User.active.is_(True), User.role.in_(roles))
    ).all()
    created: list[Notification] = []
    for uid in staff_ids:
        created.append(
            create_notification(
                db,
                user_id=uid,
                document_id=document_id,
                type=type,
                title=title,
                message=message,
            )
        )
    return created


@notifications_router.get("/notifications", response_model=NotificationListResponse)
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationListResponse:
    base_where = [Notification.user_id == current_user.id]
    if unread_only:
        base_where.append(Notification.is_read.is_(False))

    items = db.scalars(
        sa.select(Notification)
        .where(*base_where)
        .order_by(Notification.created_at.desc())
        .limit(limit)
    ).all()
    total = int(
        db.scalar(sa.select(sa.func.count(Notification.id)).where(*base_where)) or 0
    )
    unread_count = int(
        db.scalar(
            sa.select(sa.func.count(Notification.id)).where(
                Notification.user_id == current_user.id,
                Notification.is_read.is_(False),
            )
        )
        or 0
    )
    return NotificationListResponse(
        items=[serialize_notification(n) for n in items],
        unread_count=unread_count,
        total=total,
    )


@notifications_router.post("/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(
    notification_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationOut:
    nid = parse_uuid(notification_id, "notification_id")
    notif = db.scalar(
        sa.select(Notification).where(
            Notification.id == nid,
            Notification.user_id == current_user.id,
        )
    )
    if notif is None:
        raise AppError(404, "NOTIFICATION_NOT_FOUND", "Notification not found")
    notif.is_read = True
    db.commit()
    db.refresh(notif)
    return serialize_notification(notif)


@notifications_router.post("/notifications/read-all")
def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    res = db.execute(
        sa.update(Notification)
        .where(
            Notification.user_id == current_user.id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True)
    )
    db.commit()
    return {"updated": int(res.rowcount or 0)}
