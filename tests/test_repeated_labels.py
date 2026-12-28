"""A stale reference must not pass because its row label repeats, and a
correct one must not fail because its row label is long.

Compare doesn't report a formula whose text is unchanged though the cells it
read seem to have moved, when those cells keep their row labels (and
contents) at the same address: the move was worked out wrongly. That only
holds when the label tells the old line from the line Excel would have
moved the reference to. Made-up workbooks, small enough to read.
"""

from edit_check import NOT_CHECKED, check_edit, findings
from test_core_layout import _book
from test_moved_formulas import side_table


def _problems(before: dict, after: dict) -> set:
    report = check_edit(_book(before), _book(after))
    return {
        (f["kind"], f["location"])
        for f in report["findings"]
        if f["severity"] == "blocking" and f["kind"] not in NOT_CHECKED
    }


def loans(balances=(100, 200, 300, 400, 500), new_balance=9000, inserted=True) -> tuple[dict, dict]:
    """Five loans, all Active; a script inserts a loan at row 3 without
    updating formulas, so =Loans!C5 now reads the 103 loan, not 104."""
    def sheet(rows):
        cells = {"A1": "ID", "B1": "Status", "C1": "Balance", "E1": "Dallas", "F1": "=C5"}
        for r, (loan, balance) in enumerate(rows, start=2):
            cells[f"A{r}"], cells[f"B{r}"], cells[f"C{r}"] = loan, "Active", balance
        return cells

    rows = list(zip(range(101, 106), balances, strict=True))
    edited = [rows[0], (199, new_balance), *rows[1:]] if inserted else rows
    summary = {"A2": "Dallas", "B2": "=Loans!C5"}
    return ({"Loans": sheet(rows), "Summary": summary},
            {"Loans": sheet(edited), "Summary": dict(summary)})


def test_a_stale_reference_among_repeated_labels_fails():
    assert _problems(*loans()) == {
        ("references_not_updated", "Summary!B2"),
        ("references_not_updated", "Loans!F1"),
    }


def test_equal_contents_under_repeated_labels_dont_hide_a_stale_reference():
    # Every balance is 400: =Loans!C5 still shows 400, but reads another loan.
    before, after = loans(balances=(400,) * 5, new_balance=400)
    assert _problems(before, after) == {
        ("references_not_updated", "Summary!B2"),
        ("references_not_updated", "Loans!F1"),
    }


REGIONS = {"North": (120, 30), "South": (95, 12), "East": (210, 44)}


def _blocks(inserted: bool = False) -> dict:
    """Regions of sales and returns, each with a Total. With ``inserted``, a
    script puts a West region on top without updating formulas: every row
    below moves three rows down, its formulas written as they were."""
    cells = {}
    shift = 3 if inserted else 0
    if inserted:
        cells.update({"A1": "West sales", "C1": 70, "A2": "West returns", "C2": 9,
                      "A3": "Total", "C3": "=SUM(C1:C2)"})
    for index, (name, (sales, returns)) in enumerate(REGIONS.items()):
        first = 1 + 3 * index
        cells[f"A{first + shift}"], cells[f"C{first + shift}"] = f"{name} sales", sales
        cells[f"A{first + 1 + shift}"], cells[f"C{first + 1 + shift}"] = f"{name} returns", returns
        cells[f"A{first + 2 + shift}"] = "Total"
        cells[f"C{first + 2 + shift}"] = f"=SUM(C{first}:C{first + 1})"
    return cells


def repeated_totals() -> tuple[dict, dict]:
    summary = {"A1": "South total", "B1": "=Plan!C6"}
    return ({"Plan": _blocks(), "Summary": summary},
            {"Plan": _blocks(inserted=True), "Summary": dict(summary)})


def test_a_stale_reference_to_a_repeated_total_fails():
    # Summary!B1 read South's Total; now it reads North's, three rows up.
    assert ("references_not_updated", "Summary!B1") in _problems(*repeated_totals())


def test_a_stale_reference_beside_a_repeated_unit_fails():
    # "USD" just left of every amount is the row label of every amount.
    def sheet(rows):
        cells = {"A1": "Account", "C1": "Amount", "E2": "Rent", "F2": "=C4"}
        for r, (name, amount) in enumerate(rows, start=2):
            cells[f"A{r}"], cells[f"B{r}"], cells[f"C{r}"] = name, "USD", amount
        return cells

    rows = [("Payroll", 900), ("Software", 40), ("Rent", 300), ("Travel", 70)]
    before = {"Costs": sheet(rows)}
    after = {"Costs": sheet([rows[0], ("Insurance", 55), *rows[1:]])}
    assert _problems(before, after) == {("references_not_updated", "Costs!F2")}


LONG = "Amortization of new intangibles, after tax"  # 42 characters


def long_label_side_table() -> tuple[dict, dict]:
    """The Integration side table, with a long label on the line it reads,
    and a sentence built with TEXT() from that line."""
    before, after = side_table()
    for sheet in (before["Deal"], after["Deal"]):
        sheet["A6"] = LONG
        sheet["E5"] = LONG
        sheet["J3"] = '="Amortization: "&TEXT(B6,"#,##0")'
    return before, after


def test_a_long_label_that_stayed_in_place_passes():
    assert len(LONG) == 42
    before, after = long_label_side_table()
    report = check_edit(_book(before), _book(after))
    assert _problems(before, after) == set()
    assert not findings(report, "references_not_updated")


def test_a_long_label_doesnt_hide_a_line_that_moved():
    # Integration inserted above the long-labelled line in the main table,
    # and the side table not updated: F5 reads the Integration line.
    before, _ = long_label_side_table()
    _, after = long_label_side_table()
    deal = after["Deal"]
    for i, name in enumerate(["Acquirer", "Target", "Interest", "Integration", LONG]):
        deal[f"A{3 + i}"], deal[f"B{3 + i}"], deal[f"H{3 + i}"] = name, f"=H{3 + i}*1", 100 * (i + 1)
    assert ("references_not_updated", "Deal!F5") in _problems(before, after)


def test_repeated_label_cases_are_compared_the_same_way_by_both_engines():
    import test_js_parity

    ids = {case[0] for case in test_js_parity._repeated_label_cases()}
    assert {"repeated_loans", "repeated_equal_loans", "repeated_totals", "repeated_unit",
            "long_label_in_place", "long_label_moved"} <= ids
