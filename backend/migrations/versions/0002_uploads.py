"""Uploads: one row per uploaded workbook, isolated by row-level security.

Revision ID: 0002_uploads
Revises: 0001_tenant_foundation
Create Date: 2026-12-07

Same isolation pattern as 0001: every row carries jurisdiction_id, and the
API role can only see and change rows of the jurisdiction set for the
current transaction. There is no DELETE grant: an Administrator archives an
upload, and its metadata and audit trail stay.
"""

import re

from alembic import context, op

revision = "0002_uploads"
down_revision = "0001_tenant_foundation"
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
        """
        CREATE TABLE uploads (
          id                 uuid PRIMARY KEY,
          jurisdiction_id    uuid NOT NULL REFERENCES jurisdictions(id),
          uploaded_by        uuid NOT NULL REFERENCES user_memberships(id),
          file_name          text NOT NULL,
          size_bytes         bigint NOT NULL,
          file_hash          varchar(64) NOT NULL,
          template_version   text NOT NULL,
          status             varchar(16) NOT NULL,
          storage_key        text NOT NULL,
          error_report_key   text,
          result_key         text,
          total_rows         integer,
          successful_rows    integer,
          failed_rows        integer,
          error_count        integer NOT NULL DEFAULT 0,
          warning_count      integer NOT NULL DEFAULT 0,
          issue_preview      jsonb NOT NULL DEFAULT '[]'::jsonb,
          failure_reference  text,
          created_at         timestamptz NOT NULL DEFAULT now(),
          completed_at       timestamptz,
          archived_at        timestamptz,
          archived_by        uuid REFERENCES user_memberships(id),
          CONSTRAINT ck_uploads_status CHECK (
            status IN ('validating', 'rejected', 'processing', 'completed', 'failed')
          ),
          -- Files of one jurisdiction never sit under another's prefix.
          CONSTRAINT ck_uploads_storage_prefix CHECK (
            storage_key LIKE 'jurisdictions/' || jurisdiction_id || '/uploads/' || id || '/%'
            AND (error_report_key IS NULL OR error_report_key LIKE 'jurisdictions/' || jurisdiction_id || '/uploads/' || id || '/%')
            AND (result_key IS NULL OR result_key LIKE 'jurisdictions/' || jurisdiction_id || '/uploads/' || id || '/%')
          )
        );
        CREATE INDEX ix_uploads_jurisdiction_created ON uploads (jurisdiction_id, created_at);
        CREATE INDEX ix_uploads_jurisdiction_hash ON uploads (jurisdiction_id, file_hash);

        ALTER TABLE uploads ENABLE ROW LEVEL SECURITY;
        CREATE POLICY uploads_tenant_read ON uploads
          FOR SELECT USING (jurisdiction_id = app_current_jurisdiction());
        CREATE POLICY uploads_tenant_insert ON uploads
          FOR INSERT WITH CHECK (jurisdiction_id = app_current_jurisdiction());
        CREATE POLICY uploads_tenant_update ON uploads
          FOR UPDATE USING (jurisdiction_id = app_current_jurisdiction())
          WITH CHECK (jurisdiction_id = app_current_jurisdiction());
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON uploads TO {app_role};")


def downgrade() -> None:
    app_role = _app_role()
    op.execute(f"REVOKE ALL ON uploads FROM {app_role}; DROP TABLE uploads;")
