"""Builds small workbooks for upload tests."""

from __future__ import annotations

import io
import zipfile

from openpyxl import Workbook

from analytics.template import FIELDS, SHEET_NAME

HEADERS = [f.header for f in FIELDS]


def good_row(i: int) -> list:
    """A valid row. Lags vary, so the risk model has late and on-time rows."""
    return [
        ["Fulton", "Cobb", "DeKalb"][i % 3],
        f"Vendor {i % 7:03d}",
        ["Dept. of Transportation", "Dept. of Education"][i % 2],
        ["CFDA-20.205", "CFDA-84.010", "CFDA-93.558"][i % 3],
        100_000 + 1_000 * i,
        60_000 + 500 * i,
        0.6,
        10 + (i * 7) % 50,
        round((i % 10) / 10, 2),
        round((i % 10) / 10, 2),
        ["Low", "Medium", "High"][i % 3],
    ]


def make_workbook(rows: list[list] | None = None, *, headers: list | None = None,
                  sheet: str = SHEET_NAME, title: bool = True) -> bytes:
    workbook = Workbook()
    ws = workbook.active
    ws.title = sheet
    if title:
        ws.append(["Invoice Late Payment Analysis"])
    ws.append(headers if headers is not None else HEADERS)
    for row in rows if rows is not None else [good_row(i) for i in range(30)]:
        ws.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def with_macro(content: bytes) -> bytes:
    """The same workbook with a VBA project added, as an .xlsm would have."""
    source = zipfile.ZipFile(io.BytesIO(content))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        for item in source.infolist():
            target.writestr(item, source.read(item.filename))
        target.writestr("xl/vbaProject.bin", b"\x00" * 16)
    return buffer.getvalue()
