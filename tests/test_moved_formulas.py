"""Compare must not fail correct edits that move formulas, and must keep
failing the mistakes that look like them.

Each case is a made-up workbook pair, small enough to read: correct
updates that compare used to fail (a new line with its assumption label, a
side table that points to the table beside it, a block rebuilt lower down,
a forecast extended by two years), and the edits that must stay blocking.
"""

from edit_check import NOT_CHECKED, check_edit, findings
from test_core_layout import _book


def _problems(before: dict, after: dict, cached_after: dict | None = None) -> set:
    report = check_edit(_book(before), _book(after, cached_after))
    return {
        (f["kind"], f["location"])
        for f in report["findings"]
        if f["severity"] == "blocking" and f["kind"] not in NOT_CHECKED
    }


def _report(before: dict, after: dict) -> dict:
    return check_edit(_book(before), _book(after))


# ------------------------------------------------------------ correct edits


def assumption_labels() -> tuple[dict, dict]:
    """A Software cost inserted at row 5, and its assumption between
    Marketing's and Other's: the new label at A15 has the text the Other
    label had."""
    before = {"Model": {
        "A1": "Revenue", "B1": 1000,
        "A3": "Labor", "A4": "Marketing", "A5": "Other", "A6": "Total",
        "B3": "=-B$1*B12", "B4": "=-B$1*B13", "B5": "=-B$1*B14", "B6": "=SUM(B3:B5)",
        "A12": '=A3&" % of revenue"', "A13": '=A4&" % of revenue"', "A14": '=A5&" % of revenue"',
        "B12": 0.3, "B13": 0.1, "B14": 0.05,
    }}
    after = {"Model": {
        "A1": "Revenue", "B1": 1000,
        "A3": "Labor", "A4": "Marketing", "A5": "Software", "A6": "Other", "A7": "Total",
        "B3": "=-B$1*B13", "B4": "=-B$1*B14", "B5": "=-B$1*B15", "B6": "=-B$1*B16",
        "B7": "=SUM(B3:B6)",
        "A13": '=A3&" % of revenue"', "A14": '=A4&" % of revenue"',
        "A15": '=A5&" % of revenue"', "A16": '=A6&" % of revenue"',
        "B13": 0.3, "B14": 0.1, "B15": 0.02, "B16": 0.05,
    }}
    return before, after


def stale_label() -> tuple[dict, dict]:
    """Software inserted at row 5 with a typed cost and no assumption; every
    formula moved with its cells except the Other label, still =A5&..."""
    before, _ = assumption_labels()
    after = {"Model": {
        "A1": "Revenue", "B1": 1000,
        "A3": "Labor", "A4": "Marketing", "A5": "Software", "A6": "Other", "A7": "Total",
        "B3": "=-B$1*B13", "B4": "=-B$1*B14", "B5": -20, "B6": "=-B$1*B15", "B7": "=SUM(B3:B6)",
        "A13": '=A3&" % of revenue"', "A14": '=A4&" % of revenue"', "A15": '=A5&" % of revenue"',
        "B13": 0.3, "B14": 0.1, "B15": 0.05,
    }}
    return before, after


_DEAL_NAMES =["Acquirer", "Target", "Interest", "Amortization"]


def side_table(f5: str = "=B6", sentence: str = '="Acquirer "&B3&", amortization "&B6') -> tuple[dict, dict]:
    """Integration added to a table and to the chart table beside it, which
    sits one row higher; assumptions below move down a row."""
    def deal(names, total_row, f5_formula=None):
        sheet = {}
        for i, name in enumerate(names):
            row = 3 + i
            sheet[f"A{row}"], sheet[f"B{row}"], sheet[f"H{row}"] = name, f"=H{row}*1", 100 * (i + 1)
            sheet[f"E{row - 1}"], sheet[f"F{row - 1}"] = name, f"=B{row}"
        sheet.update({
            f"A{total_row}": "Pro forma", f"B{total_row}": f"=SUM(B3:B{total_row - 1})",
            f"E{total_row - 1}": "Pro forma", f"F{total_row - 1}": f"=B{total_row}",
            "J2": sentence,
        })
        if f5_formula:
            sheet["F5"] = f5_formula
        shift = total_row - 7
        for r in range(10, 16):
            sheet[f"A{r + shift}"], sheet[f"B{r + shift}"] = f"Assumption {r}", r / 100
        return {"Deal": sheet}

    return deal(_DEAL_NAMES, 7), deal([*_DEAL_NAMES, "Integration"], 8, f5)


