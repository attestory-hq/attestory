"""Inserted and deleted rows/columns must not look like hardcodes.

The Excel diff compares cells by address. Before alignment, inserting a row
above a total moved the total down one row, so its old address held a typed
number and the audit failed with a hardcode override that didn't exist.
"""

from pathlib import Path

import openpyxl
import pytest

from attestory import compare_workbooks
from attestory.core.align import AxisMap, SheetAlignment, translate_formula

BASE = {
    "Revenue": {
        "A1": "Region",
        "B1": "Amount",
        "A2": "North",
        "B2": 200000,
        "A3": "South",
        "B3": 212000,
        "A4": "Total",
        "B4": "=SUM(B2:B3)",
    },
    "Summary": {"A1": "Revenue x2", "B1": "=Revenue!B4*2"},
}


def _save(path: Path, sheets: dict) -> Path:
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, cells in sheets.items():
        sheet = workbook.create_sheet(name)
        for cell, value in cells.items():
            sheet[cell] = value
    workbook.save(path)
    return path


def _with_east_row(total: object = "=SUM(B2:B4)", summary: str = "=Revenue!B5*2") -> dict:
    """What Excel saves after inserting row 4 and typing East's revenue."""
    revenue = {k: v for k, v in BASE["Revenue"].items() if k[1] != "4"}
    revenue.update({"A4": "East", "B4": 50000, "A5": "Total", "B5": total})
    return {"Revenue": revenue, "Summary": {"A1": "Revenue x2", "B1": summary}}


# Finding kinds by what they describe.
FORMULA_CHANGES = {
    "formula_changed", "formula_added", "constant_added", "range_narrowed",
    "reference_replaced", "limit_added",
}
LAYOUT = {"rows_inserted", "rows_deleted", "columns_inserted", "columns_deleted", "sheet_renamed"}
VALUE_CHANGES = {"value_changed", "number_stored_as_text", "formula_deleted"}


def _audit(tmp_path: Path, before: dict, after: dict, **options) -> dict:
    original = _save(tmp_path / "before.xlsx", before).read_bytes()
    edited = _save(tmp_path / "Model.xlsx", after).read_bytes()
    return compare_workbooks(original, edited, filename="Model.xlsx", **options)


def _findings(report: dict, kinds: str | set[str]) -> list[dict]:
    kinds = {kinds} if isinstance(kinds, str) else kinds
    return [finding for finding in report["findings"] if finding["kind"] in kinds]


def test_inserted_row_above_a_total_is_not_a_hardcode(tmp_path: Path):
    report = _audit(tmp_path, BASE, _with_east_row())

    assert report["outcome"] != "FAIL"
    assert not _findings(report, "formula_replaced")
    [formula_change] = _findings(report, FORMULA_CHANGES)
    assert formula_change["location"] == "Revenue!B5"
    assert formula_change["moved_from"] == "Revenue!B4"
    assert formula_change["after"]["formula"] == "=SUM(B2:B4)"
    # Summary!B1 followed the total from B4 to B5, as Excel does: its formula
    # is unchanged, and only its calculated value moved with the new row.
    assert all(
        f["location"] != "Summary!B1"
        for f in report["findings"]
        if f["kind"] not in VALUE_CHANGES | {"not_calculated"}
    )
    [layout] = _findings(report, LAYOUT)
    assert layout["location"] == "Revenue!4:4"
    assert layout["kind"] == "rows_inserted"
    assert {f["location"] for f in _findings(report, VALUE_CHANGES)} == {
        "Revenue!A4",
        "Revenue!B4",
        "Summary!B1",  # calculated result, now that results are filled in (#75)
    }


def test_hardcoded_total_after_an_inserted_row_still_fails_at_the_right_cell(
    tmp_path: Path,
):
    report = _audit(tmp_path, BASE, _with_east_row(total=462000))

    assert report["outcome"] == "FAIL"
    [hardcode] = _findings(report, "formula_replaced")
    assert hardcode["location"] == "Revenue!B5"
    assert hardcode["moved_from"] == "Revenue!B4"
    assert hardcode["before"]["formula"] == "=SUM(B2:B3)"


