"""
Identity-provider administration (Auth0 Management API).

The application never handles passwords. Inviting a user creates the Auth0
account with a random password nobody knows, then issues a password-change
ticket: the link lets the invited person choose their own password, and
Auth0 enrolls MFA at their first sign-in (tenant policy).
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from functools import lru_cache
from typing import Protocol
from urllib.parse import quote

import httpx

from backend.config import get_settings

log = logging.getLogger("backend.idp")


class IdentityProviderError(Exception):
    """The identity provider rejected or failed a request."""


class IdentityAdmin(Protocol):
    def create_user(self, email: str, display_name: str | None) -> str:
        """Create (or reuse) the account for `email`; return its user id."""

    def create_invitation_link(self, user_id: str, ttl_seconds: int) -> str:
        """Return a single-use link where the user sets a password."""

    def set_blocked(self, user_id: str, blocked: bool) -> None:
        """Block or unblock sign-in for this account."""

    def delete_user(self, user_id: str) -> None:
        """Remove the account (used when an invitation is revoked)."""


class Auth0IdentityAdmin:
    def __init__(
        self,
        domain: str,
        client_id: str,
        client_secret: str,
        connection: str,
        result_url: str,
        timeout: float = 10.0,
    ) -> None:
        if not client_id or not client_secret:
            raise IdentityProviderError(
                "AUTH0_MGMT_CLIENT_ID and AUTH0_MGMT_CLIENT_SECRET must be set to manage users."
            )
        self._base = f"https://{domain}"
        self._client_id = client_id
        self._client_secret = client_secret
        self._connection = connection
        self._result_url = result_url
        self._http = httpx.Client(timeout=timeout)
        self._token: str | None = None
        self._token_expires = 0.0
        self._lock = threading.Lock()

    # -- Management API token (client credentials), cached until near expiry
    def _access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_expires - 60:
                return self._token
            resp = self._http.post(
                f"{self._base}/oauth/token",
                json={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "audience": f"{self._base}/api/v2/",
                },
            )
            if resp.status_code != 200:
                raise IdentityProviderError(
                    f"Could not obtain a Management API token ({resp.status_code})."
                )
            body = resp.json()
            self._token = body["access_token"]
            self._token_expires = time.time() + int(body.get("expires_in", 3600))
            return self._token

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        resp = self._http.request(
            method,
            f"{self._base}/api/v2{path}",
            headers={"Authorization": f"Bearer {self._access_token()}"},
            **kwargs,
        )
        return resp

    @staticmethod
    def _fail(action: str, resp: httpx.Response) -> IdentityProviderError:
        # Auth0 error bodies can contain the email; keep them in server logs.
        log.error("Auth0 %s failed: %s %s", action, resp.status_code, resp.text[:500])
        return IdentityProviderError(f"Identity provider could not {action} ({resp.status_code}).")

    def create_user(self, email: str, display_name: str | None) -> str:
        body = {
            "connection": self._connection,
            "email": email,
            # Random and discarded: the invited user sets their own password
            # through the ticket. Long enough to satisfy any password policy.
            "password": secrets.token_urlsafe(32) + "aA1!",
            "email_verified": False,
            "verify_email": False,
        }
        if display_name:
            body["name"] = display_name
        resp = self._request("POST", "/users", json=body)
        if resp.status_code == 201:
            return resp.json()["user_id"]
        if resp.status_code == 409:
            # The account exists (for example a previously revoked invite that
            # could not be deleted). The database's unique email index already
            # guarantees it has no live membership, so reuse it.
            existing = self._request("GET", "/users-by-email", params={"email": email})
            if existing.status_code == 200:
                for user in existing.json():
                    for identity in user.get("identities", []):
                        if identity.get("connection") == self._connection:
                            return user["user_id"]
        raise self._fail("create the user", resp)

    def create_invitation_link(self, user_id: str, ttl_seconds: int) -> str:
        resp = self._request(
            "POST",
            "/tickets/password-change",
            json={
                "user_id": user_id,
                "result_url": self._result_url,
                "ttl_sec": ttl_seconds,
                "mark_email_as_verified": True,
                "includeEmailInRedirect": False,
            },
        )
        if resp.status_code != 201:
            raise self._fail("create the invitation link", resp)
        return resp.json()["ticket"]

    def set_blocked(self, user_id: str, blocked: bool) -> None:
        resp = self._request("PATCH", f"/users/{quote(user_id, safe='')}", json={"blocked": blocked})
        if resp.status_code != 200:
            raise self._fail("update the account", resp)

    def delete_user(self, user_id: str) -> None:
        resp = self._request("DELETE", f"/users/{quote(user_id, safe='')}")
        if resp.status_code not in (204, 404):
            raise self._fail("remove the account", resp)


@lru_cache
def _default_admin() -> Auth0IdentityAdmin:
    s = get_settings()
    return Auth0IdentityAdmin(
        domain=s.auth0_domain,
        client_id=s.auth0_mgmt_client_id,
        client_secret=s.auth0_mgmt_client_secret,
        connection=s.auth0_db_connection,
        result_url=f"{s.app_base_url}/?invited=1",
    )


def get_identity_admin() -> IdentityAdmin:
    """Dependency; tests override it with an in-memory fake."""
    return _default_admin()
