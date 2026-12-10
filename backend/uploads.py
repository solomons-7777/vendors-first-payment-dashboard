"""
The upload lifecycle: receive, validate, process, and keep the results.

    validating -> rejected                 (blocking problem; nothing imported)
    validating -> processing -> completed  (dashboard results stored)
                             -> failed     (unexpected error; support reference)

Each step commits in its own short transaction, so the history shows what
happened even if a later step fails. Files go to private storage under the
jurisdiction's prefix; the uploads table holds the state and the keys.

The jurisdiction always comes from the signed-in user, never the request.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Any

import numpy as np
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from analytics.pipeline import PipelineError, build_dashboard_workbook
from analytics.template import TEMPLATE_VERSION, Issue, ValidationResult, validate_workbook
from backend import audit, db
from backend.audit import EventType
from backend.auth import CurrentUser
from backend.models import Upload, UploadStatus
from backend.storage import FileStorage, upload_key

log = logging.getLogger("backend.uploads")

RESULT_VERSION = 1
PREVIEW_ISSUES = 20

# Transaction-level sheets. Executives see summary results only.
DETAIL_SHEETS = ("Invoice Risk Rankings",)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clean_file_name(name: str | None) -> str:
    """The name as the user's computer had it, minus any path, control
    characters, or excess length. Used for display and downloads only; the
    stored file's location never depends on it."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip()
    return (name or "upload.xlsx")[:200]


# -------------------------------------------------------------- the flow

def create_upload(
    *,
    user: CurrentUser,
    request: Request | None,
    file_name: str,
    content: bytes,
    storage: FileStorage,
) -> tuple[Upload, Upload | None]:
    """Run an upload to its final status. Returns the upload and, when the
    same file was uploaded to this jurisdiction before, the latest earlier
    upload of it."""
    jurisdiction_id = user.jurisdiction_id
    upload_id = uuid.uuid4()
    file_hash = hashlib.sha256(content).hexdigest()
    source_key = upload_key(jurisdiction_id, upload_id, "source.xlsx")

    # 1. Keep the original file, then record the upload.
    storage.put(source_key, content)
    try:
        with db.tenant_transaction(jurisdiction_id) as session:
            previous = session.scalar(
                select(Upload)
                .where(Upload.jurisdiction_id == jurisdiction_id, Upload.file_hash == file_hash)
                .order_by(Upload.created_at.desc())
                .limit(1)
            )
            upload = Upload(
                id=upload_id,
                jurisdiction_id=jurisdiction_id,
                uploaded_by=user.membership_id,
                file_name=file_name,
                size_bytes=len(content),
                file_hash=file_hash,
                template_version=TEMPLATE_VERSION,
                status=UploadStatus.VALIDATING.value,
                storage_key=source_key,
            )
            session.add(upload)
    except Exception:
        storage.delete(source_key)
        raise

    # 2. Validate everything before anything is imported.
    try:
        result = validate_workbook(content, file_name)
    except Exception:
        return _fail(upload, user, request, "validation"), previous

    if not result.ok:
        return _reject(upload, user, request, result, storage), previous

    _update(upload, status=UploadStatus.PROCESSING.value, **_counts(result))

    # 3. Run the existing analytics pipeline on the validated rows.
    try:
        workbook = build_dashboard_workbook(result.data)
    except PipelineError as exc:
        # The data passed every row check but still cannot support the model.
        result.error(str(exc))
        result.failed_rows = result.total_rows
        return _reject(upload, user, request, result, storage), previous
    except Exception:
        return _fail(upload, user, request, "analytics"), previous

    try:
        result_key = upload_key(jurisdiction_id, upload_id, "result.json")
        storage.put(result_key, _result_document(upload, workbook))
        report_key = None
        if result.issues:  # warnings only, at this point
            report_key = upload_key(jurisdiction_id, upload_id, "issues.csv")
            storage.put(report_key, issue_report(result))
    except Exception:
        return _fail(upload, user, request, "storage"), previous

    _finish(
        upload, user, request,
        status=UploadStatus.COMPLETED.value,
        result_key=result_key,
        error_report_key=report_key,
        issue_preview=_preview(result.issues),
    )
    return upload, previous


def _counts(result: ValidationResult) -> dict[str, Any]:
    return {
        "total_rows": result.total_rows,
        "successful_rows": result.successful_rows,
        "failed_rows": result.failed_rows,
        "error_count": result.error_count,
        "warning_count": result.warning_count,
    }


def _update(upload: Upload, **changes: Any) -> None:
    with db.tenant_transaction(upload.jurisdiction_id) as session:
        row = session.get(Upload, upload.id, with_for_update=True)
        for name, value in changes.items():
            setattr(row, name, value)
            setattr(upload, name, value)


