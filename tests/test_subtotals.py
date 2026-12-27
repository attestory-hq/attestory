"""Totals that count a subtotal and the cells it adds up (subtotal_counted_twice)."""

import io

import openpyxl
import pytest

from attestory.core import audit_files
from attestory.core.subtotals import double_counted, summed_ranges

# A block of costs with a subtotal, then more lines; B12 is the grand total.
COSTS = {
    "A2": "Rent", "B2": 100,
    "A3": "Salaries", "B3": 400,
    "A4": "Software", "B4": 50,
    "A5": "Operating costs", "B5": "=SUM(B2:B4)",
    "A6": "Interest", "B6": 30,
    "A7": "Tax", "B7": 70,
    "A8": "Financing costs", "B8": "=SUM(B6:B7)",
    "A10": "Total costs", "B10": "=B5+B8",
}


def workbook(cells: dict) -> bytes:
    """A one-sheet workbook saved by a script; Attestory calculates the SUMs."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Costs"
    for ref, value in cells.items():
        sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def doubled(report) -> list[tuple[str, str, list[str]]]:
    return [
        (f.kind, f.location, f.subtotal_locations)
        for f in report.findings
        if f.kind.endswith("subtotal_counted_twice")
    ]


@pytest.mark.parametrize(
    "total, subtotals",
    [
        # The whole block, lines and subtotals.
        ("=SUM(B2:B8)", ["Costs!B5", "Costs!B8"]),
        # A whole column, written outside it.
        ("=SUM(B:B)", ["Costs!B5", "Costs!B8"]),
        # Separate terms still include the subtotal and all of its lines.
        ("=B5+SUM(B2:B4)", ["Costs!B5"]),
        # Lines and one subtotal.
        ("=SUM(B2:B5)+B8", ["Costs!B5"]),
        # Financing lines and their subtotal, with an empty row.
        ("=SUM(B6:B9)", ["Costs!B8"]),
        ("=SUBTOTAL(9,B2:B8)", ["Costs!B5", "Costs!B8"]),
        # The subtotal B5 and part of its lines: B3 and B4 are counted twice.
        ("=SUM(B3:B5)", ["Costs!B5"]),
    ],
)
def test_a_new_total_over_subtotals_fails(total, subtotals):
    report = audit_files(workbook(COSTS), workbook({**COSTS, "D10": total}))
    if subtotals is None:
        assert doubled(report) == []
        return
    assert report.outcome == "FAIL"
    assert doubled(report) == [("subtotal_counted_twice", "Costs!D10", subtotals)]
    finding = next(f for f in report.findings if f.kind == "subtotal_counted_twice")
    assert finding.title == "Subtotal counted twice"
    listed = " and ".join(ref.split("!")[1] for ref in subtotals)
    plural = "s" if len(subtotals) > 1 else ""
    if total == "=B5+SUM(B2:B4)":
        assert "counts B2:B4 twice across separate terms" in finding.explanation
    else:
        assert f"includes the subtotal{plural} in {listed} as well as" in finding.explanation
    assert next(c for c in report.checks if c.id == "totals_count_once").status == "failed"


def test_a_total_changed_to_cover_its_subtotals_fails():
    report = audit_files(workbook(COSTS), workbook({**COSTS, "B10": "=SUM(B2:B8)"}))
    assert report.outcome == "FAIL"
    assert doubled(report) == [
        ("subtotal_counted_twice", "Costs!B10", ["Costs!B5", "Costs!B8"])
    ]


def test_a_subtotal_added_inside_an_existing_total_fails():
    # The total stays =SUM(B2:B8), but row 5 becomes a subtotal of rows 2-4.
    lines = {**COSTS, "B5": 0, "B8": 0, "B10": "=SUM(B2:B8)"}
    report = audit_files(workbook(lines), workbook({**lines, "B5": "=SUM(B2:B4)"}))
    assert report.outcome == "FAIL"
    assert doubled(report) == [("subtotal_counted_twice", "Costs!B10", ["Costs!B5"])]


def test_an_existing_double_count_is_information():
    original = {**COSTS, "B10": "=SUM(B2:B8)"}
    report = audit_files(workbook(original), workbook({**original, "B2": 120}))
    assert report.outcome == "PASS"
    assert doubled(report) == [
        ("existing_subtotal_counted_twice", "Costs!B10", ["Costs!B5", "Costs!B8"])
    ]
    assert report.findings[-1].title == "Subtotal already counted twice"


@pytest.mark.parametrize(
    "total",
    [
        "=B5+B8",  # only the subtotals
        "=SUM(B5,B8)",
        "=SUM(B2:B4)+SUM(B6:B7)",  # only the lines
        "=SUM(C2:C8)",  # another column
        "=AVERAGE(B2:B8)",  # not a sum
    ],
)
def test_totals_that_count_each_line_once_pass(total):
    report = audit_files(workbook(COSTS), workbook({**COSTS, "D10": total}))
    assert doubled(report) == []
    assert report.outcome == "PASS"


def added_twice_in(report) -> list[tuple[str, str, list[str], list[str] | None]]:
    return [
        (f.severity, f.location, f.references, f.subtotal_locations)
        for f in report.findings
        if f.kind == "cell_counted_twice"
    ]


@pytest.mark.parametrize(
    "total, references, subtotals",
    [
        ("=B2+B3+B4+B3", ["B3"], None),  # B3 twice
        ("=SUM(B6:B7,B7)", ["B7"], None),  # B7 in the range and again
        ("=B5+B3+B4", ["B3", "B4"], ["Costs!B5"]),  # B3 and B4 are in the subtotal B5 too
    ],
)
def test_an_edit_that_adds_a_cell_twice_fails(total, references, subtotals):
    report = audit_files(workbook(COSTS), workbook({**COSTS, "D10": total}))
    assert report.outcome == "FAIL"
    assert added_twice_in(report) == [("blocking", "Costs!D10", references, subtotals)]
    check = next(c for c in report.checks if c.id == "totals_count_once")
    assert (check.status, check.detail) == ("failed", "1 sum adds some cells twice.")


def test_a_sum_that_already_added_a_cell_twice_is_left_to_lint():
    original = {**COSTS, "D10": "=B2+B3+B4+B3"}
    report = audit_files(workbook(original), workbook({**original, "B2": 120}))
    assert added_twice_in(report) == []
    assert report.outcome == "PASS"


@pytest.mark.parametrize("total", ["=B2+B2", "=B5+B6", "=B9+B9+B2"])
def test_sums_that_dont_add_a_cell_twice_pass(total):
    # A cell doubled on its own is often meant; B9 is empty.
    report = audit_files(workbook(COSTS), workbook({**COSTS, "D10": total}))
    assert added_twice_in(report) == []
    assert report.outcome == "PASS"


def test_subtotal_over_subtotals_is_not_double_counting():
    # SUBTOTAL skips other SUBTOTAL results.
    cells = {
        **COSTS,
        "B5": "=SUBTOTAL(9,B2:B4)",
        "B8": "=SUBTOTAL(109,B6:B7)",
    }
    report = audit_files(workbook(cells), workbook({**cells, "B10": "=SUBTOTAL(9,B2:B8)"}))
    assert doubled(report) == []
    # SUM doesn't skip them.
    report = audit_files(workbook(cells), workbook({**cells, "B10": "=SUM(B2:B8)"}))
    assert doubled(report) == [
        ("subtotal_counted_twice", "Costs!B10", ["Costs!B5", "Costs!B8"])
    ]


def test_summed_ranges_reads_only_whole_range_arguments():
    assert [r[3] for r in summed_ranges("=SUM(B2:B9,C2:C9)+SUM(D1)", "S")] == [
        "B2:B9", "C2:C9", "D1"
    ]
    assert summed_ranges("=SUM(B2:B9*C2:C9)", "S") == []
    assert summed_ranges("=SUBTOTAL(1,B2:B9)", "S") == []  # an average
    assert summed_ranges("=SUM(IF(B2:B9>0,B2:B9))", "S") == []
    assert [r[1] for r in summed_ranges("=SUM('Q4 Plan'!B2:B9)", "S")] == ["Q4 PLAN"]


def test_other_sheets_and_large_ranges():
    formulas = {
        "Data!B2": "=SUM(B3:B4)",
        "Data!Z9": "=SUM(Z1:Z8)",
        "Summary!A1": "=SUM(Data!A1:BZ100)",  # wider than the column scan
        "Summary!A2": "=SUM(Data!B5:B9)",  # misses B2's lines
    }
    assert double_counted(formulas) == {
        "Summary!A1": [
            ("Data!A1:BZ100", "Data!B2", "Data!B3:B4", False),
            ("Data!A1:BZ100", "Data!Z9", "Data!Z1:Z8", False),
        ]
    }


def test_compare_fails_a_total_that_counts_subtotals_twice():
    from edit_check import check_edit, findings

    report = check_edit(workbook(COSTS), workbook({**COSTS, "B10": "=SUM(B2:B8)"}))
    assert report["outcome"] == "FAIL"
    doubled = findings(report, "subtotal_counted_twice")
    assert [(f["location"], f["severity"]) for f in doubled] == [("Costs!B10", "blocking")]


def test_many_subtotals_are_summarised_in_the_explanation():
    cells = {}
    for block in range(5):  # five blocks of two lines and a subtotal
        top = 2 + block * 3
        cells.update({f"B{top}": 1, f"B{top + 1}": 2, f"B{top + 2}": f"=SUM(B{top}:B{top + 1})"})
    report = audit_files(workbook(cells), workbook({**cells, "D1": "=SUM(B2:B16)"}))
    finding = next(f for f in report.findings if f.kind == "subtotal_counted_twice")
    assert len(finding.subtotal_locations) == 5
    assert "the subtotals in B4, B7, B10 and 2 more as well as" in finding.explanation


# The detector's own reproduction: B2:B4 = 10, 20, 30 and B5 = SUM(B2:B4).
BLOCK = {"B2": 10, "B3": 20, "B4": 30, "B5": "=SUM(B2:B4)"}


@pytest.mark.parametrize(
    "total, counted_twice",
    [
        ("=SUM(B2:B5)-B5", False),
        ("=SUM(B2:B5)-(B5)", False),  # 60, like the line above
        ("=SUM(B2:B5)-SUM(B5)", False),
        ("=ROUND(SUM(B2:B5)-B5,2)", False),
        ("=-(SUM(B2:B5)-B5)", False),
        ("=(SUM(B2:B5)-B5)/1000", False),
        ('=IF(A1="",SUM(B2:B5)-B5,0)', False),
        ("=SUM(B2:B5)", True),
        ("=SUM(B2:B5)-B2", True),
        ("=ROUND(SUM(B2:B5),2)", True),
        ("=SUM(B2:B5)-ABS(B5)", True),
        ("=SUM(B2:B5)-IF(A1,B5,0)", True),
        ("=(SUM(B2:B5)-B5)/C1", True),
    ],
)
def test_a_subtotal_taken_back_out(total, counted_twice):
    from attestory.core import read_workbook
    from attestory.core.lint import lint

    edited = workbook({**BLOCK, "D2": total})
    report = audit_files(workbook(BLOCK), edited)
    assert doubled(report) == ([("subtotal_counted_twice", "Costs!D2", ["Costs!B5"])] if counted_twice else [])
    linted = lint(read_workbook(edited), select=["ERR002"]).findings
    assert [f.location for f in linted] == (["Costs!D2"] if counted_twice else [])


def test_split_subtotal_across_a_row_in_compare():
    cells = {"B2": 100, "C2": 250, "D2": 300, "E2": 400, "F2": "=SUM(D2:E2,B2:C2)"}
    before = workbook(cells)
    report = audit_files(before, workbook({**cells, "G2": "=SUM(B2:F2)"}))
    assert doubled(report) == [("subtotal_counted_twice", "Costs!G2", ["Costs!F2"])]
    assert not doubled(audit_files(before, workbook({**cells, "G2": "=SUM(B2:F2)*0.5"})))


def test_split_subtotal_uses_range_boundaries_for_large_spans():
    formulas = {"Sales!B1000001": "=SUM(B1:B500000,B500001:B1000000)", "Sales!E2": "=SUM(B1:B1000001)"}
    assert list(double_counted(formulas)) == ["Sales!E2"]


def test_compare_half_of_two_blocks():
    assert not doubled(audit_files(workbook(COSTS), workbook({**COSTS, "B10": "=SUM(B2:B8)/2"})))
