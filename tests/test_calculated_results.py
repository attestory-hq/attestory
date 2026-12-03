"""Results for simple formulas saved without one are calculated (#75).

openpyxl, which most scripts and AI agents use, saves formulas without their
results. Attestory calculates the ones it can (+ - * / ^ %, SUM, MIN, MAX,
AVERAGE) so those workbooks can PASS; anything else stays INCOMPLETE.
"""

import io
from pathlib import Path

import openpyxl

from attestory.core import audit_files, read_workbook
from attestory.core.evaluate import calculate_missing
from attestory.engine import commit_file, init_workspace


def script_saved(cells: dict[str, object]) -> bytes:
    """A one-sheet workbook saved by openpyxl: formulas have no results."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Model"
    for ref, value in cells.items():
        sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


FORECAST = {"B2": 250000, "B3": 162000, "B4": "=SUM(B2:B3)"}
CHAIN = {
    "B1": 2,
    "B2": 100,
    "C1": "=B1*B2",
    "C2": "=C1+B2",
    "C3": "=C2*C1/1000",
    "C4": "=AVERAGE(C1:C2)",
    "C5": "=MAX(C1,C2)-MIN(C1:C2)",
    "C6": "=B1^3*5%",
}


def test_script_saved_simple_formulas_pass():
    report = audit_files(script_saved(FORECAST), script_saved({**FORECAST, "B2": 260000}))
    assert report.outcome == "PASS"
    assert report.calculated_results == ["Model!B4"]
    assert report.knock_on_changes == ["Model!B4"]


def test_typed_value_over_a_script_saved_formula_still_fails():
    report = audit_files(script_saved(FORECAST), script_saved({**FORECAST, "B4": 412000}))
    assert report.outcome == "FAIL"
    assert any(f.kind == "formula_replaced" for f in report.findings)


def test_results_that_depend_on_other_results_are_calculated():
    snapshot = read_workbook(script_saved(CHAIN))
    filled, locations = calculate_missing(snapshot)
    assert locations == [f"Model!C{row}" for row in range(1, 7)]
    values = {location: filled.cells[location].value for location in locations}
    assert values == {
        "Model!C1": 200,
        "Model!C2": 300,
        "Model!C3": 60,
        "Model!C4": 250,
        "Model!C5": 100,
        "Model!C6": 0.4,
    }
    # The snapshot as read from the file is unchanged.
    assert snapshot.cells["Model!C1"].uncalculated


def test_other_formulas_stay_without_a_result():
    cells = {
        "B1": 0,
        "B2": 5,
        "C1": "=ROUND(B2,0)",  # not a function Attestory calculates
        "C2": "=C1*2",  # depends on one it can't calculate
        "C3": "=B2/B1",  # division by zero: Excel shows #DIV/0!
        "D1": "=D2+1",  # circular
        "D2": "=D1+1",
        "E1": "=B2*3",
    }
    _, locations = calculate_missing(read_workbook(script_saved(cells)))
    assert locations == ["Model!E1"]
    report = audit_files(script_saved(cells), script_saved(cells))
    assert report.outcome == "INCOMPLETE"
    not_calculated = next(f for f in report.findings if f.kind == "not_calculated")
    # Listed row by row, as they're stored.
    assert not_calculated.locations == [
        "Model!C1", "Model!D1", "Model!C2", "Model!D2", "Model!C3"
    ]


def test_rules_use_calculated_results():
    passing = {"assertions": [{"location": "Model!B4", "equals": 412000}]}
    report = audit_files(script_saved(FORECAST), script_saved(FORECAST), passing)
    assert report.outcome == "PASS"
    failing = {"assertions": [{"location": "Model!B4", "max_value": 400000}]}
    report = audit_files(script_saved(FORECAST), script_saved(FORECAST), failing)
    assert report.outcome == "FAIL"


def test_cli_passes_script_saved_workbooks(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(script_saved(FORECAST))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(script_saved({**FORECAST, "B2": 260000}))
    record = commit_file(tmp_path, workbook)["record"]
    assert record["audit_status"] == "PASS"
    assert record["incomplete_findings"] == []
    assert record["stats"]["formula_cache_warnings"] == []
    assert record["stats"]["calculated_results"] == [
        {"location": "Model!B4", "formula": "=SUM(B2:B3)", "value": 422000}
    ]


def test_receipts_say_which_results_were_calculated(tmp_path: Path, monkeypatch):
    from typer.testing import CliRunner

    from attestory.cli import app, generate_report

    monkeypatch.chdir(tmp_path)
    init_workspace(tmp_path)
    (tmp_path / "Model.xlsx").write_bytes(script_saved(FORECAST))
    result = CliRunner().invoke(app, ["commit", "Model.xlsx"])
    assert "Calculated: 1 formula result not saved in the file" in result.output
    html = (tmp_path / generate_report(tmp_path, "Model.xlsx")["path"]).read_text()
    assert "Calculated by Attestory" in html
    assert "Model!B4: =SUM(B2:B3) = 412000" in html