@pytest.mark.parametrize(
    ("moved_to", "layout_location", "layout_kind"),
    [(4, "Model!3:3", "rows_inserted"), (2, "Model!2:2", "rows_deleted")],
)
def test_formula_moves_with_an_excel_row_change(
    tmp_path: Path, moved_to: int, layout_location: str, layout_kind: str
):
    before = {
        "Inputs": {"B3": 0.15},
        "Model": {"D3": 100, "E3": "=D3*(1+Inputs!$B$3)"},
    }
    after = {
        "Inputs": {"B3": 0.15},
        "Model": {
            f"D{moved_to}": 100,
            f"E{moved_to}": f"=D{moved_to}*(1+Inputs!$B$3)",
        },
    }

    report = _audit(tmp_path, before, after)

    assert report["outcome"] != "FAIL"
    assert not _findings(report, {"formula_removed", "formula_replaced"})
    assert [(f["location"], f["kind"]) for f in _findings(report, LAYOUT)] == [
        (layout_location, layout_kind)
    ]


def test_expanded_total_formula_moves_after_inserted_detail_line(tmp_path: Path):
    before = {
        "Plan": {
            "A1": "Month",
            "D1": "Amount",
            **{f"D{row}": 1000 for row in range(2, 14)},
            "A14": "Total",
            "D14": "=SUM(D2:D13)",
        }
    }
    after = {
        "Plan": {
            "A1": "Month",
            "D1": "Amount",
            **{f"D{row}": 500 if row == 5 else 1000 for row in range(2, 15)},
            "A5": "New line",
            "A15": "Total",
            "D15": "=SUM(D2:D14)",
        }
    }

    report = _audit(tmp_path, before, after)

    assert report["outcome"] != "FAIL"
    assert not _findings(report, {"formula_removed", "formula_replaced"})
    assert [(f["location"], f["kind"]) for f in _findings(report, LAYOUT)] == [
        ("Plan!5:5", "rows_inserted")
    ]


def test_total_that_skips_the_inserted_row_fails(tmp_path: Path):
    # The common scripted edit: openpyxl's insert_rows doesn't adjust formulas,
    # so the total keeps summing B2:B3 and leaves East, inserted above it, out.
    report = _audit(tmp_path, BASE, _with_east_row(total="=SUM(B2:B3)"))

    assert report["outcome"] == "FAIL"
    [missed] = _findings(report, "total_misses_inserted")
    assert (missed["location"], missed["severity"]) == ("Revenue!B5", "blocking")
    assert missed["inserted"] == "4:4"
    assert (missed["range"], missed["after"]["formula"]) == ("B2:B3", "=SUM(B2:B3)")
    assert "doesn't include" in missed["explanation"]
    assert not _findings(report, "formula_replaced")


def test_stale_reference_to_a_moved_total_is_reported(tmp_path: Path):
    report = _audit(tmp_path, BASE, _with_east_row(summary="=Revenue!B4*2"))

    assert report["outcome"] == "FAIL"
    [stale] = _findings(report, "references_not_updated")
    assert (stale["location"], stale["expected"]) == ("Summary!B1", "=Revenue!B5*2")


def test_deleted_row_shrinks_ranges_like_excel(tmp_path: Path):
    after = {
        "Revenue": {
            "A1": "Region",
            "B1": "Amount",
            "A2": "North",
            "B2": 200000,
            "A3": "Total",
            "B3": "=SUM(B2:B2)",
        },
        "Summary": {"A1": "Revenue x2", "B1": "=Revenue!B3*2"},
    }
    report = _audit(tmp_path, BASE, after)

    assert report["outcome"] != "FAIL"
    assert not _findings(report, FORMULA_CHANGES)
    [layout] = _findings(report, LAYOUT)
    assert (layout["location"], layout["kind"]) == ("Revenue!3:3", "rows_deleted")
    changed = {f["location"] for f in _findings(report, VALUE_CHANGES)}
    # The deleted row, plus the calculated results that changed with it (#75).
    assert changed == {
        "Revenue!A3 (deleted)",
        "Revenue!B3 (deleted)",
        "Revenue!B3",
        "Summary!B1",
    }


def test_deleting_a_row_with_a_formula_is_listed_not_failed(tmp_path: Path):
    # Deleting a row is a deliberate edit: its formula goes with it. Anything
    # that used the formula would show #REF!, a new error that fails.
    before = {"S": {"A1": "a", "B1": 1, "C1": "=B1*2", "A2": "b", "B2": 2, "C2": "=B2*3"}}
    report = _audit(tmp_path, before, {"S": {"A1": "b", "B1": 2, "C1": "=B1*3"}})

    assert report["outcome"] == "PASS"
    assert not _findings(report, "formula_removed")
    deleted = {f["location"]: f for f in _findings(report, VALUE_CHANGES)}
    assert deleted["S!C1 (deleted)"]["kind"] == "formula_deleted"
    assert deleted["S!C1 (deleted)"]["before"]["formula"] == "=B1*2"
    assert {"S!A1 (deleted)", "S!B1 (deleted)"} <= set(deleted)


