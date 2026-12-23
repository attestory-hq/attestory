"""Small blocks of cells with a known lint effect, placed in separate slots.

Each snippet's expected findings come from the rule documentation
(docs/LINT.md), not from running Attestory: for each cell, the set of
(rule, kind, severity) it should get. Snippets sit in slots three blank
columns and rows apart, so they're independent: no rule should see one
through another.

Variants of one snippet share its layout and change one thing, so swapping
a variant for another is an escalation (warning -> error), a correction
(error -> none) or the reverse.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from openpyxl.utils import get_column_letter

# Lint rules on by default, less CALC001: generated workbooks are written by a
# script and save no formula results, so CALC001 lists every formula.
RULES = ["ERR001", "ERR002", "ERR004", "ERR005", "ERR006", "ERR007", "STR001", "REF001"]
SHEETS = ("Model", "Data")
SLOT_WIDTH, SLOT_HEIGHT = 7, 9  # 4 columns and 6 rows used, then 3 blank
SLOT_COLUMNS, SLOT_ROWS = 3, 3


@dataclass
class Block:
    cells: dict[str, object] = field(default_factory=dict)
    errors: set[str] = field(default_factory=set)  # refs typed as Excel errors
    expect: dict[str, set] = field(default_factory=dict)  # ref -> {(rule, kind, severity)}
    # What compare is documented to do when the edit introduces this block:
    # "fail" (docs/LINT.md "In edit checks", docs/EXCEL_AUDIT.md).
    compare: str | None = None


def _ref(col: int, row: int) -> str:
    return f"{get_column_letter(col)}{row}"


def _column(block: Block, col: int, row: int, values) -> None:
    column_values(block.cells, col, row, values)


def column_values(cells, col, row, values):
    for offset, value in enumerate(values):
        cells[_ref(col, row + offset)] = value


ERR5 = ("ERR005", "lookup_on_unsorted_data")


def lookup(col, row, keys, compare=None):
    block = Block(compare=compare)
    _column(block, col, row, keys)
    last = row + len(keys) - 1
    block.cells[_ref(col + 2, row)] = f"=MATCH(6,{_ref(col, row)}:{_ref(col, last)},1)"
    return block


def lookup_heading(col, row):
    """A heading above sorted numbers: a warning (LINT.md, ERR005)."""
    block = lookup(col, row, ["Rate", 2, 5, 8])
    block.expect[_ref(col + 2, row)] = {(*ERR5, "review")}
    return block


def lookup_unsorted(col, row):
    """The same heading above numbers out of order: an error; compare fails
    when an edit brings it in."""
    block = lookup(col, row, ["Rate", 2, 9, 8], compare="fail")
    block.expect[_ref(col + 2, row)] = {(*ERR5, "blocking")}
    return block


def lookup_sorted(col, row):
    return lookup(col, row, [2, 5, 8, 11])


def lookup_pair(col, row):
    """Two lookups in one formula, a heading-only one and an unsorted one:
    both findings, whichever comes first."""
    block = Block(compare="fail")
    _column(block, col, row, ["Rate", 2, 5, 8])
    _column(block, col + 1, row, [2, 9, 8, 11])
    a, b = f"{_ref(col, row)}:{_ref(col, row + 3)}", f"{_ref(col + 1, row)}:{_ref(col + 1, row + 3)}"
    block.cells[_ref(col + 3, row)] = f"=MATCH(6,{a},1)+MATCH(6,{b},1)"
    block.expect[_ref(col + 3, row)] = {(*ERR5, "review"), (*ERR5, "blocking")}
    return block


ERR7 = ("ERR007", "circular_reference")


def loop_if(col, row):
    """A formula using its own result only through an IF branch: a warning."""
    block = Block()
    block.cells[_ref(col, row)] = False
    block.cells[_ref(col + 1, row)] = f"=IF({_ref(col, row)},{_ref(col + 1, row)},0)"
    block.expect[_ref(col + 1, row)] = {(*ERR7, "review")}
    return block


def loop_firm(col, row):
    """A formula using its own result whatever happens: an error."""
    block = Block()
    block.cells[_ref(col, row)] = False
    block.cells[_ref(col + 1, row)] = f"={_ref(col + 1, row)}+1"
    block.expect[_ref(col + 1, row)] = {(*ERR7, "blocking")}
    return block


def loop_fixed(col, row):
    block = Block()
    block.cells[_ref(col, row)] = False
    block.cells[_ref(col + 1, row)] = "=1+1"
    return block


def _sums(col, row, formula):
    block = Block()
    _column(block, col, row, ["East", "West", "East", "North"])
    _column(block, col + 1, row, [12, 23, 34, 45])
    block.cells[_ref(col + 3, row)] = formula
    return block


def sumifs_misaligned(col, row):
    """Sum range one row below the criteria: an error (ERR001); compare fails
    when an edit brings it in."""
    a, b = get_column_letter(col), get_column_letter(col + 1)
    block = _sums(col, row, f'=SUMIFS({b}{row + 1}:{b}{row + 4},{a}{row}:{a}{row + 3},"East")')
    block.compare = "fail"
    block.expect[_ref(col + 3, row)] = {("ERR001", "ranges_misaligned", "blocking")}
    return block


def sumifs_aligned(col, row):
    a, b = get_column_letter(col), get_column_letter(col + 1)
    return _sums(col, row, f'=SUMIFS({b}{row}:{b}{row + 3},{a}{row}:{a}{row + 3},"East")')


def sumifs_apart(col, row):
    """Amounts in a block of their own below their regions, the same size: a
    layout, not a slip (LINT.md, ERR001). No finding."""
    a, b = get_column_letter(col), get_column_letter(col + 1)
    block = Block()
    _column(block, col, row, ["East", "West"])
    _column(block, col + 1, row + 4, [12, 23])
    block.cells[_ref(col + 3, row)] = f'=SUMIFS({b}{row + 4}:{b}{row + 5},{a}{row}:{a}{row + 1},"East")'
    return block


def _totals(col, row, total):
    block = Block()
    c = get_column_letter(col)
    _column(block, col, row, [20, 30, 40, 50])
    block.cells[f"{c}{row + 4}"] = f"=SUM({c}{row}:{c}{row + 3})"
    block.cells[f"{c}{row + 5}"] = total
    return block


def total_twice(col, row):
    """A total adding a subtotal and the cells it adds up: an error (ERR002);
    compare fails (subtotal counted twice)."""
    c = get_column_letter(col)
    block = _totals(col, row, f"=SUM({c}{row}:{c}{row + 4})")
    block.compare = "fail"
    block.expect[f"{c}{row + 5}"] = {("ERR002", "subtotal_counted_twice", "blocking")}
    return block


def total_once(col, row):
    c = get_column_letter(col)
    return _totals(col, row, f"=SUM({c}{row}:{c}{row + 3})")


def error_na(col, row):
    """#N/A shown: a warning (ERR006)."""
    block = Block()
    block.cells[_ref(col, row)] = "#N/A"
    block.errors.add(_ref(col, row))
    block.expect[_ref(col, row)] = {("ERR006", "error_shown", "review")}
    return block


