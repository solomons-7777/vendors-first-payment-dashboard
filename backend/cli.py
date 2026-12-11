"""
Platform-operator commands (Vendors First staff only).

A new jurisdiction stays `pending` until an operator confirms the
organization and assigns its first Administrator. That Administrator then
invites everyone else from the user management page.

    .venv/bin/python -m backend.cli create-jurisdiction "Example County"
    .venv/bin/python -m backend.cli list-jurisdictions
    .venv/bin/python -m backend.cli activate-jurisdiction <id> --admin-email admin@example.gov
    .venv/bin/python -m backend.cli suspend-jurisdiction <id>

Uses the owner database connection (DATABASE_ADMIN_URL), which is not
subject to row-level security. Never expose these operations over HTTP.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend import audit, users
from backend.audit import EventType
from backend.config import get_settings
from backend.db import get_admin_engine
from backend.idp import get_identity_admin
from backend.models import Jurisdiction, JurisdictionStatus, Role

ACTOR = "platform-cli"


def _session() -> Session:
    return Session(get_admin_engine(), expire_on_commit=False)


def _get(session: Session, jurisdiction_id: str) -> Jurisdiction:
    try:
        jid = uuid.UUID(jurisdiction_id)
    except ValueError:
        sys.exit(f"Not a jurisdiction id: {jurisdiction_id}")
    jurisdiction = session.get(Jurisdiction, jid)
    if jurisdiction is None:
        sys.exit(f"No jurisdiction with id {jurisdiction_id}")
    return jurisdiction


def create_jurisdiction(name: str) -> None:
    with _session() as session, session.begin():
        jurisdiction = Jurisdiction(name=name.strip(), status=JurisdictionStatus.PENDING.value)
        session.add(jurisdiction)
        session.flush()
        audit.record(session, EventType.JURISDICTION_CREATED,
                     jurisdiction_id=jurisdiction.id, actor_subject=ACTOR)
    print(f"Created pending jurisdiction {jurisdiction.id}  {jurisdiction.name}")


def list_jurisdictions() -> None:
    with _session() as session:
        for j in session.scalars(select(Jurisdiction).order_by(Jurisdiction.name)):
            print(f"{j.id}  {j.status:<9}  {j.name}")


def activate_jurisdiction(jurisdiction_id: str, admin_email: str, admin_name: str | None) -> None:
    with _session() as session, session.begin():
        jurisdiction = _get(session, jurisdiction_id)
        if jurisdiction.status == JurisdictionStatus.ACTIVE.value:
            sys.exit("Jurisdiction is already active. Its Administrators invite further users.")
        try:
            member, link = users.invite_user(
                session, get_identity_admin(),
                jurisdiction_id=jurisdiction.id,
                email=admin_email,
                role=Role.ADMIN,
                display_name=admin_name,
                ttl_seconds=get_settings().invitation_ttl_seconds,
                invited_by=None,
                actor_subject=ACTOR,
            )
        except HTTPException as exc:
            sys.exit(f"Could not invite {admin_email}: {exc.detail['message']}")
        jurisdiction.status = JurisdictionStatus.ACTIVE.value
        jurisdiction.activated_at = datetime.now(timezone.utc)
        audit.record(session, EventType.JURISDICTION_ACTIVATED,
                     jurisdiction_id=jurisdiction.id, actor_subject=ACTOR,
                     target_membership_id=member.id)
    print(f"Activated {jurisdiction.name}. First Administrator invited: {member.email}")
    print("Send this single-use link to them (it expires in "
          f"{get_settings().invitation_ttl_seconds // 86400} days):")
    print(link)


def suspend_jurisdiction(jurisdiction_id: str) -> None:
    with _session() as session, session.begin():
        jurisdiction = _get(session, jurisdiction_id)
        jurisdiction.status = JurisdictionStatus.SUSPENDED.value
        audit.record(session, EventType.JURISDICTION_SUSPENDED,
                     jurisdiction_id=jurisdiction.id, actor_subject=ACTOR)
    print(f"Suspended {jurisdiction.name}. Its users are refused on their next request.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m backend.cli", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-jurisdiction", help="Create a pending jurisdiction")
    p.add_argument("name")
    sub.add_parser("list-jurisdictions", help="List jurisdictions and their status")
    p = sub.add_parser("activate-jurisdiction", help="Confirm a jurisdiction and invite its first Administrator")
    p.add_argument("jurisdiction_id")
    p.add_argument("--admin-email", required=True)
    p.add_argument("--admin-name")
    p = sub.add_parser("suspend-jurisdiction", help="Block every user in a jurisdiction")
    p.add_argument("jurisdiction_id")

    args = parser.parse_args(argv)
    if args.command == "create-jurisdiction":
        create_jurisdiction(args.name)
    elif args.command == "list-jurisdictions":
        list_jurisdictions()
    elif args.command == "activate-jurisdiction":
        activate_jurisdiction(args.jurisdiction_id, args.admin_email, args.admin_name)
    elif args.command == "suspend-jurisdiction":
        suspend_jurisdiction(args.jurisdiction_id)


if __name__ == "__main__":
    main()