def test_inserted_column_moves_formulas(tmp_path: Path):
    before = {
        "S": {"A1": "x", "B1": 1, "C1": 2, "D1": "=B1+C1", "A2": "y", "B2": 3, "C2": 4, "D2": "=B2+C2"}
    }
    after = {
        "S": {
            "A1": "x", "B1": "note", "C1": 1, "D1": 2, "E1": "=C1+D1",
            "A2": "y", "B2": "note", "C2": 3, "D2": 4, "E2": "=C2+D2",
        }
    }
    report = _audit(tmp_path, before, after)

    assert report["outcome"] != "FAIL"
    assert not _findings(report, FORMULA_CHANGES)
    [layout] = _findings(report, LAYOUT)
    assert (layout["location"], layout["kind"]) == ("S!B:B", "columns_inserted")


def test_sorted_rows_are_compared_by_address(tmp_path: Path):
    def table(order):
        cells = {"A1": "Name", "B1": "Qty", "C1": "Price", "D1": "Total"}
        for row, (name, qty, price) in enumerate(order, start=2):
            cells.update(
                {f"A{row}": name, f"B{row}": qty, f"C{row}": price, f"D{row}": f"=B{row}*C{row}"}
            )
        return {"T": cells}

    rows = [("a", 5, 2), ("b", 1, 9), ("c", 3, 4), ("d", 8, 1)]
    report = _audit(tmp_path, table(rows), table([rows[1], rows[2], rows[0], rows[3]]))

    assert report["outcome"] != "FAIL"
    assert not _findings(report, LAYOUT)
    assert not _findings(report, "formula_removed")
    assert [f["location"] for f in _findings(report, "rows_reordered")] == ["T!2:4"]  # d stays in row 5


def test_ordinary_edits_keep_the_address_comparison(tmp_path: Path):
    edited = {"Revenue": {**BASE["Revenue"], "B2": 210000}, "Summary": BASE["Summary"]}
    report = _audit(tmp_path, BASE, edited)

    assert not _findings(report, LAYOUT)
    changes = {f["location"]: f for f in _findings(report, VALUE_CHANGES)}
    # The edited input, and the calculated results that follow it (#75).
    assert set(changes) == {"Revenue!B2", "Revenue!B4", "Summary!B1"}
    assert "moved_from" not in changes["Revenue!B2"]


def test_report_shows_where_a_cell_moved_from(tmp_path: Path):
    report = _audit(tmp_path, BASE, _with_east_row(), html_report=tmp_path / "report.html")
    assert _findings(report, LAYOUT)[0]["location"] == "Revenue!4:4"

    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "Revenue!B5 (was B4)" in html
    assert "1 row inserted" in html


def _alignment(rows: dict[int, int], old: int, new: int) -> SheetAlignment:
    return SheetAlignment(
        rows=AxisMap.build(rows, old, new),
        cols=AxisMap.build({i: i for i in range(1, 6)}, 5, 5),
    )


def test_translate_formula_follows_excel_reference_rules():
    # Row 4 inserted: old rows 1-3 stay, old 4+ move down one.
    inserted = {"REVENUE": _alignment({1: 1, 2: 2, 3: 3, 4: 5}, 4, 5)}
    assert translate_formula("SUM(B2:B3)", "Revenue", inserted) == "SUM(B2:B3)"
    assert translate_formula("B4*2", "Revenue", inserted) == "B5*2"
    assert translate_formula("$B$4", "Revenue", inserted) == "$B$5"
    assert translate_formula("REVENUE!B4", "Summary", inserted) == "REVENUE!B5"
    assert translate_formula("SUM(B2:B4)", "Revenue", inserted) == "SUM(B2:B5)"
    # Other sheets, 3D and external references are left alone.
    assert translate_formula("B4", "Summary", inserted) == "B4"
    assert translate_formula("SUM(JAN:MAR!B4)", "Revenue", inserted) == "SUM(JAN:MAR!B4)"
    assert translate_formula("[1]REVENUE!B4", "Summary", inserted) == "[1]REVENUE!B4"

    quoted = {"Q4 PLAN": _alignment({1: 1, 2: 3}, 2, 3)}
    assert translate_formula("'Q4 PLAN'!A2", "Summary", quoted) == "'Q4 PLAN'!A3"

    # Row 3 deleted: a reference to it becomes #REF!, a range shrinks.
    deleted = {"S": _alignment({1: 1, 2: 2, 4: 3}, 4, 3)}
    assert translate_formula("B3", "S", deleted) == "#REF!"
    assert translate_formula("SUM(B2:B4)", "S", deleted) == "SUM(B2:B3)"


