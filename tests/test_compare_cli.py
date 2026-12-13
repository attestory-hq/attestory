"""attestory compare: outcomes, exit codes, options and bad inputs."""

import json
from pathlib import Path

import openpyxl
import pytest
import yaml
from test_calculated_results import script_saved
from typer.testing import CliRunner

from attestory.cli import app

runner = CliRunner()
DEMO_FILES = (
    "Sales.xlsx", "Sales_fixed.xlsx", "Sales_report.html", "Sales_fixed_report.html",
    "Q4_Forecast_before.xlsx", "Q4_Forecast_after.xlsx", "Q4_Forecast_report.html",
)


def _forecast(path: Path, total: object = "=SUM(B2:B3)", b2: object = 250000) -> Path:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = b2
    sheet["B3"] = 162000
    sheet["B4"] = total
    book.save(path)
    return path


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    return {
        "before": _forecast(tmp_path / "before.xlsx"),
        "edited": _forecast(tmp_path / "edited.xlsx", b2=260000),
        "hardcoded": _forecast(tmp_path / "hardcoded.xlsx", total=412000),
    }


def _run(*args) -> tuple[int, str]:
    result = runner.invoke(app, ["compare", *map(str, args)])
    return result.exit_code, " ".join(result.output.split())


def test_pass(files):
    code, output = _run(files["before"], files["edited"])
    assert code == 0
    assert output.startswith(f"PASS {files['edited']} (compared with {files['before']})")
    assert "No finding reached the failure threshold" in output


def test_fail(files):
    code, output = _run(files["before"], files["hardcoded"])
    assert code == 1
    assert output.startswith("FAIL")
    assert "Revenue!B4 Formula replaced by a typed value" in output
    assert "What to do:" in output


def test_incomplete(tmp_path: Path):
    # ROUND isn't calculated by Attestory, and the edit reaches it.
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    before.write_bytes(script_saved({"B2": 1, "C2": "=ROUND(B2,0)"}))
    after.write_bytes(script_saved({"B2": 2, "C2": "=ROUND(B2,0)"}))
    code, output = _run(before, after)
    assert code == 3
    assert output.startswith("INCOMPLETE")
    assert "Formulas without calculated results" in output or "no result" in output
    assert "LibreOffice Calc" in " ".join(output.split())


def test_json(files):
    code, output = _run(files["before"], files["hardcoded"], "--json")
    data = json.loads(output)
    assert code == 1
    assert data["format_version"] == 1
    assert data["outcome"] == "FAIL" and data["passed"] is False
    assert data["before"] == str(files["before"]) and data["after"] == str(files["hardcoded"])
    assert [(f["kind"], f["location"]) for f in data["findings"] if f["severity"] == "blocking"] == [
        ("formula_replaced", "Revenue!B4")
    ]


def test_html_report(files, tmp_path: Path):
    report = tmp_path / "reports" / "edit.html"
    code, output = _run(files["before"], files["hardcoded"], "--html-report", report)
    assert code == 1
    assert f"Report: {report}" in output
    html = report.read_text(encoding="utf-8")
    assert html.lower().startswith("<!doctype html>")
    assert "Formula replaced by a typed value" in html
    assert "hardcoded.xlsx" in html and "before.xlsx" in html
    # Standalone: nothing loaded from elsewhere.
    assert "<script src=" not in html and '<link rel="stylesheet"' not in html


def test_html_report_rows_are_capped(tmp_path: Path, monkeypatch):
    from attestory.core import receipt

    monkeypatch.setattr(receipt, "_LIMIT", 5)

    def workbook(path: Path, value: int) -> Path:
        book = openpyxl.Workbook()
        book.active.title = "Data"
        for row in range(1, 9):
            book.active[f"A{row}"] = value + row
        book.save(path)
        return path

    report = tmp_path / "receipt.html"
    _run(workbook(tmp_path / "a.xlsx", 1), workbook(tmp_path / "b.xlsx", 100),
         "--html-report", report)
    html = report.read_text(encoding="utf-8")
    assert html.count("<b>Value changed</b>") == 5
    assert "Other changes (8)" in html and "And 3 more." in html


def test_html_report_that_cant_be_written(files, tmp_path: Path):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    code, output = _run(files["before"], files["edited"], "--html-report", blocker / "r.html")
    assert code == 2
    assert "couldn't write the HTML report" in output


def test_rules(files, tmp_path: Path):
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump({
            "must_be_formula": ["Revenue!B4"],
            "assertions": [{"location": "Revenue!B2", "max_value": 255000}],
        }),
        encoding="utf-8",
    )
    code, output = _run(files["before"], files["edited"], "--rules", rules, "--json")
    data = json.loads(output)
    assert code == 1
    assert [(f["kind"], f["location"]) for f in data["findings"] if f["kind"] == "rule_failed"] == [
        ("rule_failed", "Revenue!B2")
    ]
    code, output = _run(files["before"], files["before"], "--rules", rules)
    assert code == 0


