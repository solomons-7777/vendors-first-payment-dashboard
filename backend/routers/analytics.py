"""
POST /api/upload: run the analytics pipeline on an uploaded workbook.

Phase 1 adds authentication, the role check, and an audit event; the
response is unchanged. Phase 2 (Data Upload and Management proposal)
replaces this with the /api/uploads lifecycle, stored files, and
name-based validation.
"""

from __future__ import annotations

import hashlib
import math
from io import BytesIO

from fastapi import APIRouter, File, Request, UploadFile, status

from analytics.pipeline import PipelineError, build_dashboard_workbook
from backend import audit
from backend.audit import EventType
from backend.auth import UploaderUser, api_error

router = APIRouter(prefix="/api")


def _clean(value):
    """Replace NaN/Infinity with None so the response is valid JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _sheet_to_json(sheet_name: str, data):
    if sheet_name == "_metrics":
        return {k: _clean(v) for k, v in data.items()}
    records = data.to_dict(orient="records")
    return [{k: _clean(v) for k, v in row.items()} for row in records]


# A plain `def` so FastAPI runs the CPU-bound model in a worker thread
# instead of blocking the event loop.
@router.post("/upload")
def upload(request: Request, user: UploaderUser, file: UploadFile = File(...)):
    filename = file.filename or ""
    if not filename.lower().endswith(".xlsx"):
        raise api_error(status.HTTP_400_BAD_REQUEST, "invalid_file_type", "Upload must be an .xlsx file.")

    contents = file.file.read()
    event = {
        "jurisdiction_id": user.jurisdiction_id,
        "actor_membership_id": user.membership_id,
        "actor_subject": user.subject,
        "request": request,
    }
    details = {
        "file_name": filename,
        "size_bytes": len(contents),
        "sha256": hashlib.sha256(contents).hexdigest(),
    }

    try:
        workbook = build_dashboard_workbook(BytesIO(contents))
    except (PipelineError, ValueError, KeyError) as exc:
        audit.record_now(EventType.DATA_UPLOADED, details={**details, "outcome": "rejected"}, **event)
        message = (
            str(exc) if isinstance(exc, PipelineError)
            else "Could not read this file as an Invoice_Late_Payment_Analysis workbook. "
                 "Check that it matches the template."
        )
        raise api_error(status.HTTP_400_BAD_REQUEST, "invalid_workbook", message) from exc

    audit.record_now(EventType.DATA_UPLOADED, details={**details, "outcome": "processed"}, **event)
    return {name: _sheet_to_json(name, data) for name, data in workbook.items()}