def _lookup_book(swap: tuple[str, str] | None = None) -> dict:
    """A rate table (threshold, rate, a note and a code) read by VLOOKUP;
    ``swap`` trades two of its columns' places. Excel keeps a range that
    holds both columns as it was, so the formula's text stays the same
    whether Excel or a script moved them."""
    columns = {"A": "Threshold", "B": "Rate", "C": "Note", "D": "Code"}
    rows = [(0, 0.01, "low", "L"), (1000, 0.02, "mid", "M"), (5000, 0.03, "high", "H")]
    if swap:
        first, second = swap
        columns[first], columns[second] = columns[second], columns[first]
    position = {name: col for col, name in columns.items()}
    table = {f"{col}1": name for col, name in columns.items()}
    for row, values in enumerate(rows, start=2):
        for name, value in zip(("Threshold", "Rate", "Note", "Code"), values, strict=True):
            table[f"{position[name]}{row}"] = value
    return {
        "Rates": table,
        "Model": {"A1": "Sales", "B1": 2400, "A2": "Rate", "B2": "=VLOOKUP(B1,Rates!$A$2:$D$4,2)"},
    }


def test_lookup_columns_moved_past_each_other_fail(tmp_path: Path):
    # The table's first two columns trade places: VLOOKUP now matches on the
    # rates and returns the thresholds, with the same formula.
    report = _audit(tmp_path, _lookup_book(), _lookup_book(("A", "B")))

    assert report["outcome"] == "FAIL"
    [reordered] = _findings(report, "lookup_columns_reordered")
    assert reordered["location"] == "Model!B2"
    assert reordered["severity"] == "blocking"


def test_lookup_columns_it_does_not_read_moved_pass(tmp_path: Path):
    # The note and the code trade places: the key and the rate stay put.
    report = _audit(tmp_path, _lookup_book(), _lookup_book(("C", "D")))

    assert report["outcome"] != "FAIL"
    assert not _findings(report, {"lookup_columns_reordered", "references_not_updated", "formula_removed"})


def test_label_and_value_columns_swapped_by_excel_pass(tmp_path: Path):
    report = _audit(tmp_path, *_label_value_books())

    assert report["outcome"] != "FAIL"
    assert not _findings(report, {"formula_removed", "formula_replaced"})


def _year_book(swapped: bool) -> dict:
    """Five year columns; ``swapped`` trades the first two places, as Excel
    moves them. A block of formulas sits in the first year's column only and
    reads the last year (column F), which stays: once moved they read one
    column nearer, so the column no longer matches as a whole."""
    order = ["C", "B", "D", "E", "F"] if swapped else ["B", "C", "D", "E", "F"]
    cells = {"A1": "Year", "A2": "Revenue", "A3": "Costs", "A4": "Profit"}
    for col, year in zip(order, range(2026, 2031), strict=True):
        revenue = 100 + 10 * (year - 2026)
        cells.update({f"{col}1": year, f"{col}2": revenue, f"{col}3": revenue // 2,
                      f"{col}4": f"={col}2-{col}3"})
    first = order[0]
    cells.update({"A6": "Terminal profit", f"{first}6": "=F4*1.02",
                  "A7": "Terminal margin", f"{first}7": f"={first}6/F2",
                  "A8": "Check", f"{first}8": f"={first}6-F4"})
    return {"P": cells}


def _label_value_books() -> tuple[dict, dict]:
    """A column of labels and a column of numbers and formulas, then the two
    swapped as Excel does: the numbers have no labels of their own."""
    before = {"S": {"A1": "Sales", "B1": 100, "A2": "Units", "B2": 50, "A3": "Price", "B3": "=B1/B2"}}
    after = {"S": {"B1": "Sales", "A1": 100, "B2": "Units", "A2": 50, "B3": "Price", "A3": "=A1/A2"}}
    return before, after


def test_year_columns_swapped_by_excel_pass(tmp_path: Path):
    # The moved column matches only by its typed values.
    report = _audit(tmp_path, _year_book(False), _year_book(True))

    # Not a deleted and an inserted column, with their formulas gone and new.
    assert report["outcome"] != "FAIL"
    assert not _findings(report, LAYOUT | {"formula_added", "formula_deleted", "formula_removed", "formula_replaced"})