def error_div(col, row):
    """#DIV/0! shown: an error (ERR006)."""
    block = Block()
    block.cells[_ref(col, row)] = "#DIV/0!"
    block.errors.add(_ref(col, row))
    block.expect[_ref(col, row)] = {("ERR006", "error_shown", "blocking")}
    return block


def _pattern(col, row, odd):
    block = Block()
    b = get_column_letter(col + 1)
    _column(block, col + 1, row, [10, 20, 30, 40, 50])
    for offset in range(5):
        factor = odd if offset == 2 else 2
        block.cells[_ref(col + 2, row + offset)] = f"={b}{row + offset}*{factor}"
    return block


def pattern_break(col, row):
    """One formula in a column of =B*2 that multiplies by 3: a warning (STR001)."""
    block = _pattern(col, row, 3)
    block.expect[_ref(col + 2, row + 2)] = {("STR001", "inconsistent_with_neighbours", "review")}
    return block


def pattern_kept(col, row):
    return _pattern(col, row, 2)


def sheet_in_text(col, row):
    """INDIRECT reading a sheet named in text: a warning (REF001)."""
    block = Block()
    block.cells[_ref(col, row)] = '=INDIRECT("Data!A1")'
    block.expect[_ref(col, row)] = {("REF001", "sheet_name_in_text", "review")}
    return block


SNIPPETS = {
    f.__name__: f
    for f in (
        lookup_heading, lookup_unsorted, lookup_sorted, lookup_pair, loop_if, loop_firm, loop_fixed,
        sumifs_misaligned, sumifs_aligned, sumifs_apart, total_twice, total_once, error_na, error_div,
        pattern_break, pattern_kept, sheet_in_text,
    )
}

# Same layout, one thing changed: (before, after).
ESCALATIONS = [("lookup_heading", "lookup_unsorted"), ("loop_if", "loop_firm"), ("error_na", "error_div")]
CORRECTIONS = [
    ("lookup_unsorted", "lookup_heading"), ("sumifs_misaligned", "sumifs_aligned"),
    ("total_twice", "total_once"), ("loop_firm", "loop_fixed"), ("pattern_break", "pattern_kept"),
]
ERRORS = [name for name in SNIPPETS if any(e[2] == "blocking" for es in SNIPPETS[name](1, 1).expect.values() for e in es)]
WARNINGS = [
    name for name in SNIPPETS
    if name not in ERRORS and any(e[2] == "review" for es in SNIPPETS[name](1, 1).expect.values() for e in es)
]
FAILS_COMPARE = [name for name in SNIPPETS if SNIPPETS[name](1, 1).compare == "fail"]


def slot_origin(slot: int) -> tuple[int, int]:
    """Top-left (column, row) of a slot: 3 across, 3 down."""
    return 1 + (slot % SLOT_COLUMNS) * SLOT_WIDTH, 1 + (slot // SLOT_COLUMNS) * SLOT_HEIGHT


def place(name: str, slot: int) -> Block:
    return SNIPPETS[name](*slot_origin(slot))
