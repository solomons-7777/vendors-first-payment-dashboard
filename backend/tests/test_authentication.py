"""401 for missing or invalid identity, 403 for identity without permission."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from backend.models import AuditEvent, Jurisdiction, UserMembership
from backend.tests.conftest import _OTHER_KEY, SAMPLE_WORKBOOK, make_token

PROTECTED = [
    ("get", "/api/me"),
    ("post", "/api/auth/sign-in"),
    ("get", "/api/admin/users"),
    ("post", "/api/admin/users"),
    ("patch", "/api/admin/users/00000000-0000-0000-0000-000000000000"),
    ("post", "/api/upload"),
]


@pytest.mark.parametrize("method,path", PROTECTED)
def test_missing_token_is_401(client, world, method, path):
    resp = getattr(client, method)(path)
    assert resp.status_code == 401
    assert resp.json()["detail"]["code"] == "unauthenticated"
    assert resp.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "token_kwargs",
    [
        {"key": _OTHER_KEY},                       # signed by someone else
        {"audience": "https://another-api"},       # token for a different API
        {"issuer": "https://evil.example.com/"},   # different issuer
        {"expires_in": -120},                      # expired
    ],
    ids=["bad-signature", "wrong-audience", "wrong-issuer", "expired"],
)
def test_invalid_token_is_401(client, world, token_kwargs):
    token = make_token(world["a_admin"].sub, **token_kwargs)
    resp = client.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_garbage_and_wrong_scheme_are_401(client, world):
    assert client.get("/api/me", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Basic abc"}).status_code == 401


def test_valid_identity_without_membership_is_403_and_audited(client, owner_session):
    token = make_token("auth0|stranger")
    resp = client.post("/api/auth/sign-in", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "no_membership"

    event = owner_session.scalar(select(AuditEvent).where(AuditEvent.event_type == "auth.sign_in_denied"))
    assert event is not None
    assert event.actor_subject == "auth0|stranger"
    assert event.jurisdiction_id is None
    assert event.details["reason"] == "no_membership"


@pytest.mark.parametrize(
    "role,upload,details,manage",
    [("admin", True, True, True), ("finance", True, True, False), ("executive", False, False, False)],
)
def test_me_reports_role_and_jurisdiction(client, world, role, upload, details, manage):
    person = world[f"a_{role}"]
    body = client.get("/api/me", headers=person.headers).json()
    assert body["role"] == role
    assert body["jurisdiction"] == {"id": str(world.a), "name": "Alpha County"}
    assert body["permissions"] == {"upload_data": upload, "view_details": details, "manage_users": manage}


def test_sign_in_records_event_and_timestamp(client, world, owner_session):
    person = world["a_finance"]
    assert client.post("/api/auth/sign-in", headers=person.headers).status_code == 200

    member = owner_session.get(UserMembership, person.membership_id)
    assert member.last_sign_in_at is not None
    event = owner_session.scalar(select(AuditEvent).where(AuditEvent.event_type == "auth.sign_in"))
    assert event.actor_membership_id == person.membership_id
    assert event.jurisdiction_id == world.a


@pytest.mark.parametrize("person", ["finance", "executive"])
def test_non_admins_cannot_manage_users(client, world, person):
    headers = world[f"a_{person}"].headers
    assert client.get("/api/admin/users", headers=headers).status_code == 403
    resp = client.post("/api/admin/users", headers=headers,
                       json={"email": "new@a.example.gov", "role": "admin"})
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "insufficient_role"
    target = world["a_executive"].membership_id
    resp = client.patch(f"/api/admin/users/{target}", headers=headers, json={"role": "admin"})
    assert resp.status_code == 403


def test_executive_cannot_upload(client, world, owner_session):
    resp = client.post(
        "/api/upload", headers=world["a_executive"].headers,
        files={"file": ("data.xlsx", b"irrelevant", "application/octet-stream")},
    )
    assert resp.status_code == 403
    denied = owner_session.scalar(select(AuditEvent).where(AuditEvent.event_type == "auth.access_denied"))
    assert denied.details["reason"] == "role"


def test_finance_can_upload_and_upload_is_audited(client, world, owner_session):
    with open(SAMPLE_WORKBOOK, "rb") as fh:
        resp = client.post(
            "/api/upload", headers=world["a_finance"].headers,
            files={"file": ("sample_raw_dataset.xlsx", fh,
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
    assert resp.status_code == 200, resp.text
    assert "Executive Summary" in resp.json()

    event = owner_session.scalar(select(AuditEvent).where(AuditEvent.event_type == "data.uploaded"))
    assert event.jurisdiction_id == world.a
    assert event.details["outcome"] == "processed"
    assert event.details["file_name"] == "sample_raw_dataset.xlsx"
    assert len(event.details["sha256"]) == 64


def test_deactivated_user_is_blocked_on_next_request(client, world, owner_session):
    person = world["a_finance"]
    assert client.get("/api/me", headers=person.headers).status_code == 200

    resp = client.patch(f"/api/admin/users/{person.membership_id}",
                        headers=world["a_admin"].headers, json={"status": "deactivated"})
    assert resp.status_code == 200

    # Same, still-valid token: refused immediately.
    resp = client.get("/api/me", headers=person.headers)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "account_deactivated"


@pytest.mark.parametrize("status", ["pending", "suspended"])
def test_inactive_jurisdiction_is_403(client, world, owner_session, status):
    with owner_session.begin():
        owner_session.get(Jurisdiction, world.a).status = status
    resp = client.get("/api/me", headers=world["a_admin"].headers)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "jurisdiction_inactive"
    # The pending fixture jurisdiction is refused as well.
    assert client.get("/api/me", headers=world["c_admin"].headers).status_code == 403


def test_invitation_accepted_on_first_sign_in(client, world, idp, owner_session):
    resp = client.post("/api/admin/users", headers=world["a_admin"].headers,
                       json={"email": "New.Person@A.example.gov", "role": "finance"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["user"]["status"] == "invited"
    assert body["user"]["email"] == "new.person@a.example.gov"
    assert body["invitation_url"].startswith("https://")

    created_sub = next(c[2] for c in idp.calls if c[0] == "create_user")
    headers = {"Authorization": f"Bearer {make_token(created_sub)}"}
    me = client.post("/api/auth/sign-in", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "finance"

    member = owner_session.get(UserMembership, body["user"]["id"])
    assert member.status == "active"
    assert member.accepted_at is not None


def test_expired_invitation_is_refused(client, world, owner_session):
    from backend.tests.conftest import add_member

    with owner_session.begin():
        person = add_member(
            owner_session, world.a, "finance", "late@a.example.gov", status="invited",
            invitation_expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
    resp = client.get("/api/me", headers=person.headers)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "invitation_expired"


def test_unexpected_errors_hide_internals(client, world, monkeypatch):
    import backend.routers.identity as identity

    def boom(user):
        raise RuntimeError("database password is hunter2")

    monkeypatch.setattr(identity, "_me", boom)
    resp = client.get("/api/me", headers=world["a_admin"].headers)
    assert resp.status_code == 500
    detail = resp.json()["detail"]
    assert detail["code"] == "internal_error"
    assert "hunter2" not in resp.text
    assert detail["reference"] in detail["message"]
