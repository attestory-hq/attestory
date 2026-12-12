"""Formulas that quietly calculate from different cells must fail.

Three misses from manual testing of 0.4.0:
- openpyxl's insert_rows moves cells but leaves formula text unchanged, so
  every formula below the new row points at the wrong row; this passed.
- A SUM narrowed to drop a month, and a total with +5000 added, passed with
  "no finding reached the failure threshold".
- Renaming a sheet listed every cell on it as changed (and its formulas as
  deleted) instead of one rename.
"""


import io

import openpyxl
import pytest
from edit_check import check_edit, findings, problems
from test_core_layout import _book

from attestory.core import audit_files

MONTHS = {f"A{row}": f"Month {row - 1}" for row in range(2, 14)}
AMOUNTS = {f"B{row}": 1000 + row for row in range(2, 14)}
PNL = {
    **MONTHS,
    **AMOUNTS,
    "A14": "Total", "B14": "=SUM(B2:B13)",
    "A15": "Tax", "B15": "=B14*0.3",
    "A16": "After tax", "B16": "=B14-B15",
}
TOTAL = sum(AMOUNTS.values())


def _results(total: float, at: int = 14) -> dict:
    """Saved results of the total, tax and after-tax rows, starting at row ``at``."""
    return {f"B{at}": total, f"B{at + 1}": total * 0.3, f"B{at + 2}": total - total * 0.3}


PNL_CACHE = _results(TOTAL)


def _kinds(report):
    return {f.kind for f in report.findings}


def _openpyxl_insert_row(cells: dict, at: int) -> dict:
    """What openpyxl's insert_rows does: move cells down, keep formula text."""
    moved = {}
    for ref, value in cells.items():
        column, row = ref[0], int(ref[1:])
        moved[f"{column}{row + 1 if row >= at else row}"] = value
    return moved


def test_rows_inserted_without_adjusting_formulas_fail():
    after = _openpyxl_insert_row(PNL, 5)
    after.update({"A5": "Extra", "B5": 500})
    # As recalculated: the total now skips the last month and includes the
    # new row; tax and after-tax read the last month instead of the total.
    total = sum(v for k, v in after.items() if k[0] == "B" and 2 <= int(k[1:]) <= 13)
    last_month = after["B14"]
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book(
            {"P": after},
            {"P": {"B15": total, "B16": last_month * 0.3, "B17": last_month - total}},
        ),
    )

    assert report.outcome == "FAIL"
    stale = [f for f in report.findings if f.kind == "references_not_updated"]
    assert [f.location for f in stale] == ["P!B15", "P!B16", "P!B17"]
    assert all(f.severity == "blocking" for f in stale)
    after_tax = stale[-1]
    assert after_tax.moved_from == "P!B16"
    assert after_tax.expected == "=B15-B16"
    assert "still has the formula =B14-B15" in after_tax.explanation
    assert "Excel would have changed it to =B15-B16" in after_tax.explanation
    assert "changed from =B14-B15 to =B14-B15" not in after_tax.explanation
    assert "formula_changed" not in _kinds(report)
    check = next(c for c in report.checks if c.id == "formula_inputs_kept")
    assert check.status == "failed"
    assert check.detail == "3 changes make formulas calculate from different cells or typed values."
    assert "result_out_of_date" not in _kinds(report)


def test_rows_inserted_in_excel_still_pass():
    after = _openpyxl_insert_row(PNL, 5)
    after.update({"A5": "Extra", "B5": 500})
    after.update({"B15": "=SUM(B2:B14)", "B16": "=B15*0.3", "B17": "=B15-B16"})
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book({"P": after}, {"P": _results(TOTAL + 500, at=15)}),
    )

    assert report.outcome == "PASS"
    assert not {"references_not_updated", "formula_changed"} & _kinds(report)


@pytest.mark.parametrize(
    ("formula", "narrowed_to", "total"),
    [
        ("=SUM(B2:B12)", "B2:B12", TOTAL - AMOUNTS["B13"]),
        ("=SUM(B3:B13)", "B3:B13", TOTAL - AMOUNTS["B2"]),
        ("=SUM(B2)", "B2", AMOUNTS["B2"]),
    ],
)
def test_narrowed_range_fails(formula, narrowed_to, total):
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book({"P": {**PNL, "B14": formula}}, {"P": _results(total)}),
    )

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.kind == "range_narrowed"]
    assert finding.location == "P!B14"
    assert (finding.range, finding.narrowed_to) == ("B2:B13", narrowed_to)
    assert "No problems found" not in report.headline


@pytest.mark.parametrize(
    ("formula", "total"),
    [("=SUM(B1:B13)", TOTAL), ("=AVERAGE(B2:B13)", TOTAL / 12)],
)
def test_other_range_edits_stay_reviews(formula, total):
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book({"P": {**PNL, "B14": formula}}, {"P": _results(total)}),
    )

    assert report.outcome == "PASS"
    assert "range_narrowed" not in _kinds(report)
    assert report.headline.startswith("No finding reached the failure threshold; 1 formula change")