def rebuilt_block() -> tuple[dict, dict]:
    """Revenue split in two, so the target comparison is rebuilt two rows
    lower; a notes table beside it stays where it was."""
    notes = {f"H{r}": f"Note {r}" for r in range(8, 17)} | {f"I{r}": r * 10 for r in range(8, 17)}
    before = {"Plan": {
        "A8": "Revenue", "F8": 6000, "A9": "Growth", "F9": 0.05,
        "A11": "Target", "F11": 6500, "A12": "vs target", "F12": "=F8/F11-1", **notes,
    }}
    after = {"Plan": {
        "A8": "Core revenue", "F8": 5000, "A9": "International", "F9": 1000,
        "A10": "Total revenue", "F10": "=F8+F9", "A11": "Total growth", "F11": 0.05,
        "A13": "Target", "F13": 6500, "A14": "vs target", "F14": "=F10/F13-1", **notes,
    }}
    return before, after


_YEARS = "BCDEFGHIJ"


def extended_forecast(old_sale: object = 0, new_sale: bool = True) -> tuple[dict, dict]:
    """Years 6 and 7 added: the sale moves from year 5 (G) to year 7 (I),
    and G6:G8 become 0 like the other years without a sale."""
    assumptions = {"A15": "Exit cap rate", "B15": 0.06, "A16": "Selling cost", "B16": 0.02,
                   "A17": "Loan", "B17": 800}

    def pnl(years, row):
        sheet = {"A1": "Year", f"A{row}": "NOI"}
        for i in range(years):
            sheet[f"{_YEARS[i]}1"], sheet[f"{_YEARS[i]}{row}"] = i + 1, 100 + 10 * i
        return sheet

    def returns(years, sale, noi_row):
        cols = _YEARS[:years + 1]
        sheet = {"A2": "Year", "A5": "Operating", "A6": "Sale price", "A7": "Selling costs",
                 "A8": "Loan payoff", "A9": "Cash flow", "A11": "IRR", "B11": f"=IRR(B9:{cols[-1]}9)"}
        for i, col in enumerate(cols):
            sheet[f"{col}2"] = i
            sheet[f"{col}5"] = -1000 if i == 0 else f"='Annual P&L'!{_YEARS[i - 1]}{noi_row}"
            for row in (6, 7, 8):
                sheet[f"{col}{row}"] = 0
            sheet[f"{col}9"] = f"=SUM({col}5:{col}8)"
        noi = _YEARS[_YEARS.index(sale) - 1]
        sheet[f"{sale}6"] = f"='Annual P&L'!{noi}{noi_row}/Assumptions!$B$15"
        sheet[f"{sale}7"] = f"=-{sale}6*Assumptions!$B$16"
        sheet[f"{sale}8"] = "=-Assumptions!$B$17"
        return sheet

    before = {"Returns": returns(5, "G", 16), "Annual P&L": pnl(6, 16), "Assumptions": assumptions}
    after = {"Returns": returns(7, "I", 17), "Annual P&L": pnl(8, 17), "Assumptions": assumptions}
    for row in (6, 7, 8):
        after["Returns"][f"G{row}"] = old_sale
        if not new_sale:
            after["Returns"][f"I{row}"] = 0
    return before, after


def test_a_new_line_with_its_assumption_label_passes():
    assert _problems(*assumption_labels()) == set()


def test_a_side_table_that_still_points_to_its_rows_passes():
    before, after = side_table()
    assert _problems(before, after) == set()


def test_a_block_rebuilt_lower_down_is_a_moved_formula_to_review():
    report = _report(*rebuilt_block())
    assert _problems(*rebuilt_block()) == set()
    (moved,) = findings(report, "formula_removed")
    assert moved["location"] == "Plan!F12"
    assert moved["severity"] == "review"
    assert moved["detail"] == "moved"
    assert moved["references"] == ["Plan!F14"]
    assert "F14 on the Plan sheet" in moved["explanation"]
    assert "vs target" in moved["explanation"]


