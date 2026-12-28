"""A formula that seems to have moved along its row into a new column must
read a cell through a reference whose column isn't fixed: that is what ties
it to its period. ``=10`` or ``=$B$9*10`` showing up alone in a new column
proves nothing, so the old cell's formula counts as removed.

A formula with only fixed references (a loan payoff, ``=-$B$17``) still
counts as moved when a formula from the same old column that does read its
period moved to the same new column.

Each case is a made-up plan: periods 1 to 5 in B to F, extended to 7 (H).
"""

from edit_check import check_edit
from test_core_layout import _book

_COLS = "BCDEFGH"


def plan(years: int, last: dict[int, str], at: str | None = None) -> dict:
    """``last`` gives formulas for the final column (or the column ``at``),
    by row; ``{col}`` stands for that column. Other rows hold values."""
    cells = {"A1": "Period", "A3": "Revenue", "A4": "Fee", "A5": "Payoff", "A9": "Rate", "B9": 0.1}
    for i, col in enumerate(_COLS[:years]):
        cells[f"{col}1"], cells[f"{col}3"] = i + 1, 100 + i
        for row in last:
            cells[f"{col}{row}"] = 0
    for row, formula in last.items():
        col = at or _COLS[years - 1]
        cells[f"{col}{row}"] = formula.format(col=col)
    return {"Plan": cells}


def fixed_alone():
    return plan(5, {4: "=$B$9*10"}), plan(7, {4: "=$B$9*10"})


def fixed_with_sibling():
    rows = {4: "={col}3*$B$9", 5: "=-$B$9"}
    return plan(5, rows), plan(7, rows)


def fixed_sibling_elsewhere():
    """The fee moved to H, the payoff to G: they didn't move together."""
    before = plan(5, {4: "={col}3*$B$9", 5: "=-$B$9"})
    after = plan(7, {4: "={col}3*$B$9", 5: "=-$B$9"})
    after["Plan"]["G5"], after["Plan"]["H5"] = "=-$B$9", 0
    return before, after


def fixed_siblings_only():
    rows = {4: "=$B$9*2", 5: "=-$B$9"}
    return plan(5, rows), plan(7, rows)


def mixed_reference():
    """``F$3`` fixes the row, not the column: it reads its own period."""
    rows = {4: "={col}$3*10"}
    return plan(5, rows), plan(7, rows)


def _by_location(before: dict, after: dict) -> dict:
    report = check_edit(_book(before), _book(after))
    return {
        f["location"]: (f["kind"], f["severity"], f.get("detail"))
        for f in report["findings"]
        if f["kind"] in {"formula_removed", "formula_replaced"}
    }


def test_a_formula_with_only_fixed_references_alone_in_a_new_column_is_removed():
    assert _by_location(*fixed_alone()) == {"Plan!F4": ("formula_replaced", "blocking", None)}


def test_a_fixed_formula_moves_with_a_formula_from_its_column():
    assert _by_location(*fixed_with_sibling()) == {
        "Plan!F4": ("formula_replaced", "review", "moved"),
        "Plan!F5": ("formula_replaced", "review", "moved"),
    }


def test_a_fixed_formula_that_went_to_another_column_than_its_neighbour_is_removed():
    assert _by_location(*fixed_sibling_elsewhere()) == {
        "Plan!F4": ("formula_replaced", "review", "moved"),
        "Plan!F5": ("formula_replaced", "blocking", None),
    }


def test_fixed_formulas_cannot_vouch_for_each_other():
    assert _by_location(*fixed_siblings_only()) == {
        "Plan!F4": ("formula_replaced", "blocking", None),
        "Plan!F5": ("formula_replaced", "blocking", None),
    }


def test_a_reference_with_a_free_column_reads_its_period():
    assert _by_location(*mixed_reference()) == {"Plan!F4": ("formula_replaced", "review", "moved")}


def test_the_cases_are_in_the_parity_run():
    from test_js_parity import _moved_column_cases

    assert {case[0] for case in _moved_column_cases()} == {
        "column_fixed_alone", "column_fixed_with_sibling", "column_fixed_sibling_elsewhere",
        "column_fixed_siblings_only", "column_mixed_reference",
    }
