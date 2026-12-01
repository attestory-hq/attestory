"""A whole column or row narrowed to part of it must fail as range_narrowed.

``=SUM(GL!C:C)`` -> ``=SUM(GL!C2:C50)`` was an ordinary "Formula changed"
review item with PASS: _box() had no size for C:C or 2:2, so the narrowing
check gave up. Whole columns and rows now span the full sheet. A range
written differently but covering the same cells isn't narrowed.
"""

import io

import openpyxl
import pytest
from test_core_layout import _set_cache

from attestory.core import audit_files
from attestory.core.align import narrowed_ranges


def _book(total: str, value: float) -> bytes:
    workbook = openpyxl.Workbook()
    ledger = workbook.active
    ledger.title = "GL"
    ledger["C1"] = "Amount"
    for row in range(2, 61):
        ledger[f"C{row}"] = 1
    summary = workbook.create_sheet("Summary")
    summary["B1"] = total
    buffer = io.BytesIO()
    workbook.save(buffer)
    return _set_cache(buffer.getvalue(), 2, "B1", value)


def test_whole_column_narrowed_to_part_of_it_fails():
    report = audit_files(_book("=SUM(GL!C:C)", 59), _book("=SUM(GL!C2:C50)", 49))

    assert report.outcome == "FAIL"
    [finding] = [f for f in report.findings if f.location == "Summary!B1"]
    assert (finding.kind, finding.severity) == ("range_narrowed", "blocking")
    assert (finding.range, finding.narrowed_to) == ("GL!C:C", "GL!C2:C50")
    checks = {check.id: check.status for check in report.checks}
    assert checks["formula_inputs_kept"] == "failed"


def test_range_rewritten_without_losing_cells_is_an_ordinary_change():
    report = audit_files(_book("=SUM(GL!C:C)", 59), _book("=SUM(GL!C1:C1048576)", 59))

    assert report.outcome == "PASS"
    assert [f.kind for f in report.findings] == ["formula_changed"]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("SUM(GL!C:C)", "SUM(GL!C2:C50)", [("GL!C:C", "GL!C2:C50")]),
        ("SUM(C:C)", "SUM(C5)", [("C:C", "C5")]),
        ("SUM(C:D)", "SUM(C:C)", [("C:D", "C:C")]),
        ("SUM(2:2)", "SUM(A2:F2)", [("2:2", "A2:F2")]),
        ("SUM(2:4)", "SUM(3:4)", [("2:4", "3:4")]),
        # Not narrowed: the same cells, more cells, or a different sheet.
        ("SUM(C:C)", "SUM(C1:C1048576)", []),
        ("SUM(2:2)", "SUM(A2:XFD2)", []),
        ("SUM(B2:B3)", "SUM($B$2:$B$3)", []),
        ("SUM(C:C)", "SUM(C:D)", []),
        ("SUM(GL!C:C)", "SUM(AP!C2:C50)", []),
        ("SUM(C2:C50)", "SUM(C:C)", []),
    ],
)
def test_narrowed_ranges_with_whole_columns_and_rows(before, after, expected):
    assert narrowed_ranges(before, after) == expected
