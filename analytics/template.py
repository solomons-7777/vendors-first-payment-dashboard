"""
The upload template and its validation rules.

One template is supported in the first release: the "Invoice Risk Rankings"
sheet of the Invoice_Late_Payment_Analysis workbook, with a title in row 1
and column names in row 2. Columns are matched by name, never by position,
so a file with its columns in a different order is read correctly and a file
with a missing or misnamed column is rejected.

validate_workbook() collects every problem it finds instead of stopping at
the first one. A file with any blocking error is rejected as a whole; no
part of it reaches the analytics pipeline. Warnings (unknown columns,
duplicate rows) are reported but do not block the import.

This module has no web or database dependencies so it can be tested and
reused on its own.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

import pandas as pd

TEMPLATE_VERSION = "invoice-risk-rankings/v1"
SHEET_NAME = "Invoice Risk Rankings"
TITLE = "Invoice Late Payment Analysis"

MAX_FILE_BYTES = 10 * 1024 * 1024
# An .xlsx is a zip archive. A small file that expands to gigabytes is a
# denial-of-service trick, so cap the uncompressed size too.
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_DATA_ROWS = 50_000
# The risk model splits the data 80/20 and needs both late and on-time rows.
MIN_DATA_ROWS = 20
# The header can sit in any of the first few rows (the template puts a title
# above it).
HEADER_SEARCH_ROWS = 5
# A report bigger than this helps nobody; the count of the rest is kept.
MAX_REPORTED_ISSUES = 10_000

Kind = Literal["text", "number"]


@dataclass(frozen=True)
class Field:
    key: str  # column name the analytics pipeline uses
    header: str  # column name in the template
    kind: Kind
    description: str
    aliases: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()


FIELDS: tuple[Field, ...] = (
    Field("County", "County", "text", "County where the award was made."),
    Field("Recipient", "Recipient", "text", "Vendor or recipient name."),
    Field("Awarding_Agency", "Awarding Agency", "text", "Agency that made the award."),
    Field("CFDA_Program", "CFDA Program", "text", "CFDA / Assistance Listing program."),
    Field("Obligation", "Obligation ($)", "number",
          "Obligated amount in dollars. May be negative for a deobligation."),
    Field("Outlay", "Outlay ($)", "number", "Amount paid out in dollars."),
    Field("Pct_Outlayed", "Pct Outlayed", "number",
          "Outlay divided by obligation, as a decimal (0.75 = 75%).",
          aliases=("% Outlayed", "Percent Outlayed")),
    Field("Processing_Lag", "Processing Lag (d)", "number",
          "Days from invoice to payment.", aliases=("Processing Lag",), minimum=0),
    Field("Risk_Index", "Risk Index", "number", "Risk index between 0 and 1.",
          minimum=0, maximum=1),
    Field("Risk_Percentile", "Risk Percentile", "number",
          "Risk percentile between 0 and 1.", minimum=0, maximum=1),
    Field("Risk_Tier", "Risk Tier", "text", "Low, Medium, or High.",
          choices=("Low", "Medium", "High")),
)

RAW_COLUMNS = [f.key for f in FIELDS]


def _normalize(name: Any) -> str:
    """'Obligation ($)', 'obligation', and 'OBLIGATION_' all become 'obligation'."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


_LOOKUP: dict[str, Field] = {}
for _f in FIELDS:
    for _name in (_f.header, _f.key, *_f.aliases):
        _LOOKUP[_normalize(_name)] = _f


# ------------------------------------------------------------------ results

Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class Issue:
    severity: Severity
    message: str
    row: int | None = None  # spreadsheet row number, as Excel shows it
    column: str | None = None
    value: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity,
            "row": self.row,
            "column": self.column,
            "value": self.value,
            "message": self.message,
        }


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0
    total_rows: int = 0
    failed_rows: int = 0
    data: pd.DataFrame | None = None  # set only when there are no errors

    @property
    def ok(self) -> bool:
        return self.error_count == 0

    @property
    def successful_rows(self) -> int:
        return self.total_rows - self.failed_rows

    def add(self, issue: Issue) -> None:
        if issue.severity == "error":
            self.error_count += 1
        else:
            self.warning_count += 1
        if len(self.issues) < MAX_REPORTED_ISSUES:
            self.issues.append(issue)

    def error(self, message: str, **kw: Any) -> None:
        self.add(Issue("error", message, **kw))

    def warning(self, message: str, **kw: Any) -> None:
        self.add(Issue("warning", message, **kw))

    @property
    def omitted_issues(self) -> int:
        return self.error_count + self.warning_count - len(self.issues)


# --------------------------------------------------------------- file checks

