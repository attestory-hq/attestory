"""attestory.core: moved rows/columns and constants added to formulas.

The same scenarios as the engine tests (#99, #101), against the core.
"""

import io
import re
import zipfile

import openpyxl
import pytest

from attestory.core import audit_files


def _book(cells: dict[str, dict[str, object]], cached: dict[str, dict[str, object]] | None = None) -> bytes:
    """Build a workbook; ``cached`` gives formula cells a saved result per sheet."""
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, values in cells.items():
        sheet = book.create_sheet(name)
        for ref, value in values.items():
            sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    data = buffer.getvalue()
    for index, (name, values) in enumerate(cells.items(), start=1):
        for ref, value in (cached or {}).get(name, {}).items():
            data = _set_cache(data, index, ref, value)
    return data


def _set_cache(data: bytes, sheet_index: int, ref: str, value: object) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == f"xl/worksheets/sheet{sheet_index}.xml":
                if isinstance(value, tuple):  # ("str", "10"): a text result
                    error, value = f' t="{value[0]}"', value[1]
                else:
                    error = ' t="e"' if isinstance(value, str) and value.startswith("#") else ""
                text, count = re.subn(
                    # An empty result is written <v></v> or <v />, depending on whether lxml is installed.
                    rf'<c r="{ref}"([^>]*)>(<f[^>]*>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                    lambda m, e=error, v=value: f'<c r="{ref}"{m.group(1)}{e}>{m.group(2)}<v>{v}</v></c>',
                    contents.decode("utf-8"),
                )
                assert count == 1, ref
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


BASE = {
    "Revenue": {
        "A1": "Region", "B1": "Amount",
        "A2": "North", "B2": 200000,
        "A3": "South", "B3": 212000,
        "A4": "Total", "B4": "=SUM(B2:B3)",
    },
    "Summary": {"A1": "Revenue x2", "B1": "=Revenue!B4*2"},
}
BASE_CACHE = {"Revenue": {"B4": 412000}, "Summary": {"B1": 824000}}


def _with_east(total="=SUM(B2:B4)", summary="=Revenue!B5*2", total_value=462000):
    revenue = {k: v for k, v in BASE["Revenue"].items() if not k.endswith("4")}
    revenue.update({"A4": "East", "B4": 50000, "A5": "Total", "B5": total})
    cells = {"Revenue": revenue, "Summary": {"A1": "Revenue x2", "B1": summary}}
    cache = {"Summary": {"B1": total_value * 2}}
    if isinstance(total, str):
        cache["Revenue"] = {"B5": total_value}
    return cells, cache


def _by_kind(report, kind):
    return [f for f in report.findings if f.kind == kind]


def test_inserted_row_above_a_total_is_not_a_hardcode():
    cells, cache = _with_east()
    report = audit_files(_book(BASE, BASE_CACHE), _book(cells, cache))

    assert report.outcome == "PASS"
    [layout] = _by_kind(report, "rows_inserted")
    assert layout.location == "Revenue!4:4"
    assert layout.title == "1 row inserted"
    [change] = _by_kind(report, "formula_changed")
    assert (change.location, change.moved_from) == ("Revenue!B5", "Revenue!B4")
    assert "(previously B4)" in change.explanation
    assert not [f for f in report.findings if f.location == "Summary!B1" and f.kind != "value_changed"]


def test_hardcoded_total_after_an_inserted_row_fails_at_the_right_cell():
    cells, cache = _with_east(total=462000)
    report = audit_files(_book(BASE, BASE_CACHE), _book(cells, cache))

    assert report.outcome == "FAIL"
    [hardcode] = _by_kind(report, "formula_replaced")
    assert (hardcode.location, hardcode.moved_from) == ("Revenue!B5", "Revenue!B4")


