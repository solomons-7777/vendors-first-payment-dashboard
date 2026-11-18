"""
Authentication and authorization for every protected endpoint.

Flow for each request:

1. Read the bearer access token (the Next.js server attaches it; the browser
   never sees it).
2. Verify signature, issuer, audience, and expiry against Auth0's JWKS.
3. Load the caller's membership from the database by token subject, then set
   the jurisdiction for row-level security.
4. Refuse deactivated or revoked memberships, expired invitations, and
   jurisdictions that are not active. This runs on every request, so
   deactivation takes effect on the very next API call.

The frontend never sends a jurisdiction identifier; it is derived here.
Status codes: 401 = no valid identity, 403 = identity without permission.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated, Any, Protocol

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import audit, db
from backend.audit import EventType
from backend.config import get_settings
from backend.models import (
    Jurisdiction,
    JurisdictionStatus,
    MembershipStatus,
    Role,
    UserMembership,
)


# ---------------------------------------------------------------- errors

def api_error(status_code: int, code: str, message: str, **headers: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
        headers=headers or None,
    )


def unauthorized(message: str = "Sign in to continue.") -> HTTPException:
    return api_error(
        status.HTTP_401_UNAUTHORIZED, "unauthenticated", message,
        **{"WWW-Authenticate": "Bearer"},
    )


def forbidden(code: str, message: str) -> HTTPException:
    return api_error(status.HTTP_403_FORBIDDEN, code, message)


# ---------------------------------------------------------- token checks

class TokenVerifier(Protocol):
    def verify(self, token: str) -> dict[str, Any]: ...


class InvalidToken(Exception):
    pass


class Auth0TokenVerifier:
    """Validates Auth0 RS256 access tokens against the tenant's JWKS."""

    def __init__(self, jwks_url: str, issuer: str, audience: str) -> None:
        self._jwks = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600)
        self._issuer = issuer
        self._audience = audience

    def verify(self, token: str) -> dict[str, Any]:
        try:
            signing_key = self._jwks.get_signing_key_from_jwt(token)
            return jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self._audience,
                issuer=self._issuer,
                leeway=30,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise InvalidToken(str(exc)) from exc


@lru_cache
def _default_verifier() -> Auth0TokenVerifier:
    s = get_settings()
    return Auth0TokenVerifier(s.auth0_jwks_url, s.auth0_issuer, s.auth0_audience)


def get_token_verifier() -> TokenVerifier:
    """Dependency; tests override it with a verifier for locally signed tokens."""
    return _default_verifier()


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise unauthorized()
    return token.strip()


# ----------------------------------------------------------- current user

@dataclass(frozen=True)
class CurrentUser:
    membership_id: uuid.UUID
    subject: str
    email: str
    display_name: str | None
    role: Role
    jurisdiction_id: uuid.UUID
    jurisdiction_name: str

    @property
    def can_upload(self) -> bool:
        return self.role in (Role.ADMIN, Role.FINANCE)

    @property
    def can_manage_users(self) -> bool:
        return self.role is Role.ADMIN

    @property
    def can_view_details(self) -> bool:
        return self.role in (Role.ADMIN, Role.FINANCE)


def _deny(
    request: Request,
    event_type: str,
    reason: str,
    exc: HTTPException,
    *,
    subject: str | None,
    membership: UserMembership | None = None,
) -> HTTPException:
    audit.record_now(
        event_type,
        jurisdiction_id=membership.jurisdiction_id if membership else None,
        actor_membership_id=membership.id if membership else None,
        actor_subject=subject,
        request=request,
        details={"reason": reason, "path": request.url.path},
    )
    return exc


def get_current_user(
    request: Request,
    session: Annotated[Session, Depends(db.get_db, scope="function")],
    verifier: Annotated[TokenVerifier, Depends(get_token_verifier)],
) -> CurrentUser:
    token = _bearer_token(request)
    try:
        claims = verifier.verify(token)
    except InvalidToken:
        raise unauthorized("Your session has expired or is invalid. Sign in again.")

    subject = str(claims["sub"])
    is_sign_in = request.url.path == "/api/auth/sign-in"
    denied_event = EventType.SIGN_IN_DENIED if is_sign_in else EventType.ACCESS_DENIED

    db.set_auth_subject(session, subject)
    membership = session.scalar(
        select(UserMembership).where(UserMembership.auth0_user_id == subject)
    )
    if membership is None:
        raise _deny(
            request, denied_event, "no_membership",
            forbidden("no_membership",
                      "Your account is not linked to a jurisdiction. Contact your jurisdiction administrator."),
            subject=subject,
        )

    db.set_jurisdiction(session, membership.jurisdiction_id)

    if membership.status in (MembershipStatus.DEACTIVATED.value, MembershipStatus.REVOKED.value):
        raise _deny(
            request, denied_event, f"membership_{membership.status}",
            forbidden("account_deactivated",
                      "Your account has been deactivated. Contact your jurisdiction administrator."),
            subject=subject, membership=membership,
        )

    now = datetime.now(timezone.utc)
    if membership.status == MembershipStatus.INVITED.value:
        if membership.invitation_expires_at and membership.invitation_expires_at < now:
            raise _deny(
                request, denied_event, "invitation_expired",
                forbidden("invitation_expired",
                          "Your invitation has expired. Ask your administrator to resend it."),
                subject=subject, membership=membership,
            )
        # First authenticated request after the user set a password through
        # the invitation link: the invitation is now accepted.
        membership.status = MembershipStatus.ACTIVE.value
        membership.accepted_at = now
        audit.record(
            session, EventType.INVITATION_ACCEPTED,
            jurisdiction_id=membership.jurisdiction_id,
            actor_membership_id=membership.id, actor_subject=subject,
            target_membership_id=membership.id, request=request,
        )

    jurisdiction = session.get(Jurisdiction, membership.jurisdiction_id)
    if jurisdiction is None or jurisdiction.status != JurisdictionStatus.ACTIVE.value:
        raise _deny(
            request, denied_event, "jurisdiction_inactive",
            forbidden("jurisdiction_inactive",
                      "Your jurisdiction is not active yet. Contact Vendors First support."),
            subject=subject, membership=membership,
        )

    return CurrentUser(
        membership_id=membership.id,
        subject=subject,
        email=membership.email,
        display_name=membership.display_name,
        role=Role(membership.role),
        jurisdiction_id=membership.jurisdiction_id,
        jurisdiction_name=jurisdiction.name,
    )


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
# The same transaction the current user was resolved in (FastAPI caches the
# dependency per request), with the tenant context already set.
TenantSession = Annotated[Session, Depends(db.get_db, scope="function")]


def require_roles(*roles: Role):
    """Dependency factory: the caller must hold one of `roles`."""
    allowed = frozenset(roles)

    def dependency(request: Request, user: CurrentUserDep) -> CurrentUser:
        if user.role not in allowed:
            audit.record_now(
                EventType.ACCESS_DENIED,
                jurisdiction_id=user.jurisdiction_id,
                actor_membership_id=user.membership_id,
                actor_subject=user.subject,
                request=request,
                details={"reason": "role", "role": user.role.value, "path": request.url.path},
            )
            raise forbidden("insufficient_role", "Your role does not allow this action.")
        return user

    return dependency


AdminUser = Annotated[CurrentUser, Depends(require_roles(Role.ADMIN))]
UploaderUser = Annotated[CurrentUser, Depends(require_roles(Role.ADMIN, Role.FINANCE))]
