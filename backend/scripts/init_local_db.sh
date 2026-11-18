#!/usr/bin/env bash
# Create the local development databases and roles.
#
#   vf_owner  owns the tables; used by migrations and the platform CLI.
#   vf_app    the API's role: no superuser, no BYPASSRLS, so row-level
#             security always applies to it.
#
# Creates vendors_first (development) and vendors_first_test (pytest), and
# writes fresh random local passwords into backend/.env. Safe to re-run.
# Local development only: in a deployed environment, create these roles in the
# managed database and keep the credentials in the host's secret store.
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$BACKEND_DIR/.env"
[ -f "$ENV_FILE" ] || cp "$BACKEND_DIR/.env.example" "$ENV_FILE"

OWNER_PW="$(openssl rand -hex 16)"
APP_PW="$(openssl rand -hex 16)"
HOST="${PGHOST_FOR_APP:-localhost}"
PORT="${PGPORT:-5432}"

psql -v ON_ERROR_STOP=1 -q -d postgres <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'vf_owner') THEN
    CREATE ROLE vf_owner LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'vf_app') THEN
    CREATE ROLE vf_app LOGIN;
  END IF;
END
\$\$;
ALTER ROLE vf_owner NOSUPERUSER PASSWORD '$OWNER_PW';
ALTER ROLE vf_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD '$APP_PW';
SQL

for db in vendors_first vendors_first_test; do
  if ! psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'" | grep -q 1; then
    createdb -O vf_owner "$db"
    echo "Created database $db"
  fi
done

set_var() {
  local key="$1" value="$2"
  if grep -q "^$key=" "$ENV_FILE"; then
    # '|' as the sed delimiter: URLs contain '/'.
    sed -i '' "s|^$key=.*|$key=$value|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
}

set_var DATABASE_URL "postgresql+psycopg://vf_app:$APP_PW@$HOST:$PORT/vendors_first"
set_var DATABASE_ADMIN_URL "postgresql+psycopg://vf_owner:$OWNER_PW@$HOST:$PORT/vendors_first"
set_var TEST_DATABASE_URL "postgresql+psycopg://vf_app:$APP_PW@$HOST:$PORT/vendors_first_test"
set_var TEST_DATABASE_ADMIN_URL "postgresql+psycopg://vf_owner:$OWNER_PW@$HOST:$PORT/vendors_first_test"

echo "Database URLs written to backend/.env"
echo "Next: .venv/bin/alembic -c backend/alembic.ini upgrade head"