def test_change_list(files, tmp_path: Path):
    requests = tmp_path / "requests.yaml"
    requests.write_text(
        yaml.safe_dump({
            "version": 1,
            "requests": [{"id": 1, "request": "Raise Enterprise to 260,000",
                          "covers": "Revenue!B2",
                          "checks": [{"check": "equals", "check_cell": "Revenue!B2",
                                      "expected": 260000}]}],
        }),
        encoding="utf-8",
    )
    code, output = _run(files["before"], files["edited"], "--change-list", requests, "--json")
    data = json.loads(output)
    assert code == 0
    assert data["change_list"]["source"] == "provided"
    assert data["change_list"]["summary"] == "1 of 1 request done."


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda folder: folder / "missing.xlsx", "file not found"),
        (lambda folder: folder, "isn't a file"),
        (lambda folder: _forecast(folder / "model.xls"), "isn't an Excel workbook (.xlsx or .xlsm)"),
        (lambda folder: _write(folder / "notes.csv", b"a,b\n"), "isn't an Excel workbook"),
        (lambda folder: _write(folder / "broken.xlsx", b"not a zip file"), "couldn't read the workbook"),
        (lambda folder: _write(folder / "empty.xlsm", b""), "couldn't read the workbook"),
    ],
)
def test_bad_inputs(files, tmp_path: Path, make, message):
    folder = tmp_path / "bad"
    folder.mkdir()
    bad = make(folder)
    for args in ((bad, files["edited"]), (files["before"], bad)):
        code, output = _run(*args)
        assert code == 2, output
        assert message in output
        assert "Traceback" not in output
        code, output = _run(*args, "--json")
        assert code == 2
        assert message in json.loads(output)["error"]


def test_bad_rules_and_change_list_files(files, tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("- a list\n", encoding="utf-8")
    for option in ("--rules", "--change-list"):
        code, output = _run(files["before"], files["edited"], option, bad)
        assert code == 2
        assert "must be a YAML mapping" in output
        code, output = _run(files["before"], files["edited"], option, tmp_path / "none.yaml")
        assert code == 2
        assert "not found" in output


def _write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_compare_and_demo_never_create_an_attestory_folder(files, tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rules = tmp_path / "rules.yaml"
    rules.write_text("must_be_formula: [Revenue!B4]\n", encoding="utf-8")
    before = set(tmp_path.rglob("*"))

    _run(files["before"], files["hardcoded"])
    _run(files["before"], files["hardcoded"], "--json", "--rules", rules)
    assert set(tmp_path.rglob("*")) == before

    _run(files["before"], files["hardcoded"], "--html-report", tmp_path / "out" / "r.html")
    runner.invoke(app, ["demo", "--dir", str(tmp_path / "demo")])
    runner.invoke(app, ["demo"])  # the default folder, in the current directory
    created = set(tmp_path.rglob("*")) - before
    assert {path.relative_to(tmp_path).as_posix() for path in created} == {
        "out", "out/r.html",
        *(f"{folder}/{name}" for folder in ("demo", "attestory-demo") for name in DEMO_FILES),
        "demo", "attestory-demo",
    }
    assert not list(tmp_path.rglob(".attestory*"))


def test_calculation_limits_in_cli_json_and_html(files, tmp_path):
    report = tmp_path / "comparison.html"
    code, output = _run(files["before"], files["edited"], "--html-report", report)
    assert code == 0 and "No full workbook recalculation" in output
    assert "full workbook recalculation" in report.read_text(encoding="utf8")
    _, raw = _run(files["before"], files["edited"], "--json")
    data = json.loads(raw)
    assert data["calculated_results"] == ["Revenue!B4"]
    assert any("full workbook recalculation" in s for s in data["not_inspected"])
    assert next(c for c in data["checks"] if c["id"] == "results_current")["label"].endswith(
        "supported simple formulas"
    )


def test_lint_discloses_missing_results_even_when_calc001_is_off(files):
    args = ["lint", str(files["edited"]), "--ignore", "CALC001"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    assert "without recalculating" in " ".join(result.output.split())
    entry = json.loads(runner.invoke(app, [*args, "--json"]).output)["results"][0]
    assert entry["coverage"]["formulas_without_saved_result"] == 1
    assert any("formula recalculation" in s for s in entry["not_inspected"])


def test_no_calculation_warning_for_values_only(files):
    result = runner.invoke(app, ["lint", str(files["hardcoded"])])
    assert "without recalculating" not in result.output
    _, raw = _run(files["before"], files["hardcoded"], "--json")
    assert not any("full workbook recalculation" in s for s in json.loads(raw)["not_inspected"])
