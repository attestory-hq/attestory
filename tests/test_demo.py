"""attestory demo: two sample workbooks, compared, with the HTML report."""

from pathlib import Path

from typer.testing import CliRunner

from attestory.cli import app

runner = CliRunner()


def test_demo_writes_both_workbooks_and_the_report(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    result = runner.invoke(app, ["demo", "--dir", str(demo_dir)])

    assert result.exit_code == 0, result.output
    assert sorted(path.name for path in demo_dir.iterdir()) == [
        "Q4_Forecast_after.xlsx",
        "Q4_Forecast_before.xlsx",
        "Q4_Forecast_report.html",
    ]
    output = " ".join(result.output.split())
    assert "FAIL" in output
    assert "Expected result: FAIL" in output
    assert "Formula replaced by a typed value" in output
    assert "Revenue!B4" in output
    assert f"attestory compare {demo_dir / 'Q4_Forecast_before.xlsx'}" in output

    report = (demo_dir / "Q4_Forecast_report.html").read_text(encoding="utf-8")
    assert "FAIL" in report
    assert 'Formula replaced by a typed value <span class="where">• Revenue!B4</span>' in report
    assert "<span>Before</span><code>=SUM(B2:B3)</code>" in report
    assert "<span>After</span><code>412,000</code> (typed number)" in report


def test_the_demo_files_fail_compare_the_same_way(tmp_path: Path):
    demo_dir = tmp_path / "demo"
    runner.invoke(app, ["demo", "--dir", str(demo_dir)])

    result = runner.invoke(
        app,
        ["compare", str(demo_dir / "Q4_Forecast_before.xlsx"),
         str(demo_dir / "Q4_Forecast_after.xlsx")],
    )

    assert result.exit_code == 1
    assert "Formula replaced by a typed value" in result.output


def test_demo_refuses_a_folder_that_isnt_empty(tmp_path: Path):
    (tmp_path / "notes.txt").write_text("keep me", encoding="utf-8")

    result = runner.invoke(app, ["demo", "--dir", str(tmp_path)])

    assert result.exit_code == 2
    assert "isn't an empty folder" in " ".join(result.output.split())
    assert sorted(path.name for path in tmp_path.iterdir()) == ["notes.txt"]
