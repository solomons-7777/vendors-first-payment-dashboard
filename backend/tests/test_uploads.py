"""
The upload lifecycle through the API: who can upload, what gets stored,
what a rejected file leaves behind (nothing the dashboard reads), and that
no jurisdiction can see another's uploads, files, or results.
"""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from analytics import template
from backend.models import AuditEvent, Upload
from backend.tests.conftest import SAMPLE_WORKBOOK
from backend.tests.workbooks import good_row, make_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def upload(client, person, content: bytes | None = None, name: str = "payments.xlsx"):
    content = SAMPLE_WORKBOOK.read_bytes() if content is None else content
    return client.post("/api/uploads", headers=person.headers, files={"file": (name, content, XLSX)})


def bad_workbook() -> bytes:
    rows = [good_row(i) for i in range(30)]
    rows[15][7] = "late"
    return make_workbook(rows)


# ------------------------------------------------------------- happy path

def test_finance_upload_completes_and_feeds_the_dashboard(client, world, owner_session, storage):
    resp = upload(client, world["a_finance"], name="sample_raw_dataset.xlsx")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "completed"
    assert (body["total_rows"], body["successful_rows"], body["failed_rows"]) == (600, 600, 0)
    assert body["has_result"] and body["is_current"] and not body["has_error_report"]
    assert body["uploaded_by"]["name"] == "finance@a.example.gov"
    assert body["template_version"] == template.TEMPLATE_VERSION

    row = owner_session.get(Upload, body["id"])
    prefix = f"jurisdictions/{world.a}/uploads/{row.id}/"
    assert row.storage_key == prefix + "source.xlsx"
    assert row.result_key == prefix + "result.json"
    assert row.completed_at is not None
    assert storage.get(row.storage_key) == SAMPLE_WORKBOOK.read_bytes()

    dash = client.get("/api/dashboard", headers=world["a_admin"].headers).json()
    assert dash["upload"]["id"] == body["id"]
    sheets = dash["result"]
    assert len(sheets["Invoice Risk Rankings"]) == 600
    assert sheets["Portfolio Summary"]["transactions"] == 600
    assert {"Executive Summary", "Vendor Impact", "Feature Importance", "_metrics"} <= set(sheets)

    event = owner_session.scalar(select(AuditEvent).where(AuditEvent.event_type == "data.uploaded"))
    assert event.jurisdiction_id == world.a
    assert event.actor_membership_id == world["a_finance"].membership_id
    assert event.details["status"] == "completed"
    assert event.details["upload_id"] == body["id"]
    assert len(event.details["sha256"]) == 64


def test_admin_can_upload(client, world):
    assert upload(client, world["a_admin"]).json()["status"] == "completed"


def test_template_and_requirements(client, world):
    resp = client.get("/api/uploads/template", headers=world["a_finance"].headers)
    assert resp.status_code == 200
    assert "attachment" in resp.headers["content-disposition"]
    sheet = load_workbook(io.BytesIO(resp.content))["Invoice Risk Rankings"]
    assert [c.value for c in sheet[2]] == [f.header for f in template.FIELDS]

    req = client.get("/api/uploads/requirements", headers=world["a_finance"].headers).json()
    assert req["file_types"] == [".xlsx"]
    assert len(req["columns"]) == 11


# --------------------------------------------------------------- rejects

def test_rejected_file_imports_nothing_and_explains_why(client, world, owner_session):
    resp = upload(client, world["a_finance"], bad_workbook(), name="bad.xlsx")
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "rejected"
    assert (body["total_rows"], body["successful_rows"], body["failed_rows"]) == (30, 29, 1)
    assert body["error_count"] == 1
    assert body["issue_preview"][0] == {
        "severity": "error", "row": 18, "column": "Processing Lag (d)", "value": "late",
        "message": "Row 18: Processing Lag (d) is not a valid number.",
    }
    assert not body["has_result"] and body["has_error_report"]

    row = owner_session.get(Upload, body["id"])
    assert row.result_key is None
    # No completed upload, so the dashboard has nothing to show.
    assert client.get("/api/dashboard", headers=world["a_finance"].headers).json() == {
        "upload": None, "result": None}

    report = client.get(f"/api/uploads/{body['id']}/errors", headers=world["a_finance"].headers)
    assert report.status_code == 200
    assert report.headers["content-type"].startswith("text/csv")
    assert 'filename="bad - problems.csv"' in report.headers["content-disposition"]
    lines = list(csv.reader(io.StringIO(report.content.decode("utf-8-sig"))))
    assert lines == [
        ["Severity", "Row", "Column", "Value", "Problem"],
        ["Error", "18", "Processing Lag (d)", "late", "Row 18: Processing Lag (d) is not a valid number."],
    ]

    result = client.get(f"/api/uploads/{body['id']}/result", headers=world["a_finance"].headers)
    assert result.status_code == 409


