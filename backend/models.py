"""
Tenant foundation tables: jurisdictions, user_memberships, audit_events.

The jurisdiction is the tenant boundary. Every business table carries
jurisdiction_id, and row-level security (see the migration) restricts the
API's database role to the jurisdiction set for the current transaction.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Role(str, enum.Enum):
    ADMIN = "admin"
    FINANCE = "finance"  # Finance or AP Staff
    EXECUTIVE = "executive"


class MembershipStatus(str, enum.Enum):
    INVITED = "invited"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"
    REVOKED = "revoked"  # invitation withdrawn before it was accepted


class JurisdictionStatus(str, enum.Enum):
    PENDING = "pending"  # awaiting platform-operator confirmation
    ACTIVE = "active"
    SUSPENDED = "suspended"


def _check_in(column: str, enum_cls: type[enum.Enum]) -> str:
    values = ", ".join(f"'{m.value}'" for m in enum_cls)
    return f"{column} IN ({values})"


class Jurisdiction(Base):
    __tablename__ = "jurisdictions"
    __table_args__ = (
        CheckConstraint(_check_in("status", JurisdictionStatus), name="ck_jurisdictions_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=JurisdictionStatus.PENDING.value
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserMembership(Base):
    __tablename__ = "user_memberships"
    __table_args__ = (
        CheckConstraint(_check_in("role", Role), name="ck_user_memberships_role"),
        CheckConstraint(_check_in("status", MembershipStatus), name="ck_user_memberships_status"),
        # One user belongs to one jurisdiction: an email can hold only one
        # live membership across the whole platform.
        Index(
            "uq_user_memberships_live_email",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("status <> 'revoked'"),
        ),
        Index("ix_user_memberships_jurisdiction_id", "jurisdiction_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    jurisdiction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jurisdictions.id"), nullable=False
    )
    # Identity-provider subject ("auth0|..."). Unique, so one identity maps to
    # exactly one membership.
    auth0_user_id: Mapped[str | None] = mapped_column(Text, unique=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=MembershipStatus.INVITED.value
    )
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_memberships.id")
    )
    invited_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    invitation_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_jurisdiction_occurred", "jurisdiction_id", "occurred_at"),
        Index("ix_audit_events_actor_membership_id", "actor_membership_id"),
        # No INSERT ... RETURNING: under row-level security RETURNING also
        # requires the new row to pass the SELECT policy, which an event with
        # no jurisdiction (an unknown identity) never does.
        {"implicit_returning": False},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Null only for events that cannot be tied to a jurisdiction, such as a
    # sign-in by an identity with no membership.
    jurisdiction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jurisdictions.id")
    )
    actor_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_memberships.id")
    )
    actor_subject: Mapped[str | None] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_membership_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_memberships.id")
    )
    ip_address: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class UploadStatus(str, enum.Enum):
    VALIDATING = "validating"
    REJECTED = "rejected"  # validation found a blocking problem; nothing imported
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"  # unexpected technical error; see failure_reference


class Upload(Base):
    """One uploaded workbook and what became of it. The files themselves
    live in private storage (backend/storage.py) under the keys below."""

    __tablename__ = "uploads"
    __table_args__ = (
        CheckConstraint(_check_in("status", UploadStatus), name="ck_uploads_status"),
        Index("ix_uploads_jurisdiction_created", "jurisdiction_id", "created_at"),
        Index("ix_uploads_jurisdiction_hash", "jurisdiction_id", "file_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    jurisdiction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jurisdictions.id"), nullable=False
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_memberships.id"), nullable=False
    )
    file_name: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256, hex
    template_version: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    error_report_key: Mapped[str | None] = mapped_column(Text)
    result_key: Mapped[str | None] = mapped_column(Text)
    total_rows: Mapped[int | None] = mapped_column()
    successful_rows: Mapped[int | None] = mapped_column()
    failed_rows: Mapped[int | None] = mapped_column()
    error_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    warning_count: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    # The first few problems, shown on the page without downloading the report.
    issue_preview: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    failure_reference: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # When processing ended, whatever the outcome.
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user_memberships.id")
    )
