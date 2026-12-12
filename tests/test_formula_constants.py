"""A typed number added to an unchanged calculation is flagged for review.

``=SUM(B2:B10)`` becoming ``=SUM(B2:B10)+5000`` was reported only as an
ordinary formula edit, indistinguishable from a legitimate rewrite.
"""

from pathlib import Path

import openpyxl
import pytest
from edit_check import check_edit, findings, problems
from typer.testing import CliRunner

from attestory.cli import app
from attestory.core.formulas import added_constants

runner = CliRunner()


def _workbook(path: Path, formula: str) -> Path:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 200000
    sheet["B3"] = 212000
    sheet["B4"] = formula
    book.save(path)
    return path


def _audit(tmp_path: Path, before: str, after: str) -> dict:
    original = _workbook(tmp_path / "before.xlsx", before).read_bytes()
    edited = _workbook(tmp_path / "Model.xlsx", after).read_bytes()
    return check_edit(original, edited)


def test_fudge_factor_fails(tmp_path: Path):
    report = _audit(tmp_path, "=SUM(B2:B3)", "=SUM(B2:B3)+5000")

    assert report["outcome"] == "FAIL"
    assert ("constant_added", "Revenue!B4") in problems(report)
    [finding] = findings(report, "constant_added")
    assert finding["location"] == "Revenue!B4"
    assert finding["constants"] == ["5000"]
    assert "5000" in finding["explanation"]
    assert finding["before"]["formula"] == "=SUM(B2:B3)"
    assert finding["after"]["formula"] == "=SUM(B2:B3)+5000"
    # One finding for the cell: the formula change is the constant.
    assert [f["kind"] for f in report["findings"] if f["location"] == "Revenue!B4"] == [
        "constant_added"
    ]


def test_ordinary_formula_edit_is_not_flagged(tmp_path: Path):
    report = _audit(tmp_path, "=SUM(B2:B3)", "=AVERAGE(B2:B3)")
    assert not findings(report, "constant_added")
    assert findings(report, "formula_changed")


def test_report_and_compare_output_show_the_constant(tmp_path: Path):
    before = _workbook(tmp_path / "before.xlsx", "=SUM(B2:B3)")
    after = _workbook(tmp_path / "Model.xlsx", "=SUM(B2:B3)*1.1")
    receipt = tmp_path / "receipt.html"

    result = runner.invoke(
        app, ["compare", str(before), str(after), "--html-report", str(receipt)]
    )

    assert result.exit_code == 1
    assert "Typed number added to a formula" in receipt.read_text(encoding="utf-8")
    assert "Typed number added to a formula" in result.output
    assert "1.1" in result.output


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("=SUM(B2:B10)", "=SUM(B2:B10)+5000", ["5000"]),
        ("=SUM(B2:B10)", "=-5000+SUM(B2:B10)", ["-5000"]),
        ("=SUM(B2:B10)", "=SUM(B2:B10) - 1", ["1"]),
        ("=B4", "=B4*1.1", ["1.1"]),
        ("=B4", "=B4*(1+10%)", ["1", "10%"]),
        ("=B4+1", "=B4+2", []),
        ("=B4*2", "=B4*2*2", ["2"]),
        ("=revenue!b4", "=Revenue!B4+1", ["1"]),
        # Function arguments and comparisons aren't adjustments.
        ("=B4", "=ROUND(B4,2)", []),
        ("=B4", "=IF(B4>5,B4,0)", []),
        ("=MAX(B1,B2)", "=MAX(B1,B2,-5)", []),
        # Range edits and rewrites that drop a reference aren't flagged.
        ("=SUM(B2:B3)", "=SUM(B2:B4)", []),
        ("=SUM(B2:B3)", "=SUM(C2:C3)+1", []),
        ("=B4+1", "=B4+1", []),
        ("=100", "=100+1", []),
        (None, "=B4+1", []),
    ],
)
def test_added_constants(old, new, expected):
    assert added_constants(old, new) == expected


def test_frozen_sum_fails_even_when_the_number_is_unchanged(tmp_path):
    frozen = _audit(tmp_path, "=SUM(B2:B3)", "=412000")
    assert frozen["outcome"] == "FAIL"
    [finding] = findings(frozen, "reference_replaced")
    assert finding["references"] == ["B2:B3"]
    assert finding["constants"] == ["412000"]
    rewrite = _audit(tmp_path, "=SUM(B2:B3)", "=B2+B3")
    assert not findings(rewrite, "reference_replaced")