def test_a_total_moved_onto_empty_cells_fails():
    """The total now adds up an empty column: it reads 0 though no amount changed."""
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book({"P": {**PNL, "B14": "=SUM(C2:C13)"}}, {"P": _results(0)}),
    )

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.kind == "reads_empty_cells"]
    assert (finding.references, finding.instead_of) == (["C2:C13"], ["B2:B13"])


def test_added_constant_fails():
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book({"P": {**PNL, "B14": "=SUM(B2:B13)+5000"}}, {"P": _results(TOTAL + 5000)}),
    )

    assert report.outcome == "FAIL"
    assert "constant_added" in _kinds(report)
    assert "No problems found" not in report.headline


def test_renamed_sheet_is_one_finding():
    summary = {"A1": "After tax", "B1": "=PnL!B16"}
    report = audit_files(
        _book(
            {"P": PNL, "Summary": {**summary, "B1": "=P!B16"}},
            {"P": PNL_CACHE, "Summary": {"B1": PNL_CACHE["B16"]}},
        ),
        _book(
            {"PnL": PNL, "Summary": summary},
            {"PnL": PNL_CACHE, "Summary": {"B1": PNL_CACHE["B16"]}},
        ),
    )

    assert report.outcome == "PASS"
    [finding] = report.findings
    assert (finding.kind, finding.location, finding.moved_from) == ("sheet_renamed", "PnL", "P")
    assert finding.explanation.startswith("The P sheet was renamed to PnL.")


def test_renamed_sheet_still_reports_real_changes_on_it():
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book(
            {"PnL": {**PNL, "B2": 9999}},
            {"PnL": _results(TOTAL - AMOUNTS["B2"] + 9999)},
        ),
    )

    assert {(f.kind, f.location) for f in report.findings} == {
        ("sheet_renamed", "PnL"),
        *(("value_changed", f"PnL!B{row}") for row in (2, 14, 15, 16)),
    }


def test_renamed_sheet_with_references_left_on_the_old_name_fails():
    report = audit_files(
        _book({"P": PNL, "Summary": {"B1": "=P!B16"}}, {"P": PNL_CACHE}),
        _book({"PnL": PNL, "Summary": {"B1": "=P!B16"}}, {"PnL": PNL_CACHE}),
    )

    assert report.outcome == "FAIL"
    [stale] = [f for f in report.findings if f.kind == "references_not_updated"]
    assert (stale.location, stale.expected) == ("Summary!B1", "=PnL!B16")


def test_a_different_sheet_is_not_a_rename():
    report = audit_files(
        _book({"P": PNL}, {"P": PNL_CACHE}),
        _book({"Notes": {"A1": "Nothing here"}}),
    )

    assert "sheet_renamed" not in _kinds(report)
    assert report.outcome == "FAIL"


def _edit_report(edit) -> dict:
    return check_edit(_book({"P": PNL}, {"P": PNL_CACHE}), edit())


def test_compare_fails_rows_inserted_without_adjusting_formulas():
    def edit():
        after = _openpyxl_insert_row(PNL, 5)
        after.update({"A5": "Extra", "B5": 500})
        return _book({"P": after}, {"P": {"B15": 12000, "B16": 300, "B17": -11700}})

    report = _edit_report(edit)

    assert report["outcome"] == "FAIL"
    stale = findings(report, "references_not_updated")
    assert {f["location"] for f in stale} == {"P!B15", "P!B16", "P!B17"}
    assert ("references_not_updated", "P!B17") in problems(report)


@pytest.mark.parametrize(
    ("formula", "rule"),
    [("=SUM(B2:B12)", "range_narrowed"), ("=SUM(B2:B13)+5000", "constant_added")],
)
def test_compare_fails_narrowed_ranges_and_added_constants(formula, rule):
    report = _edit_report(lambda: _book({"P": {**PNL, "B14": formula}}, {"P": PNL_CACHE}))

    assert report["outcome"] == "FAIL"
    assert (rule, "P!B14") in problems(report)


def test_compare_reports_a_renamed_sheet_once():
    report = _edit_report(lambda: _book({"PnL": PNL}, {"PnL": PNL_CACHE}))

    assert report["outcome"] == "PASS"
    assert [(f["kind"], f["location"]) for f in report["findings"]] == [("sheet_renamed", "PnL")]


def test_openpyxl_sheet_rename_is_one_rename_finding():
    original = _book({"P": PNL}, {"P": PNL_CACHE})
    book = openpyxl.load_workbook(io.BytesIO(original))
    book["P"].title = "PnL"
    buffer = io.BytesIO()
    book.save(buffer)

    report = check_edit(original, buffer.getvalue())

    # openpyxl drops cached results, so the outcome is INCOMPLETE, but no
    # cell is reported as changed or removed.
    kinds = {f["kind"] for f in report["findings"]}
    assert "sheet_renamed" in kinds
    assert not kinds & {"value_changed", "formula_deleted", "formula_removed"}
