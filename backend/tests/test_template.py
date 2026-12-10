"""
Template validation: columns by name, every value checked, every problem
collected, and nothing passes to the pipeline unless the whole file is clean.
"""

from __future__ import annotations

import csv
import io

import pytest

from analytics.template import (
    FIELDS,
    MIN_DATA_ROWS,
    RAW_COLUMNS,
    build_template,
    validate_workbook,
)
from backend.tests.conftest import SAMPLE_WORKBOOK
from backend.tests.workbooks import HEADERS, good_row, make_workbook, with_macro
from backend.uploads import issue_report


def validate(content: bytes, name: str = "data.xlsx"):
    return validate_workbook(content, name)


def errors(result) -> list[str]:
    return [i.message for i in result.issues if i.severity == "error"]


def test_sample_dataset_passes():
    result = validate(SAMPLE_WORKBOOK.read_bytes())
    assert result.ok, errors(result)
    assert (result.total_rows, result.successful_rows, result.failed_rows) == (600, 600, 0)
    assert list(result.data.columns) == RAW_COLUMNS


def test_columns_are_matched_by_name_not_position():
    rows = [good_row(i) for i in range(30)]
    order = list(reversed(range(len(HEADERS))))
    result = validate(make_workbook(
        [[row[i] for i in order] for row in rows],
        headers=[HEADERS[i] for i in order],
    ))
    assert result.ok, errors(result)
    first = result.data.iloc[0]
    assert first["County"] == "Fulton"
    assert first["Obligation"] == 100_000
    assert first["Risk_Tier"] == "Low"


def test_header_without_title_row_and_known_spellings():
    headers = list(HEADERS)
    headers[HEADERS.index("Pct Outlayed")] = "% Outlayed"
    headers[HEADERS.index("Awarding Agency")] = "Awarding_Agency"
    result = validate(make_workbook(headers=headers, title=False))
    assert result.ok, errors(result)


def test_missing_and_misnamed_columns_are_reported():
    headers = list(HEADERS)
    headers[HEADERS.index("Recipient")] = "Vendor Name"
    rows = [row[:-1] for row in (good_row(i) for i in range(30))]
    result = validate(make_workbook(rows, headers=headers[:-1]))
    assert not result.ok
    assert "Column 'Recipient' is missing." in errors(result)
    assert "Column 'Risk Tier' is missing." in errors(result)
    assert any("'Vendor Name' is not part of the template" in i.message
               for i in result.issues if i.severity == "warning")
    assert result.data is None
    # Every row lacks the missing values; rows are not compared for duplicates.
    assert (result.failed_rows, result.successful_rows) == (30, 0)
    assert not any("identical" in i.message for i in result.issues)


def test_duplicate_column_is_an_error():
    result = validate(make_workbook([row + ["Fulton"] for row in (good_row(i) for i in range(30))],
                                    headers=HEADERS + ["County"]))
    assert "Column 'County' appears more than once. Keep one and delete the others." in errors(result)


def test_every_bad_value_is_reported_with_its_excel_row():
    rows = [good_row(i) for i in range(30)]
    rows[0][0] = None            # County blank            -> Excel row 3
    rows[1][7] = "soon"          # Processing Lag text     -> row 4
    rows[2][8] = 1.5             # Risk Index out of range -> row 5
    rows[3][10] = "Extreme"      # Risk Tier not a choice  -> row 6
    rows[4][7] = -2              # negative lag            -> row 7
    rows[4][4] = "lots"          # second error, same row  -> row 7
    result = validate(make_workbook(rows))
    assert not result.ok
    found = errors(result)
    assert "Row 3: County is blank. Every column is required." in found
    assert "Row 4: Processing Lag (d) is not a valid number." in found
    assert "Row 5: Risk Index must be between 0 and 1." in found
    assert "Row 6: Risk Tier must be one of: Low, Medium, High." in found
    assert "Row 7: Processing Lag (d) cannot be below 0." in found
    assert "Row 7: Obligation ($) is not a valid number." in found
    assert (result.total_rows, result.failed_rows, result.successful_rows) == (30, 5, 25)
    bad = next(i for i in result.issues if i.row == 4)
    assert (bad.column, bad.value) == ("Processing Lag (d)", "soon")
    assert result.data is None