def test_rejected_upload_leaves_the_previous_dataset_on_the_dashboard(client, world):
    good = upload(client, world["a_finance"]).json()
    upload(client, world["a_finance"], bad_workbook())
    dash = client.get("/api/dashboard", headers=world["a_executive"].headers).json()
    assert dash["upload"]["id"] == good["id"]


def test_newest_completed_upload_wins(client, world):
    upload(client, world["a_finance"])
    second = upload(client, world["a_admin"], make_workbook(), name="newer.xlsx").json()
    dash = client.get("/api/dashboard", headers=world["a_finance"].headers).json()
    assert dash["upload"]["id"] == second["id"]
    assert dash["result"]["Portfolio Summary"]["transactions"] == 30


def test_non_workbook_is_rejected_not_failed(client, world):
    body = upload(client, world["a_finance"], b"<html></html>", name="payments.xlsx").json()
    assert body["status"] == "rejected"
    assert "not a valid .xlsx workbook" in body["issue_preview"][0]["message"]


def test_oversized_file_is_refused_without_a_record(client, world, owner_session, monkeypatch):
    monkeypatch.setattr(template, "MAX_FILE_BYTES", 1024)
    resp = upload(client, world["a_finance"])
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "file_too_large"
    assert owner_session.scalar(select(Upload)) is None


def test_unexpected_error_is_failed_with_reference(client, world, monkeypatch):
    def explode(_df):
        raise RuntimeError("database password is hunter2")

    monkeypatch.setattr("backend.uploads.build_dashboard_workbook", explode)
    body = upload(client, world["a_finance"]).json()
    assert body["status"] == "failed"
    assert len(body["failure_reference"]) == 12
    assert "hunter2" not in str(body)
    assert client.get("/api/dashboard", headers=world["a_finance"].headers).json()["upload"] is None


def test_same_file_twice_is_flagged(client, world):
    first = upload(client, world["a_finance"]).json()
    assert first["same_file_uploaded_before"] is None
    second = upload(client, world["a_finance"], name="again.xlsx").json()
    assert second["same_file_uploaded_before"]["id"] == first["id"]
    # The same file in another jurisdiction is not a repeat.
    other = upload(client, world["b_finance"]).json()
    assert other["same_file_uploaded_before"] is None


def test_file_name_is_cleaned(client, world):
    body = upload(client, world["a_finance"], name="..\\..\\etc/pass\u202ewd.xlsx").json()
    assert body["file_name"] == "passwd.xlsx"


# ---------------------------------------------------- history and files

def test_history_and_source_download(client, world, owner_session):
    first = upload(client, world["a_finance"], name="one.xlsx").json()
    second = upload(client, world["a_admin"], bad_workbook(), name="two.xlsx").json()

    history = client.get("/api/uploads", headers=world["a_finance"].headers).json()
    assert [u["id"] for u in history] == [second["id"], first["id"]]
    assert [u["is_current"] for u in history] == [False, True]
    assert history[0]["uploaded_by"]["name"] == "admin@a.example.gov"

    detail = client.get(f"/api/uploads/{first['id']}", headers=world["a_finance"].headers).json()
    assert detail["status"] == "completed"

    source = client.get(f"/api/uploads/{first['id']}/source", headers=world["a_finance"].headers)
    assert source.status_code == 200
    assert source.content == SAMPLE_WORKBOOK.read_bytes()
    assert 'filename="one.xlsx"' in source.headers["content-disposition"]
    assert source.headers["x-content-type-options"] == "nosniff"

    events = owner_session.scalars(select(AuditEvent.event_type)).all()
    assert "data.source_downloaded" in events