def test_total_that_skips_the_row_inserted_above_it_fails():
    # East is inserted between the regions and their total, which still
    # adds up B2:B3.
    cells, cache = _with_east(total="=SUM(B2:B3)", total_value=412000)
    report = audit_files(_book(BASE, BASE_CACHE), _book(cells, cache))

    assert report.outcome == "FAIL"
    [finding] = _by_kind(report, "total_misses_inserted")
    assert finding.location == "Revenue!B5"
    assert finding.severity == "blocking"
    assert (finding.range, finding.inserted) == ("B2:B3", "4:4")
    assert finding.title == "Total leaves out inserted lines"
    assert "B2:B3" in finding.explanation and "4:4" in finding.explanation
    check = next(c for c in report.checks if c.id == "totals_include_new_lines")
    assert check.status == "failed"


def test_range_elsewhere_that_skips_inserted_rows_is_flagged_for_review():
    # A formula on another sheet that reads the regions: the inserted row
    # isn't between its range and itself, so it may be meant to stop there.
    cells, cache = _with_east()
    cells["Summary"].update({"A2": "First two regions", "B2": "=SUM(Revenue!B2:B3)"})
    cache["Summary"]["B2"] = 412000
    base = {**BASE, "Summary": {**BASE["Summary"], "A2": "First two regions",
                                "B2": "=SUM(Revenue!B2:B3)"}}
    base_cache = {**BASE_CACHE, "Summary": {**BASE_CACHE["Summary"], "B2": 412000}}
    report = audit_files(_book(base, base_cache), _book(cells, cache))

    assert report.outcome == "PASS"
    [finding] = _by_kind(report, "range_not_extended")
    assert finding.location == "Summary!B2"
    assert finding.severity == "review"
    assert (finding.range, finding.inserted) == ("B2:B3", "4:4")


# A plan with FY totals across months, before and after Excel inserts a
# Software line (row 4) and extends the monthly totals.
MONTHS = "BCD"
ROW_TOTALS_BEFORE = {"Plan": {"A2": "Rent", "A3": "Marketing", "A4": "Total",
                   **{f"{c}2": 10 for c in MONTHS}, **{f"{c}3": 5 for c in MONTHS},
                   **{f"{c}4": f"=SUM({c}2:{c}3)" for c in MONTHS},
                   "E2": "=SUM(B2:D2)", "E3": "=SUM(B3:D3)", "E4": "=SUM(B4:D4)"}}
ROW_TOTALS_AFTER = {"Plan": {"A2": "Rent", "A3": "Marketing", "A4": "Software", "A5": "Total",
                  **{f"{c}2": 10 for c in MONTHS}, **{f"{c}3": 5 for c in MONTHS},
                  **{f"{c}4": 2 for c in MONTHS},
                  **{f"{c}5": f"=SUM({c}2:{c}4)" for c in MONTHS},
                  "E2": "=SUM(B2:D2)", "E3": "=SUM(B3:D3)", "E4": "=SUM(B4:D4)",
                  "E5": "=SUM(B5:D5)"}}
ROW_TOTALS_BEFORE_CACHE = {"Plan": {**{f"{c}4": 15 for c in MONTHS}, "E2": 30, "E3": 15, "E4": 45}}
ROW_TOTALS_AFTER_CACHE = {"Plan": {**{f"{c}5": 17 for c in MONTHS}, "E2": 30, "E3": 15, "E4": 6, "E5": 51}}


def test_row_totals_beside_an_inserted_row_are_not_flagged():
    # FY totals across months (E2 = SUM(B2:D2)) can't miss an inserted row.
    report = audit_files(
        _book(ROW_TOTALS_BEFORE, ROW_TOTALS_BEFORE_CACHE),
        _book(ROW_TOTALS_AFTER, ROW_TOTALS_AFTER_CACHE),
    )

    assert report.outcome == "PASS"
    assert not _by_kind(report, "range_not_extended")
    assert not _by_kind(report, "total_misses_inserted")


