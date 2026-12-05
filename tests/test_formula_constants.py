"""A typed number added to an unchanged calculation is flagged for review.

``=SUM(B2:B10)`` becoming ``=SUM(B2:B10)+5000`` was reported only as an
ordinary formula edit, indistinguishable from a legitimate rewrite.
"""

from pathlib import Path

import openpyxl
import pytest
from typer.testing import CliRunner

from attestory.cli import app, generate_report
from attestory.engine import commit_file, init_workspace
from attestory.parsers.excel import added_constants

runner = CliRunner()


def _audit(tmp_path: Path, before: str, after: str) -> dict:
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    for formula in (before, after):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Revenue"
        sheet["B2"] = 200000
        sheet["B3"] = 212000
        sheet["B4"] = formula
        book.save(workbook)
        record = commit_file(tmp_path, workbook)["record"]
    return record


def test_fudge_factor_fails(tmp_path: Path):
    record = _audit(tmp_path, "=SUM(B2:B3)", "=SUM(B2:B3)+5000")

    assert record["audit_status"] == "FAIL"
    assert any(
        v["rule"] == "formula_constant_added" and v["location"] == "Revenue!B4"
        for v in record["rule_violations"]
    )
    [finding] = [f for f in record["findings"] if f["kind"] == "formula_constant_added"]
    assert finding["location"] == "Revenue!B4"
    assert finding["constants"] == ["5000"]
    assert "5000" in finding["reason"]
    [change] = [f for f in record["findings"] if f["kind"] == "formula_change"]
    assert change["added_constants"] == ["5000"]


def test_ordinary_formula_edit_is_not_flagged(tmp_path: Path):
    record = _audit(tmp_path, "=SUM(B2:B3)", "=AVERAGE(B2:B3)")
    assert not [f for f in record["findings"] if f["kind"] == "formula_constant_added"]


def test_receipt_and_cli_diff_show_the_constant(tmp_path: Path, monkeypatch):
    _audit(tmp_path, "=SUM(B2:B3)", "=SUM(B2:B3)*1.1")
    report = generate_report(tmp_path, "Model.xlsx")
    html = (tmp_path / report["path"]).read_text(encoding="utf-8")
    assert "Typed number added to a formula" in html

    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["diff", "Model.xlsx"])
    assert "CONSTANT" in result.output
    assert "1.1" in result.output


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("=SUM(B2:B10)", "=SUM(B2:B10)+5000", ["5000"]),
        ("=SUM(B2:B10)", "=-5000+SUM(B2:B10)", ["-5000"]),
        ("=SUM(B2:B10)", "=SUM(B2:B10) - 1", ["1"]),
        ("=B4", "=B4*1.1", ["1.1"]),
        ("=B4", "=B4*(1+10%)", ["1", "10%"]),
        ("=B4+1", "=B4+2", ["2"]),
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
