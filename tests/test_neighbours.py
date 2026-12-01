"""New and changed formulas are checked against their neighbours.

A DCF given a new 2031 column whose revenue reads =G3*(1+0.08), where every
cell to its left reads =F3*(1+Inputs!$B$3), passed: a new formula was only
an information finding, so the slip survived every later version.
"""

import io
from pathlib import Path

import openpyxl
from test_core_layout import _set_cache

from attestory.core import audit_files
from attestory.engine import commit_file, init_workspace

INPUTS = {
    "A2": "Base revenue", "B2": 1000,
    "A3": "Growth", "B3": 0.08, "C3": 0.08,
    "A4": "Cost ratio", "B4": 0.6,
}


def _dcf(columns: str, overrides: dict | None = None, *, totals: bool = False) -> bytes:
    """Years in row 2, revenue in row 3 growing from Inputs, costs in row 4."""
    cells = {"A2": "Year", "A3": "Revenue", "A4": "Costs"}
    cache = {}
    revenue = 1000 * 1.08
    for index, col in enumerate(columns):
        cells[f"{col}2"] = 2026 + index
        if index == 0:
            cells[f"{col}3"] = "=Inputs!$B$2*(1+Inputs!$B$3)"
        else:
            cells[f"{col}3"] = f"={columns[index - 1]}3*(1+Inputs!$B$3)"
            revenue *= 1.08
        cells[f"{col}4"] = f"={col}3*Inputs!$B$4"
        cache[f"{col}3"], cache[f"{col}4"] = revenue, revenue * 0.6
        if totals:
            cells["A5"] = "Total"
            cells[f"{col}5"] = f"=SUM({col}3:{col}4)"
            cache[f"{col}5"] = revenue * 1.6
    cells.update(overrides or {})
    workbook = openpyxl.Workbook()
    workbook.active.title = "Inputs"
    for ref, value in INPUTS.items():
        workbook["Inputs"][ref] = value
    model = workbook.create_sheet("Model")
    for ref, value in cells.items():
        model[ref] = value
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for ref, value in cache.items():
        if isinstance(cells.get(ref), str) and cells[ref].startswith("="):
            data = _set_cache(data, 2, ref, value)
    return data


BASE = _dcf("CDEFG")


def _neighbours(report):
    return [f for f in report.findings if f.kind == "inconsistent_with_neighbours"]


def test_new_column_with_a_typed_growth_rate_fails():
    report = audit_files(BASE, _dcf("CDEFGH", {"H3": "=G3*(1+0.08)"}))

    assert report.outcome == "FAIL"
    [finding] = _neighbours(report)
    assert (finding.location, finding.severity) == ("Model!H3", "blocking")
    assert (finding.range, finding.expected) == ("F3:G3", "=G3*(1+Inputs!$B$3)")
    assert (finding.references, finding.constants) == (["Inputs!$B$3"], ["0.08"])
    assert finding.title == "Formula differs from its neighbours"
    assert "=G3*(1+0.08)" in finding.explanation
    checks = {check.id: check.status for check in report.checks}
    assert checks["formula_inputs_kept"] == "failed"


def test_new_column_built_consistently_passes():
    report = audit_files(BASE, _dcf("CDEFGH"))

    assert report.outcome == "PASS"
    assert not _neighbours(report)


def test_first_year_formula_is_not_flagged():
    # C3 starts the series from the base input; nothing before it in its row
    # or column is a formula, so there's no pattern to break.
    changed = audit_files(BASE, _dcf("CDEFG", {"C3": "=Inputs!$B$2*(1+Inputs!$C$3)"}))
    assert changed.outcome == "PASS"
    assert not _neighbours(changed)
    # A whole new line: its first cell differs from the rest, legitimately.
    line = {"A6": "Revenue 2", "C6": "=Inputs!$B$2*(1+Inputs!$B$3)"}
    line.update({f"{col}6": f"={prev}6*(1+Inputs!$B$3)" for prev, col in zip("CDEF", "DEFG")})
    added = audit_files(BASE, _dcf("CDEFG", line))
    assert not _neighbours(added)


def test_new_total_row_is_not_flagged():
    report = audit_files(BASE, _dcf("CDEFG", totals=True))

    assert report.outcome == "PASS"
    assert not _neighbours(report)


def test_different_input_cell_is_a_review_not_a_failure():
    report = audit_files(BASE, _dcf("CDEFGH", {"H3": "=G3*(1+Inputs!$C$3)"}))

    assert report.outcome == "PASS"
    [finding] = _neighbours(report)
    assert (finding.location, finding.severity) == ("Model!H3", "review")
    assert finding.references is None


def test_input_column_that_moves_with_the_year_is_consistent():
    # Each year reads its own growth rate: relative references are one pattern.
    cells = {f"{col}3": f"={prev}3*(1+Inputs!{col}$3)" for prev, col in zip("CDEFG", "DEFGH")}
    report = audit_files(_dcf("CDEFG", {k: v for k, v in cells.items() if k != "H3"}), _dcf("CDEFGH", cells))

    assert not _neighbours(report)


def test_neighbours_that_disagree_are_not_a_pattern():
    # F3 and G3 differ from each other, so H3 has no pattern to break.
    overrides = {"G3": "=F3*(1+Inputs!$C$3)"}
    report = audit_files(_dcf("CDEFG", overrides), _dcf("CDEFGH", {**overrides, "H3": "=G3*(1+0.08)"}))

    assert not _neighbours(report)


def test_inconsistency_already_in_the_original_is_not_reported_again():
    # G3 already read another input cell than its row; the edit changes how
    # it refers to that cell, and it is still out of line the same way.
    before = _dcf("CDEFG", {"G3": "=F3*(1+Inputs!$C$3)"})
    after = _dcf("CDEFG", {"G3": "=F3*(1+Inputs!C$3)"})

    report = audit_files(before, after)

    assert report.outcome == "PASS"
    assert not _neighbours(report)
    assert [f.kind for f in report.findings if f.severity != "info"] == ["formula_changed"]


def test_column_pattern_is_checked_too():
    rows = {"A1": "Qty", "B1": "Price", "C1": "Total"}
    for row in range(2, 7):
        rows.update({f"A{row}": row, f"B{row}": 10, f"C{row}": f"=A{row}*B{row}"})

    def book(cells):
        workbook = openpyxl.Workbook()
        for ref, value in cells.items():
            workbook.active[ref] = value
        buffer = io.BytesIO()
        workbook.save(buffer)
        data = buffer.getvalue()
        for row in range(2, 8):
            if f"C{row}" in cells:
                data = _set_cache(data, 1, f"C{row}", row * 10)
        return data

    report = audit_files(book(rows), book({**rows, "A7": 7, "B7": 10, "C7": "=A7*10"}))

    assert report.outcome == "FAIL"
    [finding] = _neighbours(report)
    assert (finding.location, finding.range, finding.severity) == ("Sheet!C7", "C5:C6", "blocking")


def test_engine_fails_a_typed_number_in_a_new_column(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "DCF.xlsx"
    workbook.write_bytes(BASE)
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_dcf("CDEFGH", {"H3": "=G3*(1+0.08)"}))

    result = commit_file(tmp_path, workbook)

    assert result["record"]["audit_status"] == "FAIL"
    [item] = result["diff"]["formulas_inconsistent"]
    assert (item["location"], item["blocking"], item["neighbours"]) == ("Model!H3", True, "F3:G3")
    assert ("inconsistent_with_neighbours", "Model!H3") in {
        (v["rule"], v["location"]) for v in result["record"]["rule_violations"]
    }
