"""Invitations, role changes, deactivation, and the last-Administrator rule."""

from __future__ import annotations

from sqlalchemy import select

from backend.models import AuditEvent, UserMembership


def _events(session, event_type):
    return session.scalars(select(AuditEvent).where(AuditEvent.event_type == event_type)).all()


def test_invite_creates_account_and_audits(client, world, idp, owner_session):
    resp = client.post("/api/admin/users", headers=world["a_admin"].headers,
                       json={"email": "analyst@a.example.gov", "role": "executive",
                             "display_name": "Ana Analyst"})
    assert resp.status_code == 201
    user = resp.json()["user"]
    assert (user["role"], user["status"], user["display_name"]) == ("executive", "invited", "Ana Analyst")
    assert [c[0] for c in idp.calls] == ["create_user", "ticket"]

    member = owner_session.get(UserMembership, user["id"])
    assert member.auth0_user_id == idp.calls[0][2]
    assert member.invited_by == world["a_admin"].membership_id
    [event] = _events(owner_session, "user.invited")
    assert event.target_membership_id == member.id and event.details == {"role": "executive"}


def test_duplicate_invite_in_same_jurisdiction_conflicts(client, world):
    body = {"email": "dup@a.example.gov", "role": "finance"}
    assert client.post("/api/admin/users", headers=world["a_admin"].headers, json=body).status_code == 201
    resp = client.post("/api/admin/users", headers=world["a_admin"].headers, json=body)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "email_in_use"


def test_invalid_invite_input_is_422(client, world):
    headers = world["a_admin"].headers
    assert client.post("/api/admin/users", headers=headers,
                       json={"email": "not-an-email", "role": "finance"}).status_code == 422
    assert client.post("/api/admin/users", headers=headers,
                       json={"email": "ok@a.example.gov", "role": "superuser"}).status_code == 422


def test_identity_provider_outage_saves_nothing(client, world, idp, owner_session):
    idp.fail = True
    resp = client.post("/api/admin/users", headers=world["a_admin"].headers,
                       json={"email": "later@a.example.gov", "role": "finance"})
    assert resp.status_code == 502
    assert owner_session.scalar(
        select(UserMembership).where(UserMembership.email == "later@a.example.gov")) is None


def test_resend_and_revoke_invitation(client, world, idp, owner_session):
    headers = world["a_admin"].headers
    invited = client.post("/api/admin/users", headers=headers,
                          json={"email": "temp@a.example.gov", "role": "finance"}).json()["user"]
    user_id = invited["id"]
    sub = idp.calls[0][2]

    resent = client.post(f"/api/admin/users/{user_id}/resend-invitation", headers=headers)
    assert resent.status_code == 200
    assert resent.json()["invitation_url"].startswith("https://")

    assert client.post(f"/api/admin/users/{user_id}/revoke-invitation", headers=headers).status_code == 204
    assert ("delete_user", sub) in idp.calls
    listed = client.get("/api/admin/users", headers=headers).json()
    assert user_id not in {u["id"] for u in listed}

    # The revoked identity can no longer get in, and the email can be re-invited.
    from backend.tests.conftest import make_token
    me = client.get("/api/me", headers={"Authorization": f"Bearer {make_token(sub)}"})
    assert me.status_code == 403
    again = client.post("/api/admin/users", headers=headers,
                        json={"email": "temp@a.example.gov", "role": "executive"})
    assert again.status_code == 201
    assert {e.event_type for e in owner_session.scalars(select(AuditEvent))} >= {
        "user.invited", "user.invitation_resent", "user.invitation_revoked"}


def test_cannot_revoke_accepted_account(client, world):
    resp = client.post(f"/api/admin/users/{world['a_finance'].membership_id}/revoke-invitation",
                       headers=world["a_admin"].headers)
    assert resp.status_code == 409


def test_role_change_is_audited(client, world, owner_session):
    target = world["a_executive"]
    resp = client.patch(f"/api/admin/users/{target.membership_id}",
                        headers=world["a_admin"].headers, json={"role": "finance"})
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "finance"
    [event] = _events(owner_session, "user.role_changed")
    assert event.details == {"from": "executive", "to": "finance"}
    # Takes effect on the target's next request.
    assert client.get("/api/me", headers=target.headers).json()["permissions"]["upload_data"] is True


def test_last_admin_cannot_be_downgraded_or_deactivated(client, world):
    admin = world["a_admin"]
    for body in ({"role": "finance"}, {"status": "deactivated"}):
        resp = client.patch(f"/api/admin/users/{admin.membership_id}", headers=admin.headers, json=body)
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "last_admin"
    assert client.get("/api/me", headers=admin.headers).json()["role"] == "admin"


def test_invited_admin_does_not_count_as_active_admin(client, world):
    admin = world["a_admin"]
    client.post("/api/admin/users", headers=admin.headers,
                json={"email": "future-admin@a.example.gov", "role": "admin"})
    resp = client.patch(f"/api/admin/users/{admin.membership_id}", headers=admin.headers,
                        json={"status": "deactivated"})
    assert resp.status_code == 409


def test_admin_can_step_down_when_another_admin_exists(client, world):
    admin, finance = world["a_admin"], world["a_finance"]
    assert client.patch(f"/api/admin/users/{finance.membership_id}", headers=admin.headers,
                        json={"role": "admin"}).status_code == 200
    resp = client.patch(f"/api/admin/users/{admin.membership_id}", headers=admin.headers,
                        json={"role": "executive"})
    assert resp.status_code == 200
    # The former admin has lost admin access immediately.
    assert client.get("/api/admin/users", headers=admin.headers).status_code == 403


def test_deactivate_blocks_at_identity_provider_and_reactivate(client, world, idp, owner_session):
    admin, target = world["a_admin"], world["a_executive"]
    resp = client.patch(f"/api/admin/users/{target.membership_id}", headers=admin.headers,
                        json={"status": "deactivated"})
    assert resp.status_code == 200
    assert resp.json()["user"]["status"] == "deactivated"
    assert ("set_blocked", target.sub, True) in idp.calls
    assert _events(owner_session, "user.deactivated")[0].details == {"blocked_at_identity_provider": True}

    resp = client.patch(f"/api/admin/users/{target.membership_id}", headers=admin.headers,
                        json={"status": "active"})
    assert resp.status_code == 200
    assert ("set_blocked", target.sub, False) in idp.calls
    assert client.get("/api/me", headers=target.headers).status_code == 200


def test_deactivation_still_applies_when_identity_provider_is_down(client, world, idp):
    admin, target = world["a_admin"], world["a_finance"]
    idp.fail = True
    resp = client.patch(f"/api/admin/users/{target.membership_id}", headers=admin.headers,
                        json={"status": "deactivated"})
    assert resp.status_code == 200
    assert resp.json()["warnings"]
    assert client.get("/api/me", headers=target.headers).status_code == 403


def test_list_marks_current_user(client, world):
    users = client.get("/api/admin/users", headers=world["a_admin"].headers).json()
    assert [u["email"] for u in users if u["is_self"]] == ["admin@a.example.gov"]
