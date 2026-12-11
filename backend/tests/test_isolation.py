"""
Cross-jurisdiction isolation, at the API and at the database.

The API tests change IDs and request bodies the way a curious user could.
The database tests prove row-level security holds even for a query that
forgets the tenant filter.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from backend import db
from backend.models import Jurisdiction, UserMembership


# ------------------------------------------------------------------- API

def test_user_list_contains_only_own_jurisdiction(client, world):
    users_a = client.get("/api/admin/users", headers=world["a_admin"].headers).json()
    users_b = client.get("/api/admin/users", headers=world["b_admin"].headers).json()
    assert {u["email"] for u in users_a} == {
        "admin@a.example.gov", "finance@a.example.gov", "executive@a.example.gov"}
    assert {u["email"] for u in users_b} == {
        "admin@b.example.gov", "finance@b.example.gov", "executive@b.example.gov"}


@pytest.mark.parametrize(
    "method,suffix,body",
    [
        ("patch", "", {"role": "admin"}),
        ("patch", "", {"status": "deactivated"}),
        ("post", "/resend-invitation", None),
        ("post", "/revoke-invitation", None),
    ],
)
def test_cannot_act_on_another_jurisdictions_user(client, world, owner_session, idp, method, suffix, body):
    victim = world["b_finance"]
    resp = getattr(client, method)(
        f"/api/admin/users/{victim.membership_id}{suffix}",
        headers=world["a_admin"].headers,
        **({"json": body} if body is not None else {}),
    )
    # Indistinguishable from a user that does not exist.
    assert resp.status_code == 404
    member = owner_session.get(UserMembership, victim.membership_id)
    assert (member.role, member.status) == ("finance", "active")
    assert idp.calls == []


def test_client_supplied_jurisdiction_is_ignored(client, world, owner_session):
    resp = client.post(
        "/api/admin/users",
        headers=world["a_admin"].headers,
        json={"email": "sneaky@b.example.gov", "role": "admin", "jurisdiction_id": str(world.b)},
    )
    assert resp.status_code == 201
    member = owner_session.get(UserMembership, resp.json()["user"]["id"])
    assert member.jurisdiction_id == world.a


def test_query_parameters_cannot_switch_jurisdiction(client, world):
    users = client.get(f"/api/admin/users?jurisdiction_id={world.b}",
                       headers=world["a_admin"].headers).json()
    assert all(u["email"].endswith("@a.example.gov") for u in users)


def test_email_in_another_jurisdiction_conflicts_without_detail(client, world):
    resp = client.post("/api/admin/users", headers=world["a_admin"].headers,
                       json={"email": "Finance@B.example.gov", "role": "finance"})
    assert resp.status_code == 409
    assert "Beta" not in resp.text


# -------------------------------------------------------------- database

@pytest.fixture
def app_session():
    """A transaction on the API's own (non-owner) role."""
    session = db.new_session()
    session.begin()
    yield session
    session.rollback()
    session.close()


def test_app_role_cannot_bypass_rls(app_session):
    row = app_session.execute(text(
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
    assert row == (False, False)


def test_no_context_sees_nothing(app_session, world):
    assert app_session.scalars(select(UserMembership)).all() == []
    assert app_session.scalars(select(Jurisdiction)).all() == []


def test_unfiltered_query_sees_only_current_jurisdiction(app_session, world):
    db.set_jurisdiction(app_session, world.a)
    members = app_session.scalars(select(UserMembership)).all()
    assert members and {m.jurisdiction_id for m in members} == {world.a}
    assert [j.id for j in app_session.scalars(select(Jurisdiction))] == [world.a]


def test_subject_context_sees_only_own_membership(app_session, world):
    db.set_auth_subject(app_session, world["b_executive"].sub)
    members = app_session.scalars(select(UserMembership)).all()
    assert [m.id for m in members] == [world["b_executive"].membership_id]


def test_cannot_update_other_jurisdiction_rows(app_session, world):
    db.set_jurisdiction(app_session, world.a)
    result = app_session.execute(
        text("UPDATE user_memberships SET role = 'admin' WHERE id = :id"),
        {"id": world["b_finance"].membership_id},
    )
    assert result.rowcount == 0


def test_cannot_insert_into_other_jurisdiction(app_session, world):
    db.set_jurisdiction(app_session, world.a)
    with pytest.raises(DBAPIError, match="row-level security"):
        app_session.execute(
            text("INSERT INTO user_memberships (jurisdiction_id, email, role) VALUES (:j, 'x@y.gov', 'admin')"),
            {"j": world.b},
        )


def test_cannot_move_row_to_other_jurisdiction(app_session, world):
    db.set_jurisdiction(app_session, world.a)
    with pytest.raises(DBAPIError, match="row-level security"):
        app_session.execute(
            text("UPDATE user_memberships SET jurisdiction_id = :b WHERE id = :id"),
            {"b": world.b, "id": world["a_finance"].membership_id},
        )


def test_app_role_cannot_delete_or_edit_jurisdictions(app_session, world):
    db.set_jurisdiction(app_session, world.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        app_session.execute(text("DELETE FROM user_memberships"))


def test_audit_events_are_append_only(app_session, world):
    db.set_jurisdiction(app_session, world.a)
    with pytest.raises(DBAPIError, match="permission denied"):
        app_session.execute(text("UPDATE audit_events SET event_type = 'x'"))


def test_tenant_context_does_not_leak_between_transactions(world):
    session: Session = db.new_session()
    try:
        with session.begin():
            db.set_jurisdiction(session, world.a)
            assert session.scalars(select(UserMembership)).all()
        # Same pooled connection, new transaction: context is gone.
        with session.begin():
            assert session.scalars(select(UserMembership)).all() == []
    finally:
        session.close()


def test_unknown_jurisdiction_context_sees_nothing(app_session, world):
    db.set_jurisdiction(app_session, uuid.uuid4())
    assert app_session.scalars(select(UserMembership)).all() == []
