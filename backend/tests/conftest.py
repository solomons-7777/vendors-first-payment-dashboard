"""
Test fixtures. Tests run against a real PostgreSQL database
(TEST_DATABASE_URL / TEST_DATABASE_ADMIN_URL in backend/.env) because
row-level security is part of what they verify.

Access tokens are signed with a throwaway RSA key and checked by a verifier
with the same rules as production (RS256, issuer, audience, expiry). The
Auth0 Management API is replaced by an in-memory fake.
"""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Point every setting at the test database before any backend module reads them.
from dotenv import dotenv_values

_env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
for key in ("TEST_DATABASE_URL", "TEST_DATABASE_ADMIN_URL"):
    if not (os.environ.get(key) or _env.get(key)):
        raise RuntimeError(f"{key} is not set. Run backend/scripts/init_local_db.sh first.")
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or _env["TEST_DATABASE_URL"]
os.environ["DATABASE_ADMIN_URL"] = os.environ.get("TEST_DATABASE_ADMIN_URL") or _env["TEST_DATABASE_ADMIN_URL"]
os.environ["AUTH0_DOMAIN"] = "test-tenant.example.com"
os.environ["AUTH0_AUDIENCE"] = "https://api.test.vendorsfirst"
os.environ["APP_BASE_URL"] = "http://localhost:3000"

import jwt  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from backend.auth import InvalidToken, get_token_verifier  # noqa: E402
from backend.config import get_settings  # noqa: E402
from backend.db import get_admin_engine  # noqa: E402
from backend.idp import IdentityProviderError, get_identity_admin  # noqa: E402
from backend.main import app  # noqa: E402
from backend.models import Jurisdiction, UserMembership  # noqa: E402
from backend.storage import LocalFileStorage, get_storage  # noqa: E402

ISSUER = "https://test-tenant.example.com/"
AUDIENCE = "https://api.test.vendorsfirst"
_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(sub: str, *, key=None, audience: str = AUDIENCE, issuer: str = ISSUER,
               expires_in: int = 600) -> str:
    now = int(time.time())
    claims = {"sub": sub, "iss": issuer, "aud": audience, "iat": now, "exp": now + expires_in}
    return jwt.encode(claims, key or _KEY, algorithm="RS256")


class LocalVerifier:
    def verify(self, token: str) -> dict:
        try:
            return jwt.decode(
                token, _KEY.public_key(), algorithms=["RS256"], audience=AUDIENCE,
                issuer=ISSUER, leeway=0,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise InvalidToken(str(exc)) from exc


@dataclass
class FakeIdentityAdmin:
    calls: list[tuple] = field(default_factory=list)
    fail: bool = False

    def _check(self):
        if self.fail:
            raise IdentityProviderError("simulated outage")

    def create_user(self, email, display_name):
        self._check()
        user_id = f"auth0|{uuid.uuid4().hex}"
        self.calls.append(("create_user", email, user_id))
        return user_id

    def create_invitation_link(self, user_id, ttl_seconds):
        self._check()
        self.calls.append(("ticket", user_id, ttl_seconds))
        return f"https://test-tenant.example.com/lo/reset?ticket={uuid.uuid4().hex}"

    def set_blocked(self, user_id, blocked):
        self._check()
        self.calls.append(("set_blocked", user_id, blocked))

    def delete_user(self, user_id):
        self._check()
        self.calls.append(("delete_user", user_id))


def _alembic_config() -> Config:
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["db_url"] = get_settings().database_admin_url
    cfg.attributes["app_db_role"] = get_settings().app_db_role
    return cfg


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    cfg = _alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def clean_tables():
    with get_admin_engine().begin() as conn:
        conn.execute(text(
            "TRUNCATE uploads, audit_events, user_memberships, jurisdictions RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def owner_session():
    """Owner connection (bypasses RLS) for arranging and inspecting data."""
    with Session(get_admin_engine(), expire_on_commit=False) as session:
        yield session


@pytest.fixture
def idp():
    return FakeIdentityAdmin()


@pytest.fixture
def storage(tmp_path):
    return LocalFileStorage(tmp_path / "storage")


@pytest.fixture
def client(idp, storage):
    app.dependency_overrides[get_token_verifier] = lambda: LocalVerifier()
    app.dependency_overrides[get_identity_admin] = lambda: idp
    app.dependency_overrides[get_storage] = lambda: storage
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    app.dependency_overrides.clear()


@dataclass
class Person:
    membership_id: uuid.UUID
    sub: str
    email: str
    jurisdiction_id: uuid.UUID

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {make_token(self.sub)}"}


@dataclass
class World:
    """Two active jurisdictions (A, B) with all three roles each, plus a
    pending jurisdiction C with an admin."""
    a: uuid.UUID
    b: uuid.UUID
    c_pending: uuid.UUID
    people: dict[str, Person]

    def __getitem__(self, key: str) -> Person:
        return self.people[key]


def add_member(session: Session, jurisdiction_id, role: str, email: str, status: str = "active",
               **extra) -> Person:
    sub = f"auth0|{uuid.uuid4().hex}"
    member = UserMembership(
        jurisdiction_id=jurisdiction_id, auth0_user_id=sub, email=email, role=role,
        status=status, accepted_at=datetime.now(timezone.utc) if status == "active" else None,
        **extra,
    )
    session.add(member)
    session.flush()
    return Person(member.id, sub, email, jurisdiction_id)


@pytest.fixture
def world(owner_session) -> World:
    s = owner_session
    with s.begin():
        a = Jurisdiction(name="Alpha County", status="active")
        b = Jurisdiction(name="Beta City", status="active")
        c = Jurisdiction(name="Gamma Township", status="pending")
        s.add_all([a, b, c])
        s.flush()
        people = {}
        for tag, jid in (("a", a.id), ("b", b.id)):
            for role in ("admin", "finance", "executive"):
                people[f"{tag}_{role}"] = add_member(s, jid, role, f"{role}@{tag}.example.gov")
        people["c_admin"] = add_member(s, c.id, "admin", "admin@c.example.gov")
    return World(a.id, b.id, c.id, people)


SAMPLE_WORKBOOK = Path(__file__).resolve().parents[2] / "data" / "sample_raw_dataset.xlsx"
