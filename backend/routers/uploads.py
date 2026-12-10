"""
Upload and dashboard endpoints (Data Upload and Management proposal).

    GET  /api/uploads/requirements   what the template needs
    GET  /api/uploads/template       blank template workbook
    POST /api/uploads                upload a workbook; returns the upload
    GET  /api/uploads                this jurisdiction's upload history
    GET  /api/uploads/{id}           status, counts, first problems
    GET  /api/uploads/{id}/source    the original file
    GET  /api/uploads/{id}/errors    the full problem report (CSV)
    GET  /api/uploads/{id}/result    dashboard results of a completed upload
    POST /api/uploads/{id}/archive   hide an upload (Administrators)
    GET  /api/dashboard              latest completed results, for every role

Upload endpoints are for Administrators and Finance / AP Staff. Every query
is limited to the signed-in user's jurisdiction, and row-level security
enforces the same limit in the database. An upload from another
jurisdiction is indistinguishable from one that does not exist (404).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from analytics import template
from backend import audit, uploads
from backend.audit import EventType
from backend.auth import AdminUser, CurrentUser, CurrentUserDep, TenantSession, UploaderUser, api_error
from backend.models import Upload, UploadStatus, UserMembership
from backend.storage import FileStorage, get_storage

router = APIRouter(prefix="/api")

Storage = Annotated[FileStorage, Depends(get_storage)]


# ---------------------------------------------------------------- shapes

class Person(BaseModel):
    id: uuid.UUID
    name: str


class UploadSummary(BaseModel):
    id: uuid.UUID
    file_name: str
    uploaded_by: Person
    created_at: datetime
    completed_at: datetime | None
    status: str
    total_rows: int | None
    successful_rows: int | None
    failed_rows: int | None
    error_count: int
    warning_count: int
    has_error_report: bool
    has_result: bool
    archived_at: datetime | None
    is_current: bool


class Issue(BaseModel):
    severity: str
    row: int | None
    column: str | None
    value: str | None
    message: str


class EarlierUpload(BaseModel):
    id: uuid.UUID
    file_name: str
    created_at: datetime
    status: str


class UploadDetail(UploadSummary):
    size_bytes: int
    template_version: str
    issue_preview: list[Issue]
    failure_reference: str | None
    same_file_uploaded_before: EarlierUpload | None = None


class Dashboard(BaseModel):
    upload: UploadSummary | None
    result: dict[str, Any] | None


# --------------------------------------------------------------- helpers

def _names(session: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = session.execute(
        select(UserMembership.id, UserMembership.display_name, UserMembership.email)
        .where(UserMembership.id.in_(ids))
    )
    return {row.id: row.display_name or row.email for row in rows}


def _summary(upload: Upload, names: dict[uuid.UUID, str], current_id: uuid.UUID | None) -> dict[str, Any]:
    return {
        "id": upload.id,
        "file_name": upload.file_name,
        "uploaded_by": {"id": upload.uploaded_by, "name": names.get(upload.uploaded_by, "Unknown user")},
        "created_at": upload.created_at,
        "completed_at": upload.completed_at,
        "status": upload.status,
        "total_rows": upload.total_rows,
        "successful_rows": upload.successful_rows,
        "failed_rows": upload.failed_rows,
        "error_count": upload.error_count,
        "warning_count": upload.warning_count,
        "has_error_report": upload.error_report_key is not None,
        "has_result": upload.result_key is not None and upload.status == UploadStatus.COMPLETED.value,
        "archived_at": upload.archived_at,
        "is_current": upload.id == current_id,
    }


def _detail(session: Session, upload: Upload, user: CurrentUser) -> dict[str, Any]:
    current = uploads.latest_completed(session, user.jurisdiction_id)
    return {
        **_summary(upload, _names(session, {upload.uploaded_by}), current.id if current else None),
        "size_bytes": upload.size_bytes,
        "template_version": upload.template_version,
        "issue_preview": upload.issue_preview,
        "failure_reference": upload.failure_reference,
    }


def _get(session: Session, user: CurrentUser, upload_id: uuid.UUID) -> Upload:
    upload = session.scalar(
        select(Upload).where(Upload.id == upload_id, Upload.jurisdiction_id == user.jurisdiction_id)
    )
    if upload is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "upload_not_found", "Upload not found.")
    return upload


def _download(content: bytes, file_name: str, media_type: str) -> Response:
    ascii_name = file_name.encode("ascii", "replace").decode().replace('"', "'").replace("?", "_")
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_name)}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


def _event(user: CurrentUser, request: Request) -> dict[str, Any]:
    return {
        "jurisdiction_id": user.jurisdiction_id,
        "actor_membership_id": user.membership_id,
        "actor_subject": user.subject,
        "request": request,
    }


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# -------------------------------------------------------------- template

@router.get("/uploads/requirements")
def requirements(user: UploaderUser) -> dict[str, Any]:
    return template.requirements()


@router.get("/uploads/template")
def download_template(user: UploaderUser) -> Response:
    return _download(template.build_template(), "Invoice_Risk_Rankings_template.xlsx", XLSX)


# ---------------------------------------------------------------- upload

# A plain `def`: FastAPI runs it in a worker thread, so validation and the
# CPU-bound model do not block other requests.
@router.post("/uploads", status_code=status.HTTP_201_CREATED, response_model=UploadDetail)
def create_upload(
    request: Request,
    user: UploaderUser,
    session: TenantSession,
    storage: Storage,
    file: UploadFile = File(...),
):
    content = file.file.read(template.MAX_FILE_BYTES + 1)
    if len(content) > template.MAX_FILE_BYTES:
        raise api_error(
            status.HTTP_413_CONTENT_TOO_LARGE, "file_too_large",
            f"The file is larger than {template.MAX_FILE_BYTES // (1024 * 1024)} MB.",
        )

    upload, earlier = uploads.create_upload(
        user=user, request=request, file_name=uploads.clean_file_name(file.filename),
        content=content, storage=storage,
    )
    # Read back through the request's own tenant-scoped session.
    upload = _get(session, user, upload.id)
    body = _detail(session, upload, user)
    if earlier is not None:
        body["same_file_uploaded_before"] = {
            "id": earlier.id, "file_name": earlier.file_name,
            "created_at": earlier.created_at, "status": earlier.status,
        }
    return body


# --------------------------------------------------------------- history

@router.get("/uploads", response_model=list[UploadSummary])
def list_uploads(
    user: UploaderUser,
    session: TenantSession,
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = select(Upload).where(Upload.jurisdiction_id == user.jurisdiction_id)
    if not include_archived:
        query = query.where(Upload.archived_at.is_(None))
    rows = session.scalars(query.order_by(Upload.created_at.desc()).limit(limit)).all()
    names = _names(session, {u.uploaded_by for u in rows})
    current = uploads.latest_completed(session, user.jurisdiction_id)
    return [_summary(u, names, current.id if current else None) for u in rows]


@router.get("/uploads/{upload_id}", response_model=UploadDetail)
def get_upload(upload_id: uuid.UUID, user: UploaderUser, session: TenantSession):
    return _detail(session, _get(session, user, upload_id), user)


@router.get("/uploads/{upload_id}/source")
def download_source(upload_id: uuid.UUID, request: Request, user: UploaderUser,
                    session: TenantSession, storage: Storage) -> Response:
    upload = _get(session, user, upload_id)
    content = storage.get(upload.storage_key)
    audit.record(session, EventType.DATA_SOURCE_DOWNLOADED, **_event(user, request),
                 details={"upload_id": str(upload.id), "file_name": upload.file_name})
    return _download(content, upload.file_name, XLSX)


@router.get("/uploads/{upload_id}/errors")
def download_errors(upload_id: uuid.UUID, request: Request, user: UploaderUser,
                    session: TenantSession, storage: Storage) -> Response:
    upload = _get(session, user, upload_id)
    if upload.error_report_key is None:
        raise api_error(status.HTTP_404_NOT_FOUND, "no_error_report", "This upload has no problem report.")
    content = storage.get(upload.error_report_key)
    audit.record(session, EventType.DATA_ERROR_REPORT_DOWNLOADED, **_event(user, request),
                 details={"upload_id": str(upload.id), "file_name": upload.file_name})
    stem = upload.file_name.rsplit(".", 1)[0]
    return _download(content, f"{stem} - problems.csv", "text/csv; charset=utf-8")


@router.get("/uploads/{upload_id}/result")
def get_result(upload_id: uuid.UUID, user: UploaderUser, session: TenantSession,
               storage: Storage) -> Dashboard:
    upload = _get(session, user, upload_id)
    if upload.status != UploadStatus.COMPLETED.value or upload.result_key is None:
        raise api_error(status.HTTP_409_CONFLICT, "no_result",
                        "Only completed uploads have dashboard results.")
    current = uploads.latest_completed(session, user.jurisdiction_id)
    names = _names(session, {upload.uploaded_by})
    return Dashboard(
        upload=UploadSummary(**_summary(upload, names, current.id if current else None)),
        result=uploads.load_result(upload, user, storage),
    )


@router.post("/uploads/{upload_id}/archive", response_model=UploadDetail)
def archive_upload(upload_id: uuid.UUID, request: Request, user: AdminUser, session: TenantSession):
    upload = _get(session, user, upload_id)
    if upload.status in (UploadStatus.VALIDATING.value, UploadStatus.PROCESSING.value):
        raise api_error(status.HTTP_409_CONFLICT, "upload_in_progress",
                        "This upload is still being processed. Archive it once it finishes.")
    if upload.archived_at is None:
        upload.archived_at = datetime.now(timezone.utc)
        upload.archived_by = user.membership_id
        audit.record(session, EventType.DATA_UPLOAD_ARCHIVED, **_event(user, request),
                     details={"upload_id": str(upload.id), "file_name": upload.file_name,
                              "status": upload.status})
        session.flush()
    return _detail(session, upload, user)


# ------------------------------------------------------------- dashboard

@router.get("/dashboard")
def dashboard(user: CurrentUserDep, session: TenantSession, storage: Storage) -> Dashboard:
    """The jurisdiction's most recent completed results. Executives get
    summary results only."""
    upload = uploads.latest_completed(session, user.jurisdiction_id)
    if upload is None:
        return Dashboard(upload=None, result=None)
    names = _names(session, {upload.uploaded_by})
    return Dashboard(
        upload=UploadSummary(**_summary(upload, names, upload.id)),
        result=uploads.load_result(upload, user, storage),
    )