def test_deleted_row_shrinks_ranges_and_reports_what_was_removed():
    after = {
        "Revenue": {"A1": "Region", "B1": "Amount", "A2": "North", "B2": 200000,
                    "A3": "Total", "B3": "=SUM(B2:B2)"},
        "Summary": {"A1": "Revenue x2", "B1": "=Revenue!B3*2"},
    }
    report = audit_files(
        _book(BASE, BASE_CACHE),
        _book(after, {"Revenue": {"B3": 200000}, "Summary": {"B1": 400000}}),
    )

    assert report.outcome == "PASS"
    assert not _by_kind(report, "formula_changed")
    [layout] = _by_kind(report, "rows_deleted")
    assert layout.location == "Revenue!3:3"
    removed = {f.location for f in _by_kind(report, "value_changed")}
    assert {"Revenue!A3 (deleted)", "Revenue!B3 (deleted)"} <= removed


def test_inserted_column_moves_formulas():
    before = {"S": {"A1": "x", "B1": 1, "C1": 2, "D1": "=B1+C1"}}
    after = {"S": {"A1": "x", "B1": "note", "C1": 1, "D1": 2, "E1": "=C1+D1"}}
    report = audit_files(_book(before, {"S": {"D1": 3}}), _book(after, {"S": {"E1": 3}}))

    assert report.outcome == "PASS"
    assert not _by_kind(report, "formula_changed")
    [layout] = _by_kind(report, "columns_inserted")
    assert layout.location == "S!B:B"
    assert layout.title == "1 column inserted"


def test_sorted_rows_are_compared_by_address():
    def table(order):
        cells = {"A1": "Name", "B1": "Qty", "C1": "Price", "D1": "Total"}
        cache = {}
        for row, (name, qty, price) in enumerate(order, start=2):
            cells.update({f"A{row}": name, f"B{row}": qty, f"C{row}": price, f"D{row}": f"=B{row}*C{row}"})
            cache[f"D{row}"] = qty * price
        return {"T": cells}, {"T": cache}

    rows = [("a", 5, 2), ("b", 1, 9), ("c", 3, 4), ("d", 8, 1)]
    before, after = table(rows), table([rows[1], rows[2], rows[0], rows[3]])
    report = audit_files(_book(*before), _book(*after))

    assert report.outcome == "PASS"
    assert not [f for f in report.findings if f.kind in {"rows_inserted", "rows_deleted"}]
    # One finding for the sorted block, not each moved cell as an edit.
    [block] = [f for f in report.findings if f.kind == "rows_reordered"]
    assert (block.location, block.title, block.severity) == ("T!2:4", "3 rows reordered", "info")
    assert not [f for f in report.findings if f.kind == "value_changed"]
    assert report.direct_edits == [] and report.knock_on_changes == []
    assert report.edit_summary == "3 rows reordered; no other cells changed."


def test_a_sort_leaves_a_formula_elsewhere_reading_another_row():
    def book(order):
        cells = {"A1": "Name", "B1": "Qty"}
        for row, (name, qty) in enumerate(order, start=2):
            cells.update({f"A{row}": name, f"B{row}": qty})
        return {"T": cells, "S": {"A1": "=T!B2"}}, {"S": {"A1": order[0][1]}}

    rows = [("a", 5), ("b", 1), ("c", 3)]
    report = audit_files(_book(*book(rows)), _book(*book([rows[2], rows[0], rows[1]])))

    assert sorted((f.kind, f.location) for f in report.findings if f.kind in {"rows_reordered", "value_changed"}) == [
        ("rows_reordered", "T!2:4"), ("value_changed", "S!A1"),
    ]
    assert report.knock_on_changes == ["S!A1"]


def test_a_sort_with_an_edit_in_it_is_compared_cell_by_cell():
    def table(order):
        cells = {"A1": "Name", "B1": "Qty"}
        for row, (name, qty) in enumerate(order, start=2):
            cells.update({f"A{row}": name, f"B{row}": qty})
        return {"T": cells}

    rows = [("a", 5), ("b", 1), ("c", 3)]
    edited = [rows[2], ("a", 6), rows[1]]  # sorted, and a's quantity changed
    report = audit_files(_book(table(rows)), _book(table(edited)))

    assert not [f for f in report.findings if f.kind == "rows_reordered"]
    assert "T!B3" in report.direct_edits