def test_a_sale_moved_to_a_new_year_is_a_moved_formula_to_review():
    report = _report(*extended_forecast())
    assert _problems(*extended_forecast()) == set()
    moved = findings(report, "formula_replaced")
    assert {f["location"] for f in moved} == {"Returns!G6", "Returns!G7", "Returns!G8"}
    assert {f["severity"] for f in moved} == {"review"}
    assert {f["detail"] for f in moved} == {"moved"}
    assert sorted(f["references"][0] for f in moved) == ["Returns!I6", "Returns!I7", "Returns!I8"]


# ---------------------------------------------------------- still blocking


def test_a_formula_replaced_by_zero_that_did_not_move_fails():
    before, after = extended_forecast(new_sale=False)
    assert _problems(before, after) >= {
        ("formula_replaced", "Returns!G6"), ("formula_replaced", "Returns!G7"),
        ("formula_replaced", "Returns!G8"),
    }
    plan = {"A2": "Jan", "B2": 10, "A3": "Feb", "B3": 20, "A4": "Total", "B4": "=SUM(B2:B3)"}
    assert _problems({"S": plan}, {"S": {**plan, "B4": 0}}) == {("formula_replaced", "S!B4")}


def test_a_sale_moved_but_another_number_left_behind_fails():
    before, after = extended_forecast(old_sale=1500)
    assert _problems(before, after) >= {("formula_replaced", "Returns!G6")}


def _months(rows: list[str], total_row: int, total: str, col: str = "B", label_col: str = "A") -> dict:
    sheet = {}
    for i, name in enumerate(rows):
        sheet[f"{label_col}{2 + i}"], sheet[f"{col}{2 + i}"] = name, 100 * (i + 1)
    sheet[f"{label_col}{total_row}"], sheet[f"{col}{total_row}"] = "Total", total
    return sheet


def test_a_row_a_script_inserted_without_updating_formulas_fails():
    before = {"S": _months(["Jan", "Feb", "Mar"], 5, "=SUM(B2:B4)")}
    middle = {"S": _months(["Jan", "New", "Feb", "Mar"], 6, "=SUM(B2:B4)")}
    end = {"S": _months(["Jan", "Feb", "New", "Mar"], 6, "=SUM(B2:B4)")}
    assert _problems(before, middle) == {("references_not_updated", "S!B6")}
    assert _problems(before, end) == {("references_not_updated", "S!B6")}


def test_a_script_insert_beside_another_table_and_from_another_sheet_fails():
    left = _months(["Jan", "Feb", "Mar"], 5, "=SUM(B2:B4)")
    right = _months(["North", "South", "West"], 5, "=SUM(E2:E4)", col="E", label_col="D")
    before = {"S": {**left, **right}, "Summary": {"A1": "Total", "B1": "=S!B5"}}
    after = {
        "S": {
            **_months(["Jan", "New", "Feb", "Mar"], 6, "=SUM(B2:B4)"),
            **_months(["North", "New", "South", "West"], 6, "=SUM(E2:E4)", col="E", label_col="D"),
        },
        "Summary": {"A1": "Total", "B1": "=S!B5"},
    }
    assert _problems(before, after) == {
        ("references_not_updated", "S!B6"),
        ("references_not_updated", "S!E6"),
        ("references_not_updated", "Summary!B1"),
    }


def test_a_formula_deleted_while_its_row_and_label_stay_fails():
    before, after = rebuilt_block()
    after["Plan"]["A12"] = "vs target"
    assert ("formula_removed", "Plan!F12") in _problems(before, after)
    plan = {"A2": "Jan", "B2": 10, "A3": "Feb", "B3": 20, "A4": "Total", "B4": "=SUM(B2:B3)",
            "A7": "Mar", "B7": 30, "A8": "Apr", "B8": 40, "A9": "Total", "B9": "=SUM(B7:B8)"}
    edited = {k: v for k, v in plan.items() if k != "B9"}
    assert _problems({"S": plan}, {"S": edited}) == {("formula_removed", "S!B9")}


