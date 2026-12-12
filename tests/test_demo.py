"""attestory demo: lint a sample workbook, lint it fixed, then compare an edit."""

import json
from pathlib import Path

from typer.testing import CliRunner

from attestory import lint_workbook
from attestory.cli import app

runner = CliRunner()


def test_demo_lints_fixes_and_compares(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    result = runner.invoke(app, ["demo", "--dir", str(demo_dir)])

    assert result.exit_code == 0, result.output
    assert sorted(path.name for path in demo_dir.iterdir()) == [
        "Q4_Forecast_after.xlsx",
        "Q4_Forecast_before.xlsx",
        "Q4_Forecast_report.html",
        "Sales.xlsx",
        "Sales_fixed.xlsx",
        "Sales_fixed_report.html",
        "Sales_report.html",
    ]
    output = " ".join(result.output.split())
    # Lint first: the finding, then the fixed workbook passing, then the edit.
    lint_at = output.index(f"1. Check a workbook on its own: attestory lint {demo_dir / 'Sales.xlsx'}")
    fixed_at = output.index("2. Fix the total")
    compare_at = output.index("3. Compare a workbook before and after an edit")
    assert lint_at < fixed_at < compare_at
    first = output[lint_at:fixed_at]
    assert f"FAIL {demo_dir / 'Sales.xlsx'}: 1 problem found" in first
    assert "ERR001 Sales!E2 SUMIFS ranges don't line up" in first
    assert "Each value is matched with the Region one row above it." in first
    assert f"PASS {demo_dir / 'Sales_fixed.xlsx'}" in output[fixed_at:compare_at]
    assert "Formula replaced by a typed value" in output[compare_at:]
    assert "Expected: the first check FAILs" in output

    report = (demo_dir / "Sales_report.html").read_text(encoding="utf-8")
    assert "SUMIFS ranges don&#39;t line up" in report and "FAIL" in report
    assert "PASS" in (demo_dir / "Sales_fixed_report.html").read_text(encoding="utf-8")
    compare = (demo_dir / "Q4_Forecast_report.html").read_text(encoding="utf-8")
    assert 'Formula replaced by a typed value <span class="where">• Revenue!B4</span>' in compare
    assert "<span>Before</span><code>=SUM(B2:B3)</code>" in compare
    assert "<span>After</span><code>412,000</code> (typed number)" in compare


def test_the_demo_files_give_the_same_results_on_their_own(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    runner.invoke(app, ["demo", "--dir", str(demo_dir)])

    lint = runner.invoke(app, ["lint", str(demo_dir / "Sales.xlsx"), "--json"])
    assert lint.exit_code == 1
    [finding] = json.loads(lint.stdout)["results"][0]["findings"]
    assert (finding["code"], finding["header"], finding["direction"]) == ("ERR001", "Region", "above")
    assert runner.invoke(app, ["lint", str(demo_dir / "Sales_fixed.xlsx")]).exit_code == 0
    # Every rule, not just the defaults: the sample has exactly one problem.
    assert [f["code"] for f in lint_workbook(demo_dir / "Sales.xlsx", select="ALL")["findings"]] == ["ERR001"]
    assert lint_workbook(demo_dir / "Sales_fixed.xlsx", select="ALL")["findings"] == []
    compare = runner.invoke(
        app, ["compare", str(demo_dir / "Q4_Forecast_before.xlsx"), str(demo_dir / "Q4_Forecast_after.xlsx")]
    )
    assert compare.exit_code == 1
    assert "Formula replaced by a typed value" in compare.output


def test_demo_refuses_a_folder_that_isnt_empty(tmp_path: Path):
    (tmp_path / "notes.txt").write_text("keep me", encoding="utf-8")

    result = runner.invoke(app, ["demo", "--dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "isn't an empty folder" in " ".join(result.output.split())
    assert sorted(path.name for path in tmp_path.iterdir()) == ["notes.txt"]