def _check_file(content: bytes, file_name: str, result: ValidationResult) -> bool:
    if not file_name.lower().endswith(".xlsx"):
        result.error("The file must be an Excel workbook (.xlsx). CSV and .xls files are not supported.")
        return False
    if not content:
        result.error("The file is empty.")
        return False
    if len(content) > MAX_FILE_BYTES:
        result.error(f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
        return False
    # The extension alone proves nothing: check the bytes are an .xlsx package.
    if not content.startswith(b"PK\x03\x04"):
        result.error("The file is not a valid .xlsx workbook. Save it from Excel as \"Excel Workbook (.xlsx)\".")
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
            uncompressed = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile:
        result.error("The file is damaged or is not a valid .xlsx workbook.")
        return False
    if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
        result.error("The file is not a valid .xlsx workbook. Save it from Excel as \"Excel Workbook (.xlsx)\".")
        return False
    if "xl/vbaProject.bin" in names:
        result.error("The workbook contains macros. Save it as a macro-free \"Excel Workbook (.xlsx)\".")
        return False
    if uncompressed > MAX_UNCOMPRESSED_BYTES:
        result.error("The workbook is too large to process. Remove unused sheets or rows and try again.")
        return False
    return True


# -------------------------------------------------------------- cell values

def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


_NUMBER_TEXT = re.compile(r"^\(?-?\$?\s*-?[\d,]*\.?\d+\)?$")


def _to_number(value: Any) -> float | None:
    """Excel numbers pass through. Text such as "$1,234.50", "(500)", or
    "75%" is accepted because people type it; anything else is invalid."""
    if isinstance(value, bool) or isinstance(value, (datetime, date)):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if not isinstance(value, str):
        return None
    text = value.strip().replace(" ", "")
    percent = text.endswith("%")
    if percent:
        text = text[:-1].strip()
    if not _NUMBER_TEXT.match(text):
        return None
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = float(text.strip("()").replace("$", "").replace(",", "").replace(" ", ""))
    except ValueError:
        return None
    if negative:
        number = -number
    if percent:
        number /= 100
    return number if math.isfinite(number) else None


# ------------------------------------------------------------------ workbook

def _find_header(rows: list[tuple]) -> tuple[int, tuple] | None:
    """Return (index, row) of the row that names the most template columns."""
    best: tuple[int, int, tuple] | None = None
    for index, row in enumerate(rows):
        matches = len({_LOOKUP[n].key for n in (_normalize(c) for c in row if c is not None) if n in _LOOKUP})
        if matches and (best is None or matches > best[0]):
            best = (matches, index, row)
    if best is None or best[0] < 2:
        return None
    return best[1], best[2]


def validate_workbook(content: bytes, file_name: str) -> ValidationResult:
    """Run every check. result.data is the clean DataFrame (columns =
    RAW_COLUMNS) when result.ok, otherwise None."""
    result = ValidationResult()
    if not _check_file(content, file_name, result):
        return result

    from openpyxl import load_workbook  # imported here: slow to import

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        result.error("The workbook could not be opened. It may be damaged or password-protected.")
        return result

    try:
        if SHEET_NAME not in workbook.sheetnames:
            found = ", ".join(f"'{n}'" for n in workbook.sheetnames[:5])
            result.error(
                f"The workbook has no sheet named '{SHEET_NAME}'. Sheets found: {found}. "
                f"Download the template and put the data on that sheet."
            )
            return result
        rows = workbook[SHEET_NAME].iter_rows(values_only=True)
        head = []
        for _ in range(HEADER_SEARCH_ROWS):
            try:
                head.append(next(rows))
            except StopIteration:
                break
        # Anything that goes wrong past this point is unexpected; the caller
        # records it as a technical failure with a support reference.
        _validate_sheet(head, rows, result)
    finally:
        workbook.close()
    return result


def _validate_sheet(head: list[tuple], rest, result: ValidationResult) -> None:
    found = _find_header(head)
    if found is None:
        result.error(
            f"Could not find the column names on the '{SHEET_NAME}' sheet. "
            f"They must be in one of the first {HEADER_SEARCH_ROWS} rows. Use the template."
        )
        return
    header_index, header = found
    header_row_number = header_index + 1

    # ---- columns, by name
    positions: dict[str, int] = {}
    for position, name in enumerate(header):
        if _is_blank(name):
            continue
        spec = _LOOKUP.get(_normalize(name))
        if spec is None:
            result.warning(
                f"Column '{_display(name).strip()}' is not part of the template and was ignored.",
                row=header_row_number, column=_display(name).strip(),
            )
        elif spec.key in positions:
            result.error(
                f"Column '{spec.header}' appears more than once. Keep one and delete the others.",
                row=header_row_number, column=spec.header,
            )
        else:
            positions[spec.key] = position
    for spec in FIELDS:
        if spec.key not in positions:
            result.error(f"Column '{spec.header}' is missing.", row=header_row_number, column=spec.header)
    present = [spec for spec in FIELDS if spec.key in positions]

    # ---- rows
    records: list[list[Any]] = []
    seen: dict[tuple, int] = {}
    data_rows = list(head[header_index + 1:])

    def all_rows():
        yield from data_rows
        yield from rest

    for offset, row in enumerate(all_rows()):
        row_number = header_row_number + 1 + offset
        if row is None or all(_is_blank(v) for v in row):
            continue
        result.total_rows += 1
        if result.total_rows > MAX_DATA_ROWS:
            result.total_rows = MAX_DATA_ROWS
            result.error(f"The sheet has more than {MAX_DATA_ROWS:,} data rows. Split the data into smaller files.")
            return

        values: list[Any] = []
        row_failed = False
        for spec in present:
            position = positions[spec.key]
            raw = row[position] if position < len(row) else None
            value, message = _check_value(spec, raw)
            if message:
                row_failed = True
                result.error(f"Row {row_number}: {spec.header} {message}",
                             row=row_number, column=spec.header, value=_display(raw))
            values.append(value)
        if row_failed:
            result.failed_rows += 1
            continue

        # Two rows can only be compared once every column is present.
        key = tuple(values)
        if len(present) < len(FIELDS):
            pass
        elif key in seen:
            result.warning(
                f"Row {row_number} is identical to row {seen[key]}. Both were kept; "
                f"delete one if it was entered twice.",
                row=row_number,
            )
        else:
            seen[key] = row_number
        records.append(values)

    if result.total_rows == 0:
        result.error(f"The '{SHEET_NAME}' sheet has no data rows below the column names.")
        return
    if result.total_rows < MIN_DATA_ROWS:
        result.error(f"The file has {result.total_rows} data rows; the risk model needs at least {MIN_DATA_ROWS}.")
    if len(present) < len(FIELDS):
        # A missing column leaves a required value blank in every row.
        result.failed_rows = result.total_rows
        return
    if result.error_count:
        return

    data = pd.DataFrame(records, columns=[spec.key for spec in present])
    # The model labels a payment late when its lag is above the median, so
    # it needs lags on both sides of the median.
    lags = data["Processing_Lag"]
    if (lags > lags.median()).nunique() < 2:
        result.error(
            "Every row has the same Processing Lag (d), or nearly so. The risk model needs a mix "
            "of faster and slower payments to learn from."
        )
        return
    result.data = data


def _check_value(spec: Field, raw: Any) -> tuple[Any, str | None]:
    if _is_blank(raw):
        return None, "is blank. Every column is required."
    if spec.kind == "number":
        number = _to_number(raw)
        if number is None:
            return None, "is not a valid number."
        if spec.minimum is not None and number < spec.minimum:
            if spec.maximum is not None:
                return None, f"must be between {spec.minimum:g} and {spec.maximum:g}."
            return None, f"cannot be below {spec.minimum:g}."
        if spec.maximum is not None and number > spec.maximum:
            return None, f"must be between {spec.minimum:g} and {spec.maximum:g}."
        return number, None
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    text = str(raw).strip()
    if spec.choices:
        match = next((c for c in spec.choices if c.lower() == text.lower()), None)
        if match is None:
            return None, f"must be one of: {', '.join(spec.choices)}."
        return match, None
    return text, None


# ------------------------------------------------------------ template file

def build_template() -> bytes:
    """A blank template: the data sheet with the exact column names, and a
    sheet explaining each column."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = SHEET_NAME
    sheet.append([TITLE])
    sheet["A1"].font = Font(bold=True, size=13)
    sheet.append([f.header for f in FIELDS])
    for cell in sheet[2]:
        cell.font = Font(bold=True)
    for index, spec in enumerate(FIELDS):
        sheet.column_dimensions[chr(ord("A") + index)].width = max(14, len(spec.header) + 4)
    sheet.freeze_panes = "A3"

    guide = workbook.create_sheet("Instructions")
    guide.append(["Column", "Required", "Type", "Rules"])
    for cell in guide[1]:
        cell.font = Font(bold=True)
    for spec in FIELDS:
        guide.append([spec.header, "Yes", "Number" if spec.kind == "number" else "Text", spec.description])
    guide.append([])
    guide.append(["Put one payment per row on the 'Invoice Risk Rankings' sheet, starting in row 3."])
    guide.append([f"At least {MIN_DATA_ROWS} rows, at most {MAX_DATA_ROWS:,}. Maximum file size "
                  f"{MAX_FILE_BYTES // (1024 * 1024)} MB. Columns may be in any order."])
    guide.column_dimensions["A"].width = 22
    guide.column_dimensions["D"].width = 70

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def requirements() -> dict[str, Any]:
    """What the upload page tells users before they choose a file."""
    return {
        "template_version": TEMPLATE_VERSION,
        "sheet_name": SHEET_NAME,
        "file_types": [".xlsx"],
        "max_file_bytes": MAX_FILE_BYTES,
        "min_rows": MIN_DATA_ROWS,
        "max_rows": MAX_DATA_ROWS,
        "columns": [
            {"name": f.header, "type": f.kind, "description": f.description} for f in FIELDS
        ],
    }
