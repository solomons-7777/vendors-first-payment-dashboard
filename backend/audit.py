"""
Security audit events.

record() writes inside the caller's transaction, so the event commits or
rolls back together with the change it describes (an invitation, a role
change). record_now() writes in its own short transaction; use it for
denials, which happen on requests whose main transaction is rolled back.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import insert
from sqlalchemy.orm import Session

from backend import db
from backend.models import AuditEvent

log = logging.getLogger("backend.audit")


class EventType:
    SIGN_IN = "auth.sign_in"
    SIGN_IN_DENIED = "auth.sign_in_denied"
    ACCESS_DENIED = "auth.access_denied"
    INVITATION_SENT = "user.invited"
    INVITATION_RESENT = "user.invitation_resent"
    INVITATION_REVOKED = "user.invitation_revoked"
    INVITATION_ACCEPTED = "user.invitation_accepted"
    ROLE_CHANGED = "user.role_changed"
    DEACTIVATED = "user.deactivated"
    REACTIVATED = "user.reactivated"
    DATA_UPLOADED = "data.uploaded"
    DATA_SOURCE_DOWNLOADED = "data.source_downloaded"
    DATA_ERROR_REPORT_DOWNLOADED = "data.error_report_downloaded"
    DATA_UPLOAD_ARCHIVED = "data.upload_archived"
    JURISDICTION_CREATED = "platform.jurisdiction_created"
    JURISDICTION_ACTIVATED = "platform.jurisdiction_activated"
    JURISDICTION_SUSPENDED = "platform.jurisdiction_suspended"


def _request_fields(request: Request | None) -> dict[str, Any]:
    if request is None:
        return {"ip_address": None, "user_agent": None}
    # The Next.js proxy forwards the browser's address. It is recorded for
    # investigation only and never used for an access decision.
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    ip = forwarded or (request.client.host if request.client else None)
    if ip == "testclient":
        ip = None
    return {"ip_address": ip or None, "user_agent": request.headers.get("user-agent")}


def record(
    session: Session,
    event_type: str,
    *,
    jurisdiction_id: uuid.UUID | None,
    actor_membership_id: uuid.UUID | None = None,
    actor_subject: str | None = None,
    target_membership_id: uuid.UUID | None = None,
    request: Request | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    # Core INSERT (the table disables RETURNING; see AuditEvent). Flush the
    # ORM first so rows the event references, like a new invitation, exist.
    session.flush()
    session.execute(
        insert(AuditEvent.__table__).values(
            event_type=event_type,
            jurisdiction_id=jurisdiction_id,
            actor_membership_id=actor_membership_id,
            actor_subject=actor_subject,
            target_membership_id=target_membership_id,
            details=details or {},
            **_request_fields(request),
        )
    )


def record_now(
    event_type: str,
    *,
    jurisdiction_id: uuid.UUID | None,
    **kwargs: Any,
) -> None:
    """Write an event in its own transaction. Never raises: a failed audit
    write is logged, and the denial it describes still happens."""
    try:
        session = db.new_session()
        with session.begin():
            if jurisdiction_id is not None:
                db.set_jurisdiction(session, jurisdiction_id)
            record(session, event_type, jurisdiction_id=jurisdiction_id, **kwargs)
        session.close()
    except Exception:  # pragma: no cover - logged for operators
        log.exception("Failed to write audit event %s", event_type)
