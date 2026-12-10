"""
Runtime configuration, read from environment variables.

Locally these come from backend/.env (copy backend/.env.example). In a
deployed environment they come from the host's protected configuration.
Secrets never live in source code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env", override=False)
except ImportError:  # python-dotenv is optional in deployed environments
    pass


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Environment variable {name} is not set. "
            f"Copy backend/.env.example to backend/.env and fill it in."
        )
    return value


@dataclass(frozen=True)
class Settings:
    # Connection used by the API. Must be a non-owner role that cannot bypass
    # row-level security (see backend/scripts/init_local_db.sh).
    database_url: str
    # Owner connection, used only by migrations and the platform CLI.
    database_admin_url: str
    # Role the migrations grant table privileges to.
    app_db_role: str

    auth0_domain: str
    auth0_audience: str
    auth0_mgmt_client_id: str
    auth0_mgmt_client_secret: str
    auth0_db_connection: str

    # Public URL of the Next.js app; invitation links return users here.
    app_base_url: str
    invitation_ttl_seconds: int

    # Directory for uploaded files when no object storage is configured
    # (local development). See backend/storage.py.
    storage_local_dir: str

    @property
    def auth0_issuer(self) -> str:
        return f"https://{self.auth0_domain}/"

    @property
    def auth0_jwks_url(self) -> str:
        return f"https://{self.auth0_domain}/.well-known/jwks.json"


@lru_cache
def get_settings() -> Settings:
    return Settings(
        database_url=_required("DATABASE_URL"),
        database_admin_url=_required("DATABASE_ADMIN_URL"),
        app_db_role=os.environ.get("APP_DB_ROLE", "vf_app"),
        auth0_domain=_required("AUTH0_DOMAIN"),
        auth0_audience=_required("AUTH0_AUDIENCE"),
        auth0_mgmt_client_id=os.environ.get("AUTH0_MGMT_CLIENT_ID", ""),
        auth0_mgmt_client_secret=os.environ.get("AUTH0_MGMT_CLIENT_SECRET", ""),
        auth0_db_connection=os.environ.get(
            "AUTH0_DB_CONNECTION", "Username-Password-Authentication"
        ),
        app_base_url=os.environ.get("APP_BASE_URL", "http://localhost:3000").rstrip("/"),
        invitation_ttl_seconds=int(os.environ.get("INVITATION_TTL_SECONDS", str(7 * 24 * 3600))),
        # ".nosync" keeps iCloud Drive from syncing or evicting the files.
        storage_local_dir=os.environ.get("STORAGE_LOCAL_DIR", "").strip()
        or str(_REPO_ROOT / "storage.nosync"),
    )