def test_a_formula_deleted_with_its_row_that_others_need_fails():
    before = {"S": {"A2": "Price", "B2": 10, "A3": "Doubled", "B3": "=B2*2", "A4": "Units", "B4": 5,
                    "A5": "Revenue", "B5": "=B3*B4", "A7": "Notes", "B7": 1}}
    after = {"S": {"A2": "Price", "B2": 10, "A3": "Units", "B3": 5,
                   "A4": "Revenue", "B4": "=#REF!*B3", "A6": "Notes", "B6": 1}}
    problems = _problems(before, after, {"S": {"B4": "#REF!"}})
    assert ("new_error", "S!B4") in problems


def test_one_formula_left_pointing_to_the_old_position_fails():
    # An insertion Excel made correctly, except for one formula on another sheet.
    before = {"S": _months(["Jan", "Feb", "Mar"], 5, "=SUM(B2:B4)"),
              "Summary": {"A1": "March", "B1": "=S!B4"}}
    after = {"S": _months(["Jan", "Feb", "New", "Mar"], 6, "=SUM(B2:B5)"),
             "Summary": {"A1": "March", "B1": "=S!B4"}}
    assert _problems(before, after) == {("references_not_updated", "Summary!B1")}
    # Software inserted without an assumption, and the Other label left reading A5.
    assert _problems(*stale_label()) == {("references_not_updated", "Model!A15")}
    # Integration inserted above Amortization in both tables, and the chart
    # table's Amortization line left reading row 6, which now holds Integration.
    # With the tables' rows out of step, the move can't be worked out for
    # this cell: it is reported for review as breaking its neighbours'
    # pattern (as before), and the correct F4 is no longer failed.
    before, after = side_table()
    report = check_edit(_book(before), _book(integration_above("=B6")))
    assert any(f["location"] == "Deal!F6" and f["severity"] == "review" for f in report["findings"])
    assert _problems(before, integration_above("=B6")) == set()
    assert _problems(before, integration_above("=B7")) == set()
    # The chart table not updated at all after Integration went in above
    # Amortization in the main table: its Amortization line reads Integration.
    deal = after["Deal"]
    for i, name in enumerate(["Acquirer", "Target", "Interest", "Integration", "Amortization"]):
        deal[f"A{3 + i}"], deal[f"B{3 + i}"], deal[f"H{3 + i}"] = name, f"=H{3 + i}*1", 100 * (i + 1)
    assert ("references_not_updated", "Deal!F5") in _problems(before, after)


def integration_above(amortization: str) -> dict:
    """Integration inserted above Amortization in the table and in the chart
    table beside it; ``amortization`` is the chart table's Amortization line."""
    names = ["Acquirer", "Target", "Interest", "Integration", "Amortization"]
    sheet = {"J2": '="Acquirer "&B3&", amortization "&B7'}
    for i, name in enumerate(names):
        row = 3 + i
        sheet[f"A{row}"], sheet[f"B{row}"], sheet[f"H{row}"] = name, f"=H{row}*1", 100 * (i + 1)
        sheet[f"E{row - 1}"], sheet[f"F{row - 1}"] = name, f"=B{row}"
    sheet.update({"A8": "Pro forma", "B8": "=SUM(B3:B7)", "E7": "Pro forma", "F7": "=B8",
                  "F6": amortization})
    for r in range(10, 16):
        sheet[f"A{r + 1}"], sheet[f"B{r + 1}"] = f"Assumption {r}", r / 100
    return {"Deal": sheet}


def test_moved_formula_cases_are_compared_the_same_way_by_both_engines():
    # The cases above are also run through the JavaScript core in
    # test_js_parity (_moved_formula_cases).
    import test_js_parity

    ids = {case[0] for case in test_js_parity._moved_formula_cases()}
    assert {"moved_assumption_labels", "moved_side_table", "moved_rebuilt_block",
            "moved_extended_forecast"} <= ids


def test_a_line_that_kept_its_label_but_not_its_contents_is_uncertain():
    # The Amortization line's own formula changed too: the formulas reading
    # it still read the Amortization row, but that can't be told from a
    # line that holds something else now.
    before, after = side_table()
    after["Deal"]["B6"] = "=H6*2"
    report = check_edit(_book(before), _book(after))
    stale = [f for f in findings(report, "references_not_updated") if f["location"] == "Deal!F5"]
    assert [(f["severity"], f["detail"]) for f in stale] == [("review", "uncertain")]
    assert "may still point to the old position" in stale[0]["explanation"]
    assert "result is wrong" not in stale[0]["explanation"]
    assert _problems(before, after) == set()
