"""Numbers retyped as text must not pass unnoticed (#74).

Snapshots stored only each cell's value as a string, so 412000 and "412000"
looked identical, and numeric assertions accepted any text that float() could
parse, including "NaN" and "inf".
"""

from pathlib import Path

import openpyxl
import pytest
from edit_check import check_edit, findings, problems
from typer.testing import CliRunner

from attestory import compare_workbooks
from attestory.cli import app
from attestory.core.values import looks_numeric

runner = CliRunner()


def _save(path: Path, b2: object, a2: object = "North") -> Path:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["A2"] = a2
    sheet["B2"] = b2
    sheet["B3"] = 212000
    workbook.save(path)
    return path


def _pair(tmp_path: Path, before: dict, after: dict) -> tuple[Path, Path]:
    return _save(tmp_path / "before.xlsx", **before), _save(tmp_path / "Model.xlsx", **after)


def _audit(tmp_path: Path, before: dict, after: dict) -> dict:
    original, edited = _pair(tmp_path, before, after)
    return check_edit(original.read_bytes(), edited.read_bytes())


def _rule_failures(tmp_path: Path, before: dict, after: dict, rules: dict) -> list[dict]:
    report = compare_workbooks(*_pair(tmp_path, before, after), rules=rules)
    return [f for f in report["findings"] if f["kind"] == "rule_failed"]


@pytest.mark.parametrize("text", ["200000", "$200,000", "(200,000)", " 2.5e5 ", "−200000"])
def test_number_replaced_by_numeric_text_fails(tmp_path: Path, text: str):
    report = _audit(tmp_path, {"b2": 200000}, {"b2": text})

    assert report["outcome"] == "FAIL"
    assert problems(report) == {("number_stored_as_text", "Revenue!B2")}
    [change] = findings(report, "number_stored_as_text")
    assert "SUM" in change["explanation"]
    assert (change["before"]["value_type"], change["after"]["value_type"]) == ("number", "text")


def test_identical_digits_as_text_are_a_change(tmp_path: Path):
    # The case that used to produce no diff at all.
    report = _audit(tmp_path, {"b2": 200000}, {"b2": "200000"})
    assert report["direct_edits"] == ["Revenue!B2"]
    assert [f["location"] for f in report["findings"] if f["location"] != "workbook"] == [
        "Revenue!B2"
    ]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({"b2": 200000}, {"b2": 210000}),  # number edit
        ({"b2": 200000}, {"b2": "n/a"}),  # deliberate non-numeric text
        ({"b2": 200000}, {"b2": 200000, "a2": "2024"}),  # text label edit
        ({"b2": "200000"}, {"b2": "210000"}),  # was already text
    ],
)
def test_other_value_edits_do_not_fail(tmp_path: Path, before: dict, after: dict):
    report = _audit(tmp_path, before, after)
    assert report["outcome"] != "FAIL"
    assert not problems(report)


@pytest.mark.parametrize("text", ["412000", "NaN", "inf", "1e9"])
def test_numeric_assertions_require_a_number(tmp_path: Path, text: str):
    rules = {"assertions": [{"location": "Revenue!B2", "min_value": 0}]}
    [failure] = _rule_failures(tmp_path, {"b2": "seed"}, {"b2": text}, rules)
    assert failure["location"] == "Revenue!B2"
    assert "holds text, not a number" in failure["explanation"]


def test_numeric_assertion_still_accepts_numbers(tmp_path: Path):
    rules = {"assertions": [{"location": "Revenue!B2", "min_value": 0}]}
    assert _rule_failures(tmp_path, {"b2": 5}, {"b2": 7}, rules) == []


def test_report_and_compare_output_show_the_retyped_cell(tmp_path: Path):
    before, after = _pair(tmp_path, {"b2": 200000}, {"b2": "200000"})
    receipt = tmp_path / "receipt.html"

    result = runner.invoke(
        app, ["compare", str(before), str(after), "--html-report", str(receipt)]
    )

    assert result.exit_code == 1
    assert "Number replaced by text" in receipt.read_text(encoding="utf-8")
    assert "Number replaced by text" in result.output
    assert "Revenue!B2" in result.output


@pytest.mark.parametrize(
    ("text", "numeric"),
    [
        ("412000", True),
        ("412,000.50", True),
        ("$412,000", True),
        ("-5", True),
        ("(5)", True),
        ("12%", True),
        ("€1,234", True),
        ("n/a", False),
        ("", False),
        ("Q4", False),
        ("12 units", False),
        ("1,23", False),
        ("$", False),
    ],
)
def testlooks_numeric(text: str, numeric: bool):
    assert looks_numeric(text) is numeric


@pytest.mark.parametrize("location", ["Revenue!B2", "'Revenue'!$B$2", "revenue!b2"])
def test_numeric_assertions_require_a_number_for_excel_style_references(
    tmp_path: Path, location: str
):
    rules = {"assertions": [{"location": location, "min_value": 0}]}
    [failure] = _rule_failures(tmp_path, {"b2": 5}, {"b2": "412000"}, rules)
    assert failure["location"] == "Revenue!B2"
    assert "holds text, not a number" in failure["explanation"]
