"""Results for simple formulas saved without one are calculated (#75).

openpyxl, which most scripts and AI agents use, saves formulas without their
results. Attestory calculates the ones it can (+ - * / ^ %, SUM, MIN, MAX,
AVERAGE) so those workbooks can PASS; anything else stays INCOMPLETE.
"""

import io
from pathlib import Path

import openpyxl
from typer.testing import CliRunner

from attestory import compare_workbooks
from attestory.cli import app
from attestory.core import audit_files, read_workbook
from attestory.core.evaluate import calculate_missing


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
    # Unedited, none of them can hold a new error.
    report = audit_files(script_saved(cells), script_saved(cells))
    assert report.outcome == "PASS"
    untouched = next(f for f in report.findings if f.kind == "not_calculated_untouched")
    # Listed row by row, as they're stored.
    assert untouched.locations == [
        "Model!C1", "Model!D1", "Model!C2", "Model!D2", "Model!C3"
    ]
    # B2 changed: the formulas that use it, directly or not, may now be errors.
    report = audit_files(script_saved(cells), script_saved({**cells, "B2": 6}))
    assert report.outcome == "INCOMPLETE"
    not_calculated = next(f for f in report.findings if f.kind == "not_calculated")
    assert not_calculated.locations == ["Model!C1", "Model!C2", "Model!C3"]
    untouched = next(f for f in report.findings if f.kind == "not_calculated_untouched")
    assert untouched.locations == ["Model!D1", "Model!D2"]


def test_rules_use_calculated_results():
    passing = {"assertions": [{"location": "Model!B4", "equals": 412000}]}
    report = audit_files(script_saved(FORECAST), script_saved(FORECAST), passing)
    assert report.outcome == "PASS"
    failing = {"assertions": [{"location": "Model!B4", "max_value": 400000}]}
    report = audit_files(script_saved(FORECAST), script_saved(FORECAST), failing)
    assert report.outcome == "FAIL"


def test_compare_passes_script_saved_workbooks():
    report = compare_workbooks(script_saved(FORECAST), script_saved({**FORECAST, "B2": 260000}))
    assert report["outcome"] == "PASS"
    assert report["calculated_results"] == ["Model!B4"]
    assert not [f for f in report["findings"] if f["kind"] == "not_calculated"]


def test_reports_say_which_results_were_calculated(tmp_path: Path):
    (tmp_path / "before.xlsx").write_bytes(script_saved(FORECAST))
    (tmp_path / "after.xlsx").write_bytes(script_saved(FORECAST))
    receipt = tmp_path / "receipt.html"
    result = CliRunner().invoke(
        app,
        ["compare", str(tmp_path / "before.xlsx"), str(tmp_path / "after.xlsx"),
         "--html-report", str(receipt)],
    )
    assert result.exit_code == 0, result.output
    assert "Calculated: 1 formula result not saved in the file" in result.output
    html = receipt.read_text(encoding="utf-8")
    assert "Calculated by Attestory" in html
    assert "<li>Model!B4</li>" in html


def test_compare_ignores_uncalculated_formulas_the_edit_cannot_reach():
    # ROUND isn't calculated by Attestory, so C1 and C2 keep no result.
    cells = {**FORECAST, "A1": "Revenue", "C1": "=ROUND(B2,0)", "C2": "=ROUND(B3,0)"}
    # A label change reaches neither formula.
    report = compare_workbooks(script_saved(cells), script_saved({**cells, "A1": "Net revenue"}))
    assert report["outcome"] == "PASS"
    # B2 feeds C1, which may now hold an error; C2 still can't.
    report = compare_workbooks(
        script_saved(cells), script_saved({**cells, "A1": "Net revenue", "B2": 260000})
    )
    assert report["outcome"] == "INCOMPLETE"
    [missing] = [f for f in report["findings"] if f["kind"] == "not_calculated"]
    assert missing["locations"] == ["Model!C1"]


