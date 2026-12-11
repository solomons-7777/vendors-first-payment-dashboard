"""
User-membership operations shared by the admin API and the platform CLI.

Each function runs inside the caller's transaction, with the tenant context
already set for `jurisdiction_id`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend import audit
from backend.audit import EventType
from backend.auth import api_error
from backend.idp import IdentityAdmin, IdentityProviderError
from backend.models import MembershipStatus, Role, UserMembership


def _idp_failed(exc: IdentityProviderError):
    return api_error(
        status.HTTP_502_BAD_GATEWAY, "identity_provider_error",
        "The sign-in service did not respond as expected. No changes were saved; try again.",
    )


def invite_user(
    session: Session,
    idp: IdentityAdmin,
    *,
    jurisdiction_id: uuid.UUID,
    email: str,
    role: Role,
    display_name: str | None,
    ttl_seconds: int,
    invited_by: uuid.UUID | None,
    actor_subject: str | None,
    request: Request | None = None,
) -> tuple[UserMembership, str]:
    email = email.strip().lower()
    now = datetime.now(timezone.utc)
    membership = UserMembership(
        jurisdiction_id=jurisdiction_id,
        email=email,
        display_name=(display_name or "").strip() or None,
        role=role.value,
        status=MembershipStatus.INVITED.value,
        invited_by=invited_by,
        invited_at=now,
        invitation_expires_at=now + timedelta(seconds=ttl_seconds),
    )
    try:
        with session.begin_nested():
            session.add(membership)
            session.flush()
    except IntegrityError:
        # Same message whether the email is in this jurisdiction or another,
        # so the response does not reveal other jurisdictions' users.
        raise api_error(
            status.HTTP_409_CONFLICT, "email_in_use",
            "This email already has an account or a pending invitation.",
        )

    try:
        user_id = idp.create_user(email, membership.display_name)
        link = idp.create_invitation_link(user_id, ttl_seconds)
    except IdentityProviderError as exc:
        raise _idp_failed(exc) from exc

    membership.auth0_user_id = user_id
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError:
        raise api_error(
            status.HTTP_409_CONFLICT, "email_in_use",
            "This email already has an account or a pending invitation.",
        )

    audit.record(
        session, EventType.INVITATION_SENT,
        jurisdiction_id=jurisdiction_id, actor_membership_id=invited_by,
        actor_subject=actor_subject, target_membership_id=membership.id,
        request=request, details={"role": role.value},
    )
    return membership, link


def get_member(session: Session, jurisdiction_id: uuid.UUID, member_id: uuid.UUID) -> UserMembership:
    # Explicit tenant filter; row-level security is the second layer.
    member = session.scalar(
        select(UserMembership).where(
            UserMembership.id == member_id,
            UserMembership.jurisdiction_id == jurisdiction_id,
            UserMembership.status != MembershipStatus.REVOKED.value,
        )
    )
    if member is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "user_not_found", "User not found.")
    return member


def ensure_another_active_admin(session: Session, jurisdiction_id: uuid.UUID, target_id: uuid.UUID) -> None:
    """Refuse to remove the last active Administrator.

    FOR UPDATE locks every active admin row, so two concurrent requests that
    each remove a different admin are serialized and cannot both succeed.
    """
    admin_ids = session.scalars(
        select(UserMembership.id)
        .where(
            UserMembership.jurisdiction_id == jurisdiction_id,
            UserMembership.role == Role.ADMIN.value,
            UserMembership.status == MembershipStatus.ACTIVE.value,
        )
        .with_for_update()
    ).all()
    if not any(admin_id != target_id for admin_id in admin_ids):
        raise api_error(
            status.HTTP_409_CONFLICT, "last_admin",
            "A jurisdiction must keep at least one active Administrator. "
            "Assign another Administrator first.",
        )


def resend_invitation(
    session: Session, idp: IdentityAdmin, member: UserMembership, *, ttl_seconds: int,
    actor_membership_id: uuid.UUID, actor_subject: str, request: Request,
) -> str:
    if member.status != MembershipStatus.INVITED.value or not member.auth0_user_id:
        raise api_error(status.HTTP_409_CONFLICT, "not_invited", "This user has already accepted the invitation.")
    try:
        link = idp.create_invitation_link(member.auth0_user_id, ttl_seconds)
    except IdentityProviderError as exc:
        raise _idp_failed(exc) from exc
    member.invitation_expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    audit.record(
        session, EventType.INVITATION_RESENT,
        jurisdiction_id=member.jurisdiction_id, actor_membership_id=actor_membership_id,
        actor_subject=actor_subject, target_membership_id=member.id, request=request,
    )
    return link


def revoke_invitation(
    session: Session, idp: IdentityAdmin, member: UserMembership, *,
    actor_membership_id: uuid.UUID, actor_subject: str, request: Request,
) -> None:
    if member.status != MembershipStatus.INVITED.value:
        raise api_error(
            status.HTTP_409_CONFLICT, "not_invited",
            "Only pending invitations can be revoked. Deactivate the account instead.",
        )
    if member.auth0_user_id:
        try:
            idp.delete_user(member.auth0_user_id)
        except IdentityProviderError as exc:
            raise _idp_failed(exc) from exc
    member.status = MembershipStatus.REVOKED.value
    member.auth0_user_id = None
    audit.record(
        session, EventType.INVITATION_REVOKED,
        jurisdiction_id=member.jurisdiction_id, actor_membership_id=actor_membership_id,
        actor_subject=actor_subject, target_membership_id=member.id, request=request,
    )


def change_role(
    session: Session, member: UserMembership, new_role: Role, *,
    actor_membership_id: uuid.UUID, actor_subject: str, request: Request,
) -> None:
    old_role = member.role
    if old_role == new_role.value:
        return
    if old_role == Role.ADMIN.value and member.status == MembershipStatus.ACTIVE.value:
        ensure_another_active_admin(session, member.jurisdiction_id, member.id)
    member.role = new_role.value
    audit.record(
        session, EventType.ROLE_CHANGED,
        jurisdiction_id=member.jurisdiction_id, actor_membership_id=actor_membership_id,
        actor_subject=actor_subject, target_membership_id=member.id, request=request,
        details={"from": old_role, "to": new_role.value},
    )


def deactivate(
    session: Session, idp: IdentityAdmin, member: UserMembership, *,
    actor_membership_id: uuid.UUID, actor_subject: str, request: Request,
) -> list[str]:
    """Returns warnings. The database change is what blocks API access, so it
    is saved even when the identity provider cannot be reached."""
    if member.status == MembershipStatus.DEACTIVATED.value:
        return []
    if member.status != MembershipStatus.ACTIVE.value:
        raise api_error(
            status.HTTP_409_CONFLICT, "not_active",
            "This invitation has not been accepted. Revoke the invitation instead.",
        )
    if member.role == Role.ADMIN.value:
        ensure_another_active_admin(session, member.jurisdiction_id, member.id)

    member.status = MembershipStatus.DEACTIVATED.value
    member.deactivated_at = datetime.now(timezone.utc)
    warnings: list[str] = []
    blocked_at_idp = True
    if member.auth0_user_id:
        try:
            idp.set_blocked(member.auth0_user_id, True)
        except IdentityProviderError:
            blocked_at_idp = False
            warnings.append(
                "The account is deactivated here and can no longer use the portal, "
                "but the sign-in service could not be updated. Try deactivating again later."
            )
    audit.record(
        session, EventType.DEACTIVATED,
        jurisdiction_id=member.jurisdiction_id, actor_membership_id=actor_membership_id,
        actor_subject=actor_subject, target_membership_id=member.id, request=request,
        details={"blocked_at_identity_provider": blocked_at_idp},
    )
    return warnings


def reactivate(
    session: Session, idp: IdentityAdmin, member: UserMembership, *,
    actor_membership_id: uuid.UUID, actor_subject: str, request: Request,
) -> None:
    if member.status != MembershipStatus.DEACTIVATED.value:
        return
    if member.auth0_user_id:
        try:
            idp.set_blocked(member.auth0_user_id, False)
        except IdentityProviderError as exc:
            raise _idp_failed(exc) from exc
    member.status = MembershipStatus.ACTIVE.value
    member.deactivated_at = None
    audit.record(
        session, EventType.REACTIVATED,
        jurisdiction_id=member.jurisdiction_id, actor_membership_id=actor_membership_id,
        actor_subject=actor_subject, target_membership_id=member.id, request=request,
    )