def _finish(upload: Upload, user: CurrentUser, request: Request | None, **changes: Any) -> None:
    changes["completed_at"] = _now()
    with db.tenant_transaction(upload.jurisdiction_id) as session:
        row = session.get(Upload, upload.id, with_for_update=True)
        for name, value in changes.items():
            setattr(row, name, value)
            setattr(upload, name, value)
        audit.record(
            session, EventType.DATA_UPLOADED,
            jurisdiction_id=upload.jurisdiction_id,
            actor_membership_id=user.membership_id,
            actor_subject=user.subject,
            request=request,
            details={
                "upload_id": str(upload.id),
                "file_name": upload.file_name,
                "size_bytes": upload.size_bytes,
                "sha256": upload.file_hash,
                "status": upload.status,
                "total_rows": upload.total_rows,
                "error_count": upload.error_count,
                "warning_count": upload.warning_count,
                **({"reference": upload.failure_reference} if upload.failure_reference else {}),
            },
        )


def _reject(upload: Upload, user: CurrentUser, request: Request | None,
            result: ValidationResult, storage: FileStorage) -> Upload:
    report_key = upload_key(upload.jurisdiction_id, upload.id, "issues.csv")
    storage.put(report_key, issue_report(result))
    _finish(
        upload, user, request,
        status=UploadStatus.REJECTED.value,
        error_report_key=report_key,
        issue_preview=_preview(result.issues),
        **_counts(result),
    )
    return upload


def _fail(upload: Upload, user: CurrentUser, request: Request | None, stage: str) -> Upload:
    """Unexpected error: users get a reference, the log gets the trace."""
    reference = uuid.uuid4().hex[:12]
    log.exception("Upload %s failed during %s [ref %s]", upload.id, stage, reference)
    _finish(upload, user, request, status=UploadStatus.FAILED.value, failure_reference=reference)
    return upload


def _preview(issues: list[Issue]) -> list[dict[str, Any]]:
    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity == "warning"]
    return [i.as_dict() for i in (errors + warnings)[:PREVIEW_ISSUES]]


# ----------------------------------------------------------- the report

def _safe_cell(value: Any) -> str:
    """Neutralize spreadsheet formulas (CSV injection): a cell that starts
    with = + - @ would otherwise run as a formula when opened in Excel."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def issue_report(result: ValidationResult) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Severity", "Row", "Column", "Value", "Problem"])
    for issue in sorted(result.issues, key=lambda i: (i.severity != "error", i.row or 0)):
        writer.writerow([
            issue.severity.capitalize(),
            issue.row or "",
            _safe_cell(issue.column),
            _safe_cell(issue.value),
            _safe_cell(issue.message),
        ])
    if result.omitted_issues:
        writer.writerow(["", "", "", "", f"{result.omitted_issues:,} more problems were found but are not listed. "
                                          f"Fix the ones above and upload again."])
    # A byte-order mark so Excel opens the file as UTF-8.
    return ("﻿" + buffer.getvalue()).encode("utf-8")


# ------------------------------------------------------------ the result

def _json_default(value: Any) -> Any:
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return _finite(float(value))
    if isinstance(value, np.bool_):
        return bool(value)
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _finite(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return _finite(float(value))
    return value


def _result_document(upload: Upload, workbook: dict[str, Any]) -> bytes:
    sheets: dict[str, Any] = {}
    for name, data in workbook.items():
        sheets[name] = _clean(data if isinstance(data, dict) else data.to_dict(orient="records"))
    document = {
        "result_version": RESULT_VERSION,
        "upload_id": str(upload.id),
        "jurisdiction_id": str(upload.jurisdiction_id),
        "template_version": upload.template_version,
        "generated_at": _now().isoformat(),
        "sheets": sheets,
    }
    return json.dumps(document, default=_json_default, allow_nan=False).encode("utf-8")


def load_result(upload: Upload, user: CurrentUser, storage: FileStorage) -> dict[str, Any]:
    """The stored dashboard result, trimmed to what the user's role may see."""
    document = json.loads(storage.get(upload.result_key))
    if document.get("jurisdiction_id") != str(user.jurisdiction_id):
        # Belt and braces: the row already passed row-level security.
        raise PermissionError("Stored result belongs to another jurisdiction")
    sheets = document["sheets"]
    if not user.can_view_details:
        sheets = {k: v for k, v in sheets.items() if k not in DETAIL_SHEETS}
    return sheets


# --------------------------------------------------------------- queries

def latest_completed(session: Session, jurisdiction_id: uuid.UUID) -> Upload | None:
    return session.scalar(
        select(Upload)
        .where(
            Upload.jurisdiction_id == jurisdiction_id,
            Upload.status == UploadStatus.COMPLETED.value,
            Upload.archived_at.is_(None),
        )
        .order_by(Upload.completed_at.desc(), Upload.created_at.desc())
        .limit(1)
    )
