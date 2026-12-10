"""
Database engines and the per-request tenant context.

Every API request runs in one transaction on the non-owner app role. The
transaction carries two settings that row-level security reads:

* app.auth_subject   the verified token subject, set first so the API can
                     load the caller's own membership.
* app.jurisdiction_id  the caller's jurisdiction, set once the membership is
                     loaded. Every tenant table is filtered by it.

Both use set_config(..., is_local => true), so they end with the transaction
and cannot leak to the next request that reuses the pooled connection.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from backend.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_admin_engine() -> Engine:
    """Owner connection. Not subject to RLS -- platform CLI only."""
    return create_engine(get_settings().database_admin_url, pool_pre_ping=True)


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """One transaction per request; commits on success, rolls back on error."""
    session = _session_factory()()
    try:
        with session.begin():
            yield session
    finally:
        session.close()


def new_session() -> Session:
    return _session_factory()()


def set_auth_subject(session: Session, subject: str) -> None:
    session.execute(
        text("SELECT set_config('app.auth_subject', :v, true)"), {"v": subject}
    )


def set_jurisdiction(session: Session, jurisdiction_id: uuid.UUID) -> None:
    session.execute(
        text("SELECT set_config('app.jurisdiction_id', :v, true)"),
        {"v": str(jurisdiction_id)},
    )


@contextmanager
def tenant_transaction(jurisdiction_id: uuid.UUID) -> Iterator[Session]:
    """A separate, short transaction in one jurisdiction's context. For work
    that must commit on its own while a request is still running, such as
    each step of an upload, so a later failure cannot erase the record."""
    session = new_session()
    try:
        with session.begin():
            set_jurisdiction(session, jurisdiction_id)
            yield session
    finally:
        session.close()