def test_uncalculated_formulas_count_only_where_the_edit_reaches():
    from openpyxl.workbook.defined_name import DefinedName

    cells = {
        "A1": "Revenue", "B1": 100, "B2": 200, "B3": 0.1,
        "C1": "=ROUND(B1,0)",  # uses B1
        "C2": "=C1*2",  # reaches B1 through C1
        "C3": "=MEDIAN(B2:B2)",  # uses only B2
        "C4": "=ROUND(SUM(B:B),0)",  # a whole column
        "C5": '=INDIRECT("B2")',  # inputs unknown: reached by any edit
        "C6": "=ROUND(Rate,2)",  # a defined name
        "C7": "=_xlfn.LET(_xlpm.r,B2,_xlpm.r*2)",  # uses only B2: r is the formula's own variable
    }

    def book(values, rate="$B$3"):
        workbook = openpyxl.load_workbook(io.BytesIO(script_saved(values)))
        workbook.defined_names["Rate"] = DefinedName("Rate", attr_text=f"Model!{rate}")
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    def reached(candidate):
        report = audit_files(book(cells), candidate)
        found = {f.kind: f.locations for f in report.findings}
        return report.outcome, [ref.split("!")[1] for ref in found.get("not_calculated", [])]

    assert reached(book(cells)) == ("PASS", [])
    assert reached(book({**cells, "A1": "Net revenue"})) == ("INCOMPLETE", ["C5"])
    assert reached(book({**cells, "B1": 120})) == ("INCOMPLETE", ["C1", "C2", "C4", "C5"])
    assert reached(book({**cells, "B2": 250})) == ("INCOMPLETE", ["C3", "C4", "C5", "C7"])
    # The redirected name fails on its own; C6 uses it, so it may now be an error.
    assert reached(book(cells, rate="$B$2")) == ("FAIL", ["C5", "C6"])
    # A changed formula is reached even when its inputs aren't.
    assert reached(book({**cells, "C3": "=MEDIAN(B2:B3)"})) == ("INCOMPLETE", ["C3", "C5"])


def _random_model(seed: int, *, large: bool = True) -> dict[str, object]:
    """Numbers (with -0.0 and fractions), text, logical values and blanks in
    A:D, and SUM/AVERAGE/MIN/MAX formulas over ranges of them in E:H,
    some reading other formulas, some growing like running totals."""
    import random

    rng = random.Random(seed)
    cells: dict[str, object] = {}
    for row in range(1, 41):
        for col in "ABCD":
            pick = rng.random()
            if pick < 0.6:
                numbers = [0.1, 0.2, 0.7, -0.0, 0.0, 3, -2.5, 1e-17, 1e17 if large else 1e9]
                cells[f"{col}{row}"] = rng.choice(numbers)
            elif pick < 0.7:
                cells[f"{col}{row}"] = "n/a"
            elif pick < 0.75:
                cells[f"{col}{row}"] = True
    for row in range(1, 41):
        for col in "EFGH":
            function = rng.choice(["SUM", "AVERAGE", "MIN", "MAX"])
            first = rng.randint(1, row)
            left, right = sorted(rng.sample("ABCDE" if col != "E" else "ABCD", 2))
            ranges = [f"${left}${first}:{right}{row}"]
            if rng.random() < 0.3:
                ranges.append(f"A{rng.randint(1, 40)}:B{rng.randint(1, 40)}")
            if rng.random() < 0.2:
                ranges.insert(0, str(rng.choice([1, -0.0, 0.3])))
            cells[f"{col}{row}"] = f"={function}({','.join(ranges)})"
    return cells


def test_running_totals_give_exactly_the_cell_by_cell_results(monkeypatch):
    from attestory.core import evaluate

    for seed in range(12):
        snapshot = read_workbook(script_saved(_random_model(seed)))
        fast, fast_locations = calculate_missing(snapshot)
        stale_fast = evaluate.stale_results(fast)
        with monkeypatch.context() as patch:
            # Without running totals: every range is read cell by cell.
            patch.setattr(evaluate._Evaluator, "area", lambda self, operand: None)
            slow, slow_locations = calculate_missing(snapshot)
            stale_slow = evaluate.stale_results(fast)
        assert fast_locations == slow_locations, seed
        assert fast_locations, seed
        for location in fast_locations:
            assert repr(fast.cells[location].value) == repr(slow.cells[location].value), (
                seed, location, snapshot.cells[location].formula,
            )
        assert stale_fast == stale_slow, seed