def test_moved_error_that_already_existed_is_not_new():
    before = {"S": {"A1": "x", "B1": "=NA()", "A2": "y", "B2": 1}}
    after = {"S": {"A1": "new", "B1": 5, "A2": "x", "B2": "=NA()", "A3": "y", "B3": 1}}
    report = audit_files(_book(before, {"S": {"B1": "#N/A"}}), _book(after, {"S": {"B2": "#N/A"}}))

    assert "new_error" not in [f.kind for f in report.findings]
    assert report.outcome == "PASS"


def test_constant_added_to_a_formula_fails():
    after = {**BASE, "Revenue": {**BASE["Revenue"], "B4": "=SUM(B2:B3)+5000"}}
    report = audit_files(
        _book(BASE, BASE_CACHE),
        _book(after, {"Revenue": {"B4": 417000}, "Summary": {"B1": 834000}}),
    )

    assert report.outcome == "FAIL"
    [finding] = _by_kind(report, "constant_added")
    assert finding.location == "Revenue!B4"
    assert finding.severity == "blocking"
    assert "5000" in finding.explanation
    assert finding.constants == ["5000"]
    assert not _by_kind(report, "formula_changed")
    check = next(c for c in report.checks if c.id == "formula_inputs_kept")
    assert check.status == "failed"


@pytest.mark.parametrize("new_formula", ["=AVERAGE(B2:B3)", "=ROUND(SUM(B2:B3),0)"])
def test_other_formula_edits_are_ordinary_changes(new_formula):
    after = {**BASE, "Revenue": {**BASE["Revenue"], "B4": new_formula}}
    report = audit_files(
        _book(BASE, BASE_CACHE),
        _book(after, {"Revenue": {"B4": 206000}, "Summary": {"B1": 412000}}),
    )
    assert not _by_kind(report, "constant_added")
    assert _by_kind(report, "formula_changed")


def test_constant_after_an_inserted_row_is_detected_on_the_moved_formula():
    # The total moved from B4 to B5 and kept its range, plus a typed 100. Its
    # references are compared after moving them, so the constant is found.
    cells, cache = _with_east(total="=SUM(B2:B3)+100", total_value=412100)
    report = audit_files(_book(BASE, BASE_CACHE), _book(cells, cache))
    [finding] = _by_kind(report, "constant_added")
    assert (finding.location, finding.moved_from) == ("Revenue!B5", "Revenue!B4")
    assert "100" in finding.explanation


def test_constant_with_changed_references_fails_as_a_replaced_reference():
    # The range no longer reads B2:B3 and a typed 100 appeared: a formula
    # that drops a reference and gains a number fails (reference_replaced).
    cells, cache = _with_east(total="=SUM(B2:B4)+100", total_value=462100)
    report = audit_files(_book(BASE, BASE_CACHE), _book(cells, cache))
    assert not _by_kind(report, "constant_added")
    [change] = _by_kind(report, "reference_replaced")
    assert (change.location, change.references, change.constants) == (
        "Revenue!B5",
        ["B2:B3"],
        ["100"],
    )
    assert report.outcome == "FAIL"


def test_report_json_includes_moved_from():
    cells, cache = _with_east()
    report = audit_files(_book(BASE, BASE_CACHE), _book(cells, cache)).to_dict()
    change = next(f for f in report["findings"] if f["kind"] == "formula_changed")
    assert change["moved_from"] == "Revenue!B4"
    unmoved = next(f for f in report["findings"] if f["kind"] == "rows_inserted")
    assert "moved_from" not in unmoved


def test_formula_result_turning_into_text_is_not_a_retyped_number():
    # Only typed values count: a formula whose result is now numeric-looking
    # text (for example after wrapping it in TEXT) isn't someone typing over
    # a number.
    before = {"S": {"A1": 5, "B1": "=A1*2"}}
    after = {"S": {"A1": 5, "B1": "=A1*2"}}
    report = audit_files(_book(before, {"S": {"B1": 10}}), _book(after, {"S": {"B1": ("str", "10")}}))
    assert not _by_kind(report, "number_stored_as_text")