def test_typed_numbers_and_tier_case_are_accepted():
    rows = [good_row(i) for i in range(30)]
    rows[0][4] = "$1,234.50"
    rows[0][5] = "(500)"
    rows[0][6] = "75%"
    rows[0][10] = "high"
    result = validate(make_workbook(rows))
    assert result.ok, errors(result)
    first = result.data.iloc[0]
    assert (first["Obligation"], first["Outlay"], first["Pct_Outlayed"], first["Risk_Tier"]) == (
        1234.5, -500, 0.75, "High")


def test_negative_obligation_is_allowed():
    # Deobligations are negative in federal spending data.
    rows = [good_row(i) for i in range(30)]
    rows[0][4] = -25_000
    assert validate(make_workbook(rows)).ok


def test_duplicate_rows_are_warnings_not_errors():
    rows = [good_row(i) for i in range(30)]
    rows.append(list(rows[0]))
    result = validate(make_workbook(rows))
    assert result.ok
    assert result.warning_count == 1
    assert result.issues[0].message.startswith("Row 33 is identical to row 3")


def test_blank_rows_are_skipped():
    rows = [good_row(i) for i in range(30)]
    rows.insert(5, [None] * len(HEADERS))
    result = validate(make_workbook(rows))
    assert result.ok and result.total_rows == 30


@pytest.mark.parametrize(
    "content,name,message",
    [
        (b"County,Recipient\n", "data.csv", "must be an Excel workbook (.xlsx)"),
        (b"", "data.xlsx", "The file is empty."),
        (b"<html>not a workbook</html>", "data.xlsx", "is not a valid .xlsx workbook"),
        (b"PK\x03\x04garbage", "data.xlsx", "damaged or is not a valid .xlsx"),
    ],
    ids=["csv", "empty", "renamed-html", "corrupt-zip"],
)
def test_file_level_problems(content, name, message):
    result = validate(content, name)
    assert not result.ok
    assert message in errors(result)[0]


def test_macro_workbook_is_rejected():
    result = validate(with_macro(make_workbook()))
    assert "contains macros" in errors(result)[0]


def test_wrong_sheet_name():
    result = validate(make_workbook(sheet="Sheet1"))
    assert "no sheet named 'Invoice Risk Rankings'" in errors(result)[0]


def test_too_few_rows():
    result = validate(make_workbook([good_row(i) for i in range(MIN_DATA_ROWS - 1)]))
    assert errors(result) == [
        f"The file has {MIN_DATA_ROWS - 1} data rows; the risk model needs at least {MIN_DATA_ROWS}."]


def test_lag_without_variation():
    rows = [good_row(i) for i in range(30)]
    for row in rows:
        row[7] = 12
    assert "same Processing Lag (d)" in errors(validate(make_workbook(rows)))[0]


def test_template_download_has_every_column():
    content = build_template()
    result = validate(content, "template.xlsx")
    # Empty template: the columns are all found; only the data is missing.
    assert errors(result) == ["The 'Invoice Risk Rankings' sheet has no data rows below the column names."]
    assert len(FIELDS) == 11


def test_issue_report_neutralizes_formulas():
    rows = [good_row(i) for i in range(30)]
    rows[1][7] = "@SUM(A1:A9)"
    rows[2][4] = "+cmd|' /C calc'!A0"
    rows[3][5] = "-2+3"
    result = validate(make_workbook(rows))
    report = issue_report(result).decode("utf-8-sig")
    parsed = list(csv.reader(io.StringIO(report)))
    assert parsed[0] == ["Severity", "Row", "Column", "Value", "Problem"]
    values = [line[3] for line in parsed[1:]]
    assert {"'@SUM(A1:A9)", "'+cmd|' /C calc'!A0", "'-2+3"} <= set(values)
    assert all(v[:1] not in ("=", "+", "-", "@") for line in parsed for v in line)