def test_reopen_an_earlier_result(client, world):
    first = upload(client, world["a_finance"]).json()
    upload(client, world["a_finance"], make_workbook())
    resp = client.get(f"/api/uploads/{first['id']}/result", headers=world["a_finance"].headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["upload"]["id"] == first["id"] and body["upload"]["is_current"] is False
    assert len(body["result"]["Invoice Risk Rankings"]) == 600


def test_admin_archive_hides_upload_and_dashboard_falls_back(client, world, owner_session):
    first = upload(client, world["a_finance"]).json()
    second = upload(client, world["a_finance"], make_workbook()).json()

    assert client.post(f"/api/uploads/{second['id']}/archive",
                       headers=world["a_finance"].headers).status_code == 403
    resp = client.post(f"/api/uploads/{second['id']}/archive", headers=world["a_admin"].headers)
    assert resp.status_code == 200
    assert resp.json()["archived_at"] is not None

    listed = client.get("/api/uploads", headers=world["a_admin"].headers).json()
    assert [u["id"] for u in listed] == [first["id"]]
    everything = client.get("/api/uploads?include_archived=true", headers=world["a_admin"].headers).json()
    assert len(everything) == 2
    dash = client.get("/api/dashboard", headers=world["a_admin"].headers).json()
    assert dash["upload"]["id"] == first["id"]

    # Metadata is kept; nothing is deleted.
    assert owner_session.get(Upload, second["id"]).archived_by == world["a_admin"].membership_id
    assert "data.upload_archived" in owner_session.scalars(select(AuditEvent.event_type)).all()


# ------------------------------------------------------------------ roles

def test_executive_sees_summary_results_only(client, world):
    upload(client, world["a_finance"])
    sheets = client.get("/api/dashboard", headers=world["a_executive"].headers).json()["result"]
    assert "Invoice Risk Rankings" not in sheets
    assert sheets["Portfolio Summary"]["transactions"] == 600
    assert len(sheets["Vendor Impact"]) > 0


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/api/uploads"),
        ("get", "/api/uploads"),
        ("get", "/api/uploads/template"),
        ("get", "/api/uploads/{id}"),
        ("get", "/api/uploads/{id}/source"),
        ("get", "/api/uploads/{id}/errors"),
        ("get", "/api/uploads/{id}/result"),
        ("post", "/api/uploads/{id}/archive"),
    ],
)
def test_executive_cannot_use_upload_endpoints(client, world, method, path):
    upload_id = upload(client, world["a_finance"], bad_workbook()).json()["id"]
    kwargs = {"files": {"file": ("x.xlsx", b"x", XLSX)}} if (method, path) == ("post", "/api/uploads") else {}
    resp = getattr(client, method)(path.format(id=upload_id), headers=world["a_executive"].headers, **kwargs)
    assert resp.status_code == 403
    assert resp.json()["detail"]["code"] == "insufficient_role"


# ------------------------------------------------------------- isolation

@pytest.mark.parametrize(
    "method,suffix",
    [("get", ""), ("get", "/source"), ("get", "/errors"), ("get", "/result"), ("post", "/archive")],
)
def test_other_jurisdiction_cannot_reach_an_upload(client, world, owner_session, method, suffix):
    upload_id = upload(client, world["a_finance"], bad_workbook()).json()["id"]
    if suffix == "/result":
        upload_id = upload(client, world["a_finance"]).json()["id"]
    resp = getattr(client, method)(f"/api/uploads/{upload_id}{suffix}", headers=world["b_admin"].headers)
    assert resp.status_code == 404
    assert owner_session.get(Upload, upload_id).archived_at is None


def test_history_and_dashboard_are_per_jurisdiction(client, world):
    upload(client, world["a_finance"])
    assert client.get("/api/uploads", headers=world["b_admin"].headers).json() == []
    assert client.get("/api/dashboard", headers=world["b_executive"].headers).json()["upload"] is None

    b_upload = upload(client, world["b_finance"], make_workbook()).json()
    a_dash = client.get("/api/dashboard", headers=world["a_finance"].headers).json()
    b_dash = client.get("/api/dashboard", headers=world["b_finance"].headers).json()
    assert a_dash["result"]["Portfolio Summary"]["transactions"] == 600
    assert b_dash["upload"]["id"] == b_upload["id"]
    assert b_dash["result"]["Portfolio Summary"]["transactions"] == 30


def test_upload_rows_are_protected_by_row_level_security(client, world):
    """A query with no tenant filter, on the API's own database role, still
    sees only the jurisdiction in the transaction context."""
    from backend import db

    upload(client, world["a_finance"])
    upload(client, world["b_finance"], make_workbook())
    with db.tenant_transaction(world.b) as session:
        rows = session.scalars(select(Upload)).all()
        assert {r.jurisdiction_id for r in rows} == {world.b}
    session = db.new_session()
    with session.begin():
        assert session.scalars(select(Upload)).all() == []  # no context, no rows
    session.close()
