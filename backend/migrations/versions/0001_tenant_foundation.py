"""Tenant foundation: jurisdictions, user_memberships, audit_events, with RLS.

Revision ID: 0001_tenant_foundation
Revises:
Create Date: 2026-11-17

Isolation has two layers:

1. Every API query filters by the signed-in user's jurisdiction_id.
2. Row-level security restricts the API's database role (APP_DB_ROLE, a
   non-owner role without BYPASSRLS) to the jurisdiction set for the current
   transaction via `SET LOCAL app.jurisdiction_id`. A query that forgets the
   filter still cannot see another jurisdiction's rows.

The owner role (used by migrations and the platform CLI) is the table owner
and therefore not subject to these policies.
"""

import re

from alembic import context, op

revision = "0001_tenant_foundation"
down_revision = None
branch_labels = None
depends_on = None


def _app_role() -> str:
    role = context.config.attributes["app_db_role"]
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", role):
        raise RuntimeError(f"APP_DB_ROLE {role!r} is not a plain lowercase identifier")
    return role


def upgrade() -> None:
    app_role = _app_role()

    op.execute(
        f"""
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_role}') THEN
            RAISE EXCEPTION 'Database role {app_role} does not exist. Run backend/scripts/init_local_db.sh or create it first.';
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_role}' AND (rolsuper OR rolbypassrls)) THEN
            RAISE EXCEPTION 'Database role {app_role} must not be a superuser or have BYPASSRLS.';
          END IF;
        END $$;
        """
    )

    # Tenant context helpers. Empty string (the value after SET LOCAL expires)
    # is treated as "no context", which matches no rows.
    op.execute(
        """
        CREATE FUNCTION app_current_jurisdiction() RETURNS uuid
          LANGUAGE sql STABLE
          AS $$ SELECT nullif(current_setting('app.jurisdiction_id', true), '')::uuid $$;

        CREATE FUNCTION app_current_subject() RETURNS text
          LANGUAGE sql STABLE
          AS $$ SELECT nullif(current_setting('app.auth_subject', true), '') $$;
        """
    )

    op.execute(
        """
        CREATE TABLE jurisdictions (
          id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          name          text NOT NULL UNIQUE,
          status        varchar(16) NOT NULL DEFAULT 'pending',
          created_at    timestamptz NOT NULL DEFAULT now(),
          activated_at  timestamptz,
          CONSTRAINT ck_jurisdictions_status CHECK (status IN ('pending', 'active', 'suspended'))
        );

        CREATE TABLE user_memberships (
          id                     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          jurisdiction_id        uuid NOT NULL REFERENCES jurisdictions(id),
          auth0_user_id          text UNIQUE,
          email                  text NOT NULL,
          display_name           text,
          role                   varchar(16) NOT NULL,
          status                 varchar(16) NOT NULL DEFAULT 'invited',
          invited_by             uuid REFERENCES user_memberships(id),
          invited_at             timestamptz NOT NULL DEFAULT now(),
          invitation_expires_at  timestamptz,
          accepted_at            timestamptz,
          deactivated_at         timestamptz,
          last_sign_in_at        timestamptz,
          created_at             timestamptz NOT NULL DEFAULT now(),
          updated_at             timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT ck_user_memberships_role CHECK (role IN ('admin', 'finance', 'executive')),
          CONSTRAINT ck_user_memberships_status CHECK (status IN ('invited', 'active', 'deactivated', 'revoked'))
        );
        CREATE UNIQUE INDEX uq_user_memberships_live_email
          ON user_memberships (lower(email)) WHERE status <> 'revoked';
        CREATE INDEX ix_user_memberships_jurisdiction_id ON user_memberships (jurisdiction_id);

        CREATE TABLE audit_events (
          id                    bigserial PRIMARY KEY,
          occurred_at           timestamptz NOT NULL DEFAULT now(),
          jurisdiction_id       uuid REFERENCES jurisdictions(id),
          actor_membership_id   uuid REFERENCES user_memberships(id),
          actor_subject         text,
          event_type            text NOT NULL,
          target_membership_id  uuid REFERENCES user_memberships(id),
          ip_address            inet,
          user_agent            text,
          details               jsonb NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX ix_audit_events_jurisdiction_occurred ON audit_events (jurisdiction_id, occurred_at);
        CREATE INDEX ix_audit_events_actor_membership_id ON audit_events (actor_membership_id);
        """
    )

    op.execute(
        """
        ALTER TABLE jurisdictions ENABLE ROW LEVEL SECURITY;
        CREATE POLICY jurisdictions_tenant_read ON jurisdictions
          FOR SELECT USING (id = app_current_jurisdiction());

        ALTER TABLE user_memberships ENABLE ROW LEVEL SECURITY;
        -- Lets the API find the caller's own membership before the tenant
        -- context is known. Matches only the verified token subject.
        CREATE POLICY memberships_self_read ON user_memberships
          FOR SELECT USING (auth0_user_id = app_current_subject());
        CREATE POLICY memberships_tenant_read ON user_memberships
          FOR SELECT USING (jurisdiction_id = app_current_jurisdiction());
        CREATE POLICY memberships_tenant_insert ON user_memberships
          FOR INSERT WITH CHECK (jurisdiction_id = app_current_jurisdiction());
        CREATE POLICY memberships_tenant_update ON user_memberships
          FOR UPDATE USING (jurisdiction_id = app_current_jurisdiction())
          WITH CHECK (jurisdiction_id = app_current_jurisdiction());

        ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
        CREATE POLICY audit_tenant_read ON audit_events
          FOR SELECT USING (jurisdiction_id = app_current_jurisdiction());
        CREATE POLICY audit_insert ON audit_events
          FOR INSERT WITH CHECK (
            jurisdiction_id IS NULL OR jurisdiction_id = app_current_jurisdiction()
          );
        """
    )

    # Least privilege: no DELETE anywhere, audit events are append-only, and
    # the API cannot create or edit jurisdictions (platform CLI only).
    op.execute(
        f"""
        GRANT USAGE ON SCHEMA public TO {app_role};
        GRANT SELECT ON jurisdictions TO {app_role};
        GRANT SELECT, INSERT, UPDATE ON user_memberships TO {app_role};
        GRANT SELECT, INSERT ON audit_events TO {app_role};
        GRANT USAGE ON SEQUENCE audit_events_id_seq TO {app_role};
        GRANT EXECUTE ON FUNCTION app_current_jurisdiction(), app_current_subject() TO {app_role};
        """
    )


def downgrade() -> None:
    app_role = _app_role()
    op.execute(
        f"""
        REVOKE ALL ON audit_events, user_memberships, jurisdictions FROM {app_role};
        DROP TABLE audit_events;
        DROP TABLE user_memberships;
        DROP TABLE jurisdictions;
        DROP FUNCTION app_current_subject();
        DROP FUNCTION app_current_jurisdiction();
        """
    )
