"""Inserted and deleted rows/columns must not look like hardcodes.

The Excel diff compares cells by address. Before alignment, inserting a row
above a total moved the total down one row, so its old address held a typed
number and the audit failed with a hardcode override that didn't exist.
"""

from pathlib import Path

import openpyxl

from attestory.cli import generate_report
from attestory.core.align import AxisMap, SheetAlignment, translate_formula
from attestory.engine import commit_file, diff_snapshots, init_workspace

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


def _save(path: Path, sheets: dict) -> None:
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, cells in sheets.items():
        sheet = workbook.create_sheet(name)
        for cell, value in cells.items():
            sheet[cell] = value
    workbook.save(path)


def _with_east_row(total: object = "=SUM(B2:B4)", summary: str = "=Revenue!B5*2") -> dict:
    """What Excel saves after inserting row 4 and typing East's revenue."""
    revenue = {k: v for k, v in BASE["Revenue"].items() if k[1] != "4"}
    revenue.update({"A4": "East", "B4": 50000, "A5": "Total", "B5": total})
    return {"Revenue": revenue, "Summary": {"A1": "Revenue x2", "B1": summary}}


def _audit(tmp_path: Path, before: dict, after: dict) -> dict:
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _save(workbook, before)
    commit_file(tmp_path, workbook)
    _save(workbook, after)
    return commit_file(tmp_path, workbook)["record"]


def _findings(record: dict, kind: str) -> list[dict]:
    return [finding for finding in record["findings"] if finding["kind"] == kind]


def test_inserted_row_above_a_total_is_not_a_hardcode(tmp_path: Path):
    record = _audit(tmp_path, BASE, _with_east_row())

    assert record["audit_status"] != "FAIL"
    assert not _findings(record, "hardcode_override")
    [formula_change] = _findings(record, "formula_change")
    assert formula_change["location"] == "Revenue!B5"
    assert formula_change["old_location"] == "Revenue!B4"
    assert formula_change["new_formula"] == "=SUM(B2:B4)"
    # Summary!B1 followed the total from B4 to B5, as Excel does: its formula
    # is unchanged, and only its calculated value moved with the new row.
    assert all(
        f["location"] != "Summary!B1"
        for f in record["findings"]
        if f["kind"] not in {"incomplete", "value_change"}
    )
    [layout] = _findings(record, "structural_change")
    assert layout["location"] == "Revenue!4:4"
    assert layout["change"] == "rows_inserted"
    assert {f["location"] for f in _findings(record, "value_change")} == {
        "Revenue!A4",
        "Revenue!B4",
        "Summary!B1",  # calculated result, now that results are filled in (#75)
    }


def test_hardcoded_total_after_an_inserted_row_still_fails_at_the_right_cell(
    tmp_path: Path,
):
    record = _audit(tmp_path, BASE, _with_east_row(total=462000))

    assert record["audit_status"] == "FAIL"
    [hardcode] = _findings(record, "hardcode_override")
    assert hardcode["location"] == "Revenue!B5"
    assert hardcode["old_location"] == "Revenue!B4"
    assert hardcode["old_formula"] == "=SUM(B2:B3)"


def test_total_that_skips_the_inserted_row_fails(tmp_path: Path):
    # The common scripted edit: openpyxl's insert_rows doesn't adjust formulas,
    # so the total keeps summing B2:B3 and leaves East, inserted above it, out.
    record = _audit(tmp_path, BASE, _with_east_row(total="=SUM(B2:B3)"))

    assert record["audit_status"] == "FAIL"
    [violation] = [v for v in record["rule_violations"] if v["rule"] == "total_misses_inserted"]
    assert violation["location"] == "Revenue!B5"
    assert violation["expected"] == "a range that includes the inserted 4:4"
    assert violation["actual"] == "B2:B3 (=SUM(B2:B3))"
    assert "doesn't include" in violation["description"]
    assert not _findings(record, "hardcode_override")


def test_stale_reference_to_a_moved_total_is_reported(tmp_path: Path):
    record = _audit(tmp_path, BASE, _with_east_row(summary="=Revenue!B4*2"))

    assert record["audit_status"] == "FAIL"
    [stale] = _findings(record, "references_not_updated")
    assert (stale["location"], stale["expected_formula"]) == ("Summary!B1", "=Revenue!B5*2")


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
    record = _audit(tmp_path, BASE, after)

    assert record["audit_status"] != "FAIL"
    assert not _findings(record, "formula_change")
    [layout] = _findings(record, "structural_change")
    assert (layout["location"], layout["change"]) == ("Revenue!3:3", "rows_deleted")
    changed = {f["location"] for f in _findings(record, "value_change")}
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
    record = _audit(tmp_path, before, {"S": {"A1": "b", "B1": 2, "C1": "=B1*3"}})

    assert record["audit_status"] == "PASS"
    assert not _findings(record, "missing_formula_cell")
    deleted = {f["location"]: f for f in _findings(record, "value_change")}
    assert deleted["S!C1 (deleted)"]["old_val"] == "=B1*2"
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
    record = _audit(tmp_path, before, after)

    assert record["audit_status"] != "FAIL"
    assert not _findings(record, "formula_change")
    [layout] = _findings(record, "structural_change")
    assert (layout["location"], layout["change"]) == ("S!B:B", "columns_inserted")


def test_sorted_rows_are_compared_by_address(tmp_path: Path):
    def table(order):
        cells = {"A1": "Name", "B1": "Qty", "C1": "Price", "D1": "Total"}
        for row, (name, qty, price) in enumerate(order, start=2):
            cells.update(
                {f"A{row}": name, f"B{row}": qty, f"C{row}": price, f"D{row}": f"=B{row}*C{row}"}
            )
        return {"T": cells}

    rows = [("a", 5, 2), ("b", 1, 9), ("c", 3, 4), ("d", 8, 1)]
    record = _audit(tmp_path, table(rows), table([rows[1], rows[2], rows[0], rows[3]]))

    assert record["audit_status"] != "FAIL"
    assert not _findings(record, "structural_change")
    assert not _findings(record, "missing_formula_cell")


def test_ordinary_edits_keep_the_address_comparison(tmp_path: Path):
    edited = {"Revenue": {**BASE["Revenue"], "B2": 210000}, "Summary": BASE["Summary"]}
    record = _audit(tmp_path, BASE, edited)

    assert not _findings(record, "structural_change")
    changes = {f["location"]: f for f in _findings(record, "value_change")}
    # The edited input, and the calculated results that follow it (#75).
    assert set(changes) == {"Revenue!B2", "Revenue!B4", "Summary!B1"}
    assert "old_location" not in changes["Revenue!B2"]


def test_diff_and_receipt_show_where_a_cell_moved_from(tmp_path: Path):
    _audit(tmp_path, BASE, _with_east_row())
    snapshots = sorted((tmp_path / ".attestory" / "snapshots").rglob("*.parquet"))
    diff = diff_snapshots(snapshots[0], snapshots[-1])
    assert diff["structural_changes"][0]["location"] == "Revenue!4:4"

    report = generate_report(tmp_path, "Model.xlsx")
    html = (tmp_path / report["path"]).read_text(encoding="utf-8")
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
