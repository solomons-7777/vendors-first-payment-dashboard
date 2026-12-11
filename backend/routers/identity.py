"""GET /api/me, POST /api/auth/sign-in, and the /api/admin/users endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from backend import audit, users
from backend.audit import EventType
from backend.auth import AdminUser, CurrentUser, CurrentUserDep, TenantSession
from backend.config import get_settings
from backend.idp import IdentityAdmin, get_identity_admin
from backend.models import MembershipStatus, Role, UserMembership

router = APIRouter(prefix="/api")

IdpDep = Annotated[IdentityAdmin, Depends(get_identity_admin)]


# ---------------------------------------------------------------- schemas

class JurisdictionOut(BaseModel):
    id: uuid.UUID
    name: str


class PermissionsOut(BaseModel):
    upload_data: bool
    view_details: bool
    manage_users: bool


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    role: Role
    jurisdiction: JurisdictionOut
    permissions: PermissionsOut


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    role: Role
    status: MembershipStatus
    invited_at: datetime
    invitation_expires_at: datetime | None
    accepted_at: datetime | None
    last_sign_in_at: datetime | None
    deactivated_at: datetime | None
    is_self: bool


class InviteIn(BaseModel):
    email: EmailStr
    role: Role
    display_name: str | None = Field(default=None, max_length=200)


class InvitationOut(BaseModel):
    user: UserOut
    # Single-use link where the invited person sets a password. Share it with
    # them directly; it expires at user.invitation_expires_at.
    invitation_url: str


class UserPatchIn(BaseModel):
    role: Role | None = None
    status: Literal["active", "deactivated"] | None = None


class UserPatchOut(BaseModel):
    user: UserOut
    warnings: list[str] = []


def _me(user: CurrentUser) -> MeOut:
    return MeOut(
        id=user.membership_id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        jurisdiction=JurisdictionOut(id=user.jurisdiction_id, name=user.jurisdiction_name),
        permissions=PermissionsOut(
            upload_data=user.can_upload,
            view_details=user.can_view_details,
            manage_users=user.can_manage_users,
        ),
    )


def _user_out(member: UserMembership, current: CurrentUser) -> UserOut:
    return UserOut(
        id=member.id,
        email=member.email,
        display_name=member.display_name,
        role=Role(member.role),
        status=MembershipStatus(member.status),
        invited_at=member.invited_at,
        invitation_expires_at=member.invitation_expires_at,
        accepted_at=member.accepted_at,
        last_sign_in_at=member.last_sign_in_at,
        deactivated_at=member.deactivated_at,
        is_self=member.id == current.membership_id,
    )


# ------------------------------------------------------------- endpoints

@router.get("/me", response_model=MeOut)
def get_me(user: CurrentUserDep) -> MeOut:
    return _me(user)


@router.post("/auth/sign-in", response_model=MeOut)
def record_sign_in(request: Request, user: CurrentUserDep, session: TenantSession) -> MeOut:
    """Called by the Next.js server right after the Auth0 callback. Records
    the sign-in; get_current_user has already refused anyone without access
    (and recorded that as auth.sign_in_denied)."""
    member = session.get(UserMembership, user.membership_id)
    member.last_sign_in_at = datetime.now(timezone.utc)
    audit.record(
        session, EventType.SIGN_IN,
        jurisdiction_id=user.jurisdiction_id, actor_membership_id=user.membership_id,
        actor_subject=user.subject, request=request,
    )
    return _me(user)


@router.get("/admin/users", response_model=list[UserOut])
def list_users(admin: AdminUser, session: TenantSession) -> list[UserOut]:
    members = session.scalars(
        select(UserMembership)
        .where(
            UserMembership.jurisdiction_id == admin.jurisdiction_id,
            UserMembership.status != MembershipStatus.REVOKED.value,
        )
        .order_by(UserMembership.email)
    ).all()
    return [_user_out(m, admin) for m in members]


@router.post("/admin/users", response_model=InvitationOut, status_code=status.HTTP_201_CREATED)
def invite(body: InviteIn, request: Request, admin: AdminUser, session: TenantSession, idp: IdpDep) -> InvitationOut:
    member, link = users.invite_user(
        session, idp,
        jurisdiction_id=admin.jurisdiction_id,
        email=body.email,
        role=body.role,
        display_name=body.display_name,
        ttl_seconds=get_settings().invitation_ttl_seconds,
        invited_by=admin.membership_id,
        actor_subject=admin.subject,
        request=request,
    )
    session.flush()
    session.refresh(member)
    return InvitationOut(user=_user_out(member, admin), invitation_url=link)


@router.patch("/admin/users/{user_id}", response_model=UserPatchOut)
def update_user(
    user_id: uuid.UUID, body: UserPatchIn, request: Request,
    admin: AdminUser, session: TenantSession, idp: IdpDep,
) -> UserPatchOut:
    member = users.get_member(session, admin.jurisdiction_id, user_id)
    actor = {"actor_membership_id": admin.membership_id, "actor_subject": admin.subject, "request": request}
    warnings: list[str] = []
    if body.role is not None:
        users.change_role(session, member, body.role, **actor)
    if body.status == "deactivated":
        warnings = users.deactivate(session, idp, member, **actor)
    elif body.status == "active":
        users.reactivate(session, idp, member, **actor)
    session.flush()
    session.refresh(member)
    return UserPatchOut(user=_user_out(member, admin), warnings=warnings)


@router.post("/admin/users/{user_id}/resend-invitation", response_model=InvitationOut)
def resend_invitation(
    user_id: uuid.UUID, request: Request, admin: AdminUser, session: TenantSession, idp: IdpDep,
) -> InvitationOut:
    member = users.get_member(session, admin.jurisdiction_id, user_id)
    link = users.resend_invitation(
        session, idp, member, ttl_seconds=get_settings().invitation_ttl_seconds,
        actor_membership_id=admin.membership_id, actor_subject=admin.subject, request=request,
    )
    session.flush()
    session.refresh(member)
    return InvitationOut(user=_user_out(member, admin), invitation_url=link)


@router.post("/admin/users/{user_id}/revoke-invitation", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(
    user_id: uuid.UUID, request: Request, admin: AdminUser, session: TenantSession, idp: IdpDep,
) -> None:
    member = users.get_member(session, admin.jurisdiction_id, user_id)
    users.revoke_invitation(
        session, idp, member,
        actor_membership_id=admin.membership_id, actor_subject=admin.subject, request=request,
    )
