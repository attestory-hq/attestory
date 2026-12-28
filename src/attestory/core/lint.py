"""Check one workbook on its own: mistakes that need no original to spot.

``audit`` compares an edited workbook with its original. ``lint`` reads a
single workbook and reports formulas that are wrong however they got there,
in the same plain language and report format. Each rule has a code:

- ERR001 ranges in a conditional sum or lookup that don't line up;
- ERR002 a total that adds up a subtotal and the cells it already adds up;
- ERR003 a typed number in a formula next to cell references (off by default);
- ERR004 a dynamic array blocked by other cells (#SPILL!);
- ERR005 an approximate lookup on data that isn't sorted;
- ERR006 a cell showing another Excel error (#REF!, #DIV/0!, ...);
- ERR008 a formula that refers to deleted cells (#REF!) but shows no error
  (off by default, experimental);
- STR001 a formula that breaks the pattern of its row or column;
- STR003 a column total that leaves out the numbers right above it (off by
  default, experimental);
- STR004 the same number typed into many different formulas on a sheet (off
  by default, experimental);
- STR002 numbers stored as text in a column of numbers (off by default,
  experimental: it can't yet tell a year or code typed in a heading from an
  amount);
- PERF001 volatile functions (INDIRECT, OFFSET, NOW, ...) (off by default).

Rules are chosen like Ruff's: ``select`` and ``ignore`` take codes or
prefixes ("ERR", "STR001", "ALL"). The rules reuse the audit's own analysis
(subtotals, neighbour patterns, match modes), so a finding means the same
thing in both.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass

from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils import column_index_from_string, get_column_letter

from attestory.core.align import (
    parse_reference,
    range_box,
    range_operands,
    relative_form,
    split_cell_id,
    split_operand,
)
from attestory.core.audit import (
    BLOCKING,
    INFO,
    REVIEW,
    AuditReport,
    Check,
    Evidence,
    Finding,
    _closing,
    _plain_spelling,
    as_written,
    cell_state,
    cells_text,
    form_at,
    formula_grid,
    inconsistency,
    make_finding,
    same_pattern_inputs,
)
from attestory.core.cycles import POSITION_ONLY, circular
from attestory.core.deadline import OutOfTime, limit, tick
from attestory.core.formulas import (
    LOCAL_NAME,
    argument_at,
    function_calls,
    inline_let,
    logical_literal,
    normalize_formula,
    replaced_references,
    tokens_of,
    translate,
)
from attestory.core.memo import TextCache
from attestory.core.reach import formula_inputs, names_by_key, split_location
from attestory.core.subtotals import (
    added_twice,
    double_count_data,
    double_counted,
    holds_a_number,
    plain_tokens,
    summed_ranges,
)
from attestory.core.values import looks_numeric
from attestory.core.workbook import Cell, WorkbookSnapshot


@dataclass(frozen=True)
class Rule:
    """A lint rule's metadata: the one source for every interface (the JS core's
    LINT_RULES is checked against it). The four properties are independent:

    - ``default``: whether it runs when no rules are selected;
    - ``maturity``: "stable", "experimental" (measured on few cases, may change)
      or "deprecated";
    - ``severities``: what its findings can be: "blocking", "review", "info";
    - ``required``: whether its check decides the outcome (a required check
      that fails makes the report FAIL; one that stops, INCOMPLETE).
    """

    code: str
    label: str
    category: str
    severities: tuple[str, ...]
    required: bool
    default: bool = True
    maturity: str = "stable"


_B, _R, _I = BLOCKING, REVIEW, INFO
RULES = (
    Rule("ERR001", "Ranges in conditional sums and lookups line up", "correctness", (_B,), True),
    Rule("ERR002", "Totals don't count a subtotal twice", "correctness", (_B, _R), True),
    Rule("ERR003", "No typed numbers next to cell references in formulas", "correctness", (_I,), True, default=False),
    Rule("ERR004", "Dynamic arrays aren't blocked (#SPILL!)", "correctness", (_B,), True),
    # Only a heading out of order above sorted keys: review.
    Rule("ERR005", "Approximate lookups use sorted data", "correctness", (_B, _R), True),
    # #N/A is often a deliberate "not found": review; other errors blocking.
    Rule("ERR006", "No cells show Excel errors", "correctness", (_B, _R), True),
    # With iterative calculation on, loops are usually deliberate: review.
    Rule("ERR007", "No circular references", "correctness", (_B, _R), True),
    Rule("ERR008", "No formulas refer to deleted cells behind a result", "correctness", (_B,), True,
         default=False, maturity="experimental"),
    # Works where it was written; wrong only where the other reading applies.
    Rule("ERR009", "Dates in formulas aren't typed as text", "correctness", (_R,), True),
    Rule("STR001", "Formulas follow the pattern of their row or column", "structure", (_R,), False),
    # Years, codes and footnote markers typed in headings read as amounts.
    Rule("STR002", "Columns of numbers hold no numbers stored as text", "structure", (_R,), False,
         default=False, maturity="experimental"),
    Rule("STR003", "Column totals include the numbers right above them", "structure", (_R, _I), False,
         default=False, maturity="experimental"),
    Rule("STR004", "Assumptions aren't typed into many formulas", "structure", (_I,), False,
         default=False, maturity="experimental"),
    Rule("PERF001", "No volatile functions", "performance", (_I,), False, default=False),
    Rule("PERF002", "Array calculations don't run over whole columns", "performance", (_I,), False, default=False),
    Rule("REF001", "Sheet names aren't typed as text in INDIRECT", "references", (_R,), False),
    # Coverage, not a problem: formulas without a saved result limit what can be
    # checked. Reported for information; never fails at any --fail-on level.
    Rule("CALC001", "Formulas have saved results", "coverage", (_I,), False),
    Rule("COMP001", "Functions work in Excel 2019 and earlier", "compatibility", (_I,), False, default=False),
)
RULE_BY_CODE = {rule.code: rule for rule in RULES}
RULE_CODES = tuple(rule.code for rule in RULES)

# Numbers too common in formulas to mean a hidden assumption: units,
# percentages, months, days and thousands.
_ORDINARY_NUMBERS = {"0", "1", "-1", "2", "12", "100", "365", "1000", "1000000"}
VOLATILE = ("INDIRECT", "OFFSET", "NOW", "TODAY", "RAND", "RANDBETWEEN")

# Functions older Excel versions don't have (they show #NAME?), by the first
# version that has them.
RECENT_FUNCTIONS = {
    **dict.fromkeys(
        ("XLOOKUP", "XMATCH", "FILTER", "SORT", "SORTBY", "UNIQUE", "SEQUENCE", "RANDARRAY", "LET"),
        "Excel 2021",
    ),
    **dict.fromkeys(
        ("LAMBDA", "MAP", "REDUCE", "SCAN", "MAKEARRAY", "BYROW", "BYCOL", "ISOMITTED", "TEXTSPLIT",
         "TEXTBEFORE", "TEXTAFTER", "VSTACK", "HSTACK", "TAKE", "DROP", "CHOOSECOLS", "CHOOSEROWS",
         "TOCOL", "TOROW", "WRAPROWS", "WRAPCOLS", "EXPAND", "ARRAYTOTEXT", "VALUETOTEXT", "IMAGE"),
        "Excel 2024",
    ),
    **dict.fromkeys(
        ("GROUPBY", "PIVOTBY", "PERCENTOF", "REGEXTEST", "REGEXEXTRACT", "REGEXREPLACE", "TRIMRANGE"),
        "Microsoft 365",
    ),
}
_VERSIONS = ("Excel 2021", "Excel 2024", "Microsoft 365")


# Every function a rule finds through _Parsed.calls: ERR001's paired ranges
# and INDEX/MATCH, ERR005's lookups, PERF001's volatile functions. A rule
# that looks for another function must add it here.
_CALLED = frozenset(
    {"SUMIFS", "AVERAGEIFS", "MAXIFS", "MINIFS", "COUNTIFS", "SUMIF", "AVERAGEIF", "INDEX", "MATCH",
     "VLOOKUP", "HLOOKUP", "LOOKUP", "SUMPRODUCT", *VOLATILE, *RECENT_FUNCTIONS}
)


class UnknownRuleError(ValueError):
    """A selected or ignored code matches no rule."""


def _matches(code: str, pattern: str) -> bool:
    return pattern == "ALL" or code.startswith(pattern)


def selected_rules(select=None, ignore=None) -> list[str]:
    """Rule codes to run: the default rules, or those ``select`` names, minus ``ignore``."""
    patterns = [p.strip().upper() for p in (select or []) + (ignore or []) if p.strip()]
    for pattern in patterns:
        if not any(_matches(code, pattern) for code in RULE_CODES):
            raise UnknownRuleError(f"No rule matches {pattern!r}. Rules: {', '.join(RULE_CODES)}.")
    chosen = (
        [code for code in RULE_CODES if any(_matches(code, p.strip().upper()) for p in select)]
        if select
        else [rule.code for rule in RULES if rule.default]
    )
    return [
        code for code in chosen
        if not any(_matches(code, p.strip().upper()) for p in ignore or [] if p.strip())
    ]


# ------------------------------------------------------------------ helpers


def _area(operand: str, own_sheet: str, snapshot: WorkbookSnapshot):
    """(sheet as named in the workbook, (col1, row1, col2, row2)) of a plain range or cell."""
    split = split_operand(operand)
    if split is None:
        return None
    sheet, reference = split
    parsed = parse_reference(reference)
    if parsed is None:
        return None
    box = range_box(parsed if len(parsed) == 2 else parsed * 2)
    if box is None:
        return None
    name = own_sheet
    if sheet is not None:
        name = next((s for s in snapshot.sheets if s.upper() == sheet), None)
        if name is None:
            return None
    return name, box


def _sheet_cells(snapshot: WorkbookSnapshot) -> dict[str, dict[tuple[int, int], Cell]]:
    grid: dict[str, dict[tuple[int, int], Cell]] = defaultdict(dict)
    for location, cell in snapshot.cells.items():
        sheet, _, ref = location.rpartition("!")
        position = split_cell_id(ref)
        if position:
            grid[sheet][position] = cell
    return grid


def _location(sheet: str, position: tuple[int, int]) -> str:
    return f"{sheet}!{get_column_letter(position[0])}{position[1]}"


def _formulas(snapshot: WorkbookSnapshot):
    for location, cell in snapshot.cells.items():
        if cell.formula:
            tick()
            yield location, location.rpartition("!")[0], cell


def _as_read(cell: Cell) -> str | None:
    """The cell's normalized formula, a LET's variables written out as what
    they hold (inline_let)."""
    if cell.formula and LOCAL_NAME in cell.formula.upper():
        return normalize_formula(inline_let(cell.formula))
    return cell.normalized_formula


class _Parsed:
    """Each formula's function calls and tokens, worked out once per lint."""

    def __init__(self):
        # Bounded by formula text, not formulas: a long formula's calls and
        # tokens take hundreds of KB (see memo).
        self.function_calls = TextCache()
        self.written_calls = TextCache()
        self.plain_tokens = TextCache()

    def calls(self, formula: str) -> list:
        """The formula's function calls, or [] when it calls none of the
        functions the rules look at (_CALLED): those needn't be tokenized.
        A LET's variables are written out as what they hold (inline_let)."""
        return self.function_calls.get(formula, lambda text: _calls_looked_at(inline_let(text)))

    def calls_as_written(self, formula: str) -> list:
        """The function calls as the formula spells them, LET included."""
        return self.written_calls.get(formula, _calls_looked_at)

    def tokens(self, formula: str) -> list:
        return self.plain_tokens.get(formula, lambda text: plain_tokens(text) or [])


def _calls_looked_at(formula: str) -> list:
    upper = formula.upper()
    if not any(f"{name}(" in upper for name in _CALLED):
        return []
    return function_calls(formula) or []


# ------------------------------------------------------------------ ERR001

# For each function: which arguments are ranges that must line up.
def _paired_ranges(name: str, arguments: list[str]) -> list[str]:
    if name in {"SUMIFS", "AVERAGEIFS", "MAXIFS", "MINIFS"}:
        return [arguments[0], *arguments[1::2]] if arguments else []
    if name == "COUNTIFS":
        return arguments[0::2]
    if name in {"SUMIF", "AVERAGEIF"} and len(arguments) >= 3 and arguments[2]:
        return [arguments[0], arguments[2]]
    return []


# Functions that work on each cell of a range on their own, so a range given
# to them in a FILTER's test is still tested row by row with the array:
# FILTER(B2:B9, ISNUMBER(SEARCH("x", A2:A9))). By argument (None: any).
_CELL_BY_CELL = {
    **dict.fromkeys(
        ("ISNUMBER", "ISTEXT", "ISNONTEXT", "ISBLANK", "ISERROR", "ISERR", "ISNA", "ISLOGICAL", "ISEVEN",
         "ISODD", "NOT", "LEFT", "RIGHT", "MID", "LEN", "UPPER", "LOWER", "PROPER", "TRIM", "CLEAN", "YEAR",
         "MONTH", "DAY", "WEEKDAY", "WEEKNUM", "ISOWEEKNUM", "HOUR", "MINUTE", "ABS", "ROUND", "ROUNDUP",
         "ROUNDDOWN", "INT", "TRUNC", "VALUE", "TEXT", "N", "EXACT", "SIGN", "MOD", "DATEVALUE", "IF",
         "IFERROR", "IFNA"),
        None,
    ),
    "SEARCH": {1}, "FIND": {1},  # the text searched, not the text looked for
}


def _tested_ranges(test: str) -> list[str]:
    """The ranges a FILTER's test reads row by row with its array: in the
    test itself, in parentheses or in functions that work cell by cell
    (_CELL_BY_CELL), as in (A2:A9="North")*(C2:C9>5). A range given to any
    other function (COUNTIF(list, A2:A9), MATCH(A2:A9, list, 0)) may be a
    list to look in, not rows to test, so it's left out."""
    try:
        tokens = tokens_of("=" + test)
    except TokenizerError:
        return []
    found = []
    stack: list[list] = []  # [function name or None for a parenthesis, argument index]
    for token in tokens:
        if token.subtype == "OPEN" and token.type in {"FUNC", "PAREN"}:
            name = token.value[:-1].upper().removeprefix("_XLFN.") if token.type == "FUNC" else None
            stack.append([name, 0])
        elif token.subtype == "CLOSE" and token.type in {"FUNC", "PAREN"}:
            if stack:
                stack.pop()
        elif token.type == "SEP" and token.subtype == "ARG" and stack:
            stack[-1][1] += 1
        elif token.type == "OPERAND" and token.subtype == "RANGE" and all(
            name is None or (name in _CELL_BY_CELL and (_CELL_BY_CELL[name] is None or arg in _CELL_BY_CELL[name]))
            for name, arg in stack
        ):
            found.append(token.value)
    return found


def _range_operands(formula: str) -> list[str]:
    try:
        return [t.value for t in tokens_of(formula) if t.type == "OPERAND" and t.subtype == "RANGE"]
    except TokenizerError:
        return []


_ROW_FIXED = re.compile(r"\$\d")
_COLUMN_FIXED = re.compile(r"\$[A-Za-z]")


def _fixed(text: str, across: bool) -> tuple[int, int]:
    """How many of a range's ends have their row fixed with $ (their column,
    ``across``), and how many ends it has: $K50:$K200 has no row fixed."""
    reference = text.rpartition("!")[2]
    ends = reference.split(":")
    pattern = _COLUMN_FIXED if across else _ROW_FIXED
    return sum(bool(pattern.search(end)) for end in ends), len(ends)


def _neighbour_reading(ranges, first, other, direction: str) -> bool:
    """Whether a range out of line is the neighbour of cells the formula also
    reads in line: the same columns (rows, across a row) as a range that
    starts and ends with ``first``, fixed with $ the same way.
    =FILTER(B3:B9, B3:B9<>B2:B8) keeps the rows that differ from the one
    above; =XLOOKUP(k, A8:A11, B7:B10) beside VLOOKUP(k, A8:B11, 2) reads
    the row before. Neither is a slip. A range that moved with a copy while
    the other kept its place (FILTER(B6:C38, $B$2:$B$34<=E6)) is reported."""
    sheet, box = first
    other_text, (other_sheet, (c1, r1, c2, r2)) = other
    across = direction in {"left", "right"}
    fixed = _fixed(other_text, across)
    for text, (on, (d1, s1, d2, s2)) in ranges:
        if on != other_sheet or on != sheet or _fixed(text, across) != fixed:
            continue
        if across and (d1, d2) == (box[0], box[2]) and s1 <= r1 and r2 <= s2:
            return True
        if not across and (s1, s2) == (box[1], box[3]) and d1 <= c1 and c2 <= d2:
            return True
    return False


def _aligned_arguments(name: str, arguments: list[str]) -> list[str]:
    """Modern functions' ranges that must line up row by row (column by
    column, across a row): XLOOKUP's lookup and return ranges, a FILTER's
    array and the ranges its test reads. The return range and the array may
    be several columns wide (rows tall)."""
    if name == "XLOOKUP" and len(arguments) >= 3:
        return [arguments[1], arguments[2]]
    if name == "FILTER" and len(arguments) >= 2:
        return [arguments[0], *_tested_ranges(arguments[1])]
    return []


def _unwrapped(argument: str) -> str:
    """The argument without parentheses around all of it: "((B3:B5))" is
    B3:B5. "(B3:B5)*2" and "(B3:B5)+(C3:C5)" are kept as they are, and a union
    or function call inside is still no plain range, so it's still skipped."""
    text = argument.strip()
    while text.startswith("(") and _closes_at_end(text):
        text = text[1:-1].strip()
    return text


def _closes_at_end(text: str) -> bool:
    """Whether the parenthesis that opens ``text`` closes at its last character
    (parentheses in quoted sheet names and text don't count)."""
    depth, quote = 0, None
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None  # a doubled quote closes and reopens
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index == len(text) - 1
    return False


def _sum_range_as_read(criteria, sum_range):
    """SUMIF and AVERAGEIF read their sum range from its top-left cell, as many
    rows and columns as the criteria range: SUMIF(A2:A4, k, B3) adds from B3:B5."""
    c1, r1, c2, r2 = criteria[1]
    sheet, (col, row, _, _) = sum_range
    return sheet, (col, row, col + c2 - c1, row + r2 - r1)


def _orientation(box) -> str | None:
    width, height = box[2] - box[0] + 1, box[3] - box[1] + 1
    if width == 1 and height > 1:
        return "column"
    if height == 1 and width > 1:
        return "row"
    if width > 1 and height > 1:
        return "block"
    return None


def _laid_out_apart(first, box, written, shape: str) -> bool:
    """Whether two ranges are a table laid out apart on purpose: as read, they
    cover no row in common (no column, when ``shape`` is "row"), and as
    written they're the same size. ``written`` holds both as written: SUMIF's
    sum range is read at the criteria's size, so B$2:D13 with B8:B13 is no
    layout but a copy that went wrong. A single cell there is SUMIF's own
    shorthand for a range of that size."""
    low, high = (0, 2) if shape == "row" else (1, 3)
    if max(first[low], box[low]) <= min(first[high], box[high]):
        return False

    def size(b):
        return b[2] - b[0], b[3] - b[1]

    return size(written[1]) in {size(written[0]), (0, 0)}


def _as_long(first, box, axis: str) -> bool:
    """Whether two ranges are as long as each other along the axis (rows,
    unless ``axis`` is "row"): XLOOKUP and FILTER show #VALUE! otherwise."""
    low, high = (0, 2) if axis == "row" else (1, 3)
    return first[high] - first[low] == box[high] - box[low]


def _apart_along(first, box, axis: str) -> bool:
    """Whether a column and a table (a row and a table, when ``axis`` is
    "row") are laid out apart on purpose: as long as each other along the
    axis, with no row (column) in common."""
    low, high = (0, 2) if axis == "row" else (1, 3)
    if max(first[low], box[low]) <= min(first[high], box[high]):
        return False
    return first[high] - first[low] == box[high] - box[low]


def _misalignments(areas, written=None, wide=False) -> list:
    """Each range that doesn't start on the same row (or column) as the first:
    (first range, other range, "start 1 row apart", offset, direction, other's
    area), in the order of the arguments. The offset is how many rows (or columns) the other range starts
    after the first; the direction is where each paired cell lies from the
    value it's matched with.

    Ranges of different sizes that start together still pair the right cells
    (SUMIF resizes its sum range; MATCH's positions still match INDEX's), so
    only an offset is reported.

    Ranges the same size on separate rows (columns, for ranges across a row)
    aren't compared: B3:B10 with A2:A9 is one row out, a slip; B10:B12 with
    A2:A4, below it or on another sheet, is a table laid out apart on purpose.
    ``written`` is each range's box as the formula writes it (default: as
    read); only SUMIF and AVERAGEIF read theirs at another size. With
    ``wide``, a column also lines up with a table several columns wide (a row
    with one several rows tall): XLOOKUP's return range, a FILTER's array;
    and only ranges as long as each other are compared.
    """
    (first_text, (_, first)), rest = areas[0], areas[1:]
    shape = _orientation(first)
    if shape is None:
        return []
    written = written or [area[1] for _, area in areas]
    found = []
    for index, (text, area) in enumerate(rest, 1):
        box = area[1]
        other = _orientation(box)
        if other == shape:
            if _laid_out_apart(first, box, (written[0], written[index]), shape):
                continue
            axis = shape
            if wide and not _as_long(first, box, axis):
                continue
        elif wide and {shape, other} in ({"column", "block"}, {"row", "block"}):
            # A column paired with a table several columns wide: rows line up.
            axis = "row" if "row" in {shape, other} else "column"
            if not _as_long(first, box, axis) or _apart_along(first, box, axis):
                continue
        else:
            continue
        if axis in {"column", "block"} and box[1] != first[1]:
            offset = box[1] - first[1]
            rows = abs(offset)
            how = f"start {rows} row{'s' if rows != 1 else ''} apart"
            found.append((first_text, text, how, rows, "below" if offset > 0 else "above", area))
        elif axis == "row" and box[0] != first[0]:
            offset = box[0] - first[0]
            cols = abs(offset)
            how = f"start {cols} column{'s' if cols != 1 else ''} apart"
            found.append((first_text, text, how, cols, "right" if offset > 0 else "left", area))
    return found


_LABEL_LENGTH = 40  # longer text isn't taken as a header
_LABEL_WALK = 10000  # filled cells looked at above (or before) a range
_LABEL_CHECKED = 50  # cells of the range compared with a label


def _range_label(snapshot: WorkbookSnapshot, area, across: bool) -> str | None:
    """The text label at the head of a range: the top cell of the filled cells
    just above a column range (to the left of a row range, when ``across``).

    None when that cell isn't short text, or when the same text is one of the
    range's first values (a value, not a header).
    """
    sheet, box = area
    step_col, step_row = (-1, 0) if across else (0, -1)
    col, row = box[0] + step_col, box[1] + step_row
    label = None
    for _ in range(_LABEL_WALK):
        if col < 1 or row < 1:
            break
        cell = snapshot.cells.get(f"{sheet}!{get_column_letter(col)}{row}")
        if cell is None or cell.value_type == "empty":
            break
        label = cell
        col, row = col + step_col, row + step_row
    if label is None or label.value_type != "text":
        return None
    text = str(label.value).strip()
    if not text or len(text) > _LABEL_LENGTH:
        return None
    for index in range(_LABEL_CHECKED):
        col, row = (box[0] + index, box[1]) if across else (box[0], box[1] + index)
        if col > box[2] or row > box[3]:
            break
        cell = snapshot.cells.get(f"{sheet}!{get_column_letter(col)}{row}")
        if cell is not None and cell.value_type == "text" and str(cell.value).strip().lower() == text.lower():
            return None
    return text


def _match_inside(argument: str, parsed: _Parsed) -> list[str] | None:
    """Read MATCH only when its position passes through unchanged."""
    text = _plain_spelling(argument.strip())
    if text[:6].upper() == "_XLFN.":
        text = text[6:]
    if text[:6].upper() != "MATCH(":
        return None
    end = _closing(text[5:])
    if end < 0:
        return None
    # MATCH(...)+(1) adjusts the position, while MATCH(...)+(0) does not.
    tail = text[end + 6:]
    if tail and (tail[0] not in "+-" or _unwrapped(tail[1:]) != "0"):
        return None
    calls = parsed.calls("=" + text[:end + 6])
    # Calls are listed as they close, so the outermost comes last.
    return calls[-1][1] if calls and calls[-1][0] == "MATCH" else None


def _misaligned_ranges(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """Ranges that don't line up. Copies of one formula on a sheet (the same
    form as Excel copies it) with the same misalignment are one finding, which
    lists each copy once, also when the formula repeats the call.

    Every range out of line in a call is checked: one finding per offset, so
    ranges out of line the same way are one finding, and one further out isn't
    hidden behind the first. Findings are listed by cell, then offset, not in
    the order the formula is written."""
    found: dict[tuple, list] = {}
    for location, sheet, cell in _formulas(snapshot):
        known: list = []

        def read_ranges(sheet=sheet, cell=cell, known=known):
            """The ranges the formula reads, worked out once and only if needed."""
            if not known:
                known.append([(t, a) for t in _range_operands(inline_let(cell.formula))
                              if (a := _area(t, sheet, snapshot)) is not None])
            return known[0]

        for name, arguments in parsed.calls(cell.formula):
            groups = []
            ranges = _paired_ranges(name, arguments)
            if ranges:
                groups.append((name, ranges))
            modern = _aligned_arguments(name, arguments)
            if len(modern) >= 2:
                groups.append((name, modern))
            if name == "INDEX" and len(arguments) >= 2:
                # INDEX(C2:C50, MATCH(k, A2:A50, 0)): the two ranges are read row by row.
                for index in (1, 2):
                    match = _match_inside(arguments[index], parsed) if index < len(arguments) else None
                    if match and len(match) >= 2:
                        groups.append(("INDEX/MATCH", [arguments[0], match[1]]))
            for function, texts in groups:
                areas = [(t, _area(_unwrapped(t), sheet, snapshot)) for t in texts]
                # Keep the anchor fixed. An opaque criterion cannot hide another known pair.
                if areas[0][1] is None:
                    continue
                areas = [pair for pair in areas if pair[1] is not None]
                if len(areas) < 2:
                    continue
                written = [area[1][1] for area in areas]
                if function in {"SUMIF", "AVERAGEIF"}:
                    areas[1] = (areas[1][0], _sum_range_as_read(areas[0][1], areas[1][1]))
                if function == "INDEX/MATCH" and _orientation(areas[0][1][1]) == "block":
                    continue  # a table read by row and column
                wide = function in {"XLOOKUP", "FILTER"}
                for first, other, how, count, direction, other_area in _misalignments(areas, written, wide):
                    if wide and (
                        _fixed(first, direction in {"left", "right"}) == _fixed(other, direction in {"left", "right"})
                        or _neighbour_reading(read_ranges(), areas[0][1], (other, other_area), direction)
                    ):
                        # Both fixed alike: a layout read on purpose a row out (a label
                        # beside its value) as often as a slip. Only one range that
                        # moved with a copy while the other kept its place is reported.
                        continue
                    at = split_cell_id(location.rpartition("!")[2])
                    shape = relative_form(cell.normalized_formula or "", *at, absolute=True) if at else location
                    copies = found.setdefault((sheet, shape, function, how, count, direction), [])
                    if copies and copies[-1][0] == location:
                        continue  # the same offset again in this formula: already listed
                    header = _range_label(snapshot, other_area, direction in {"left", "right"})
                    copies.append((location, cell, first, other, header, other_area))
    sheets = {name: index for index, name in enumerate(snapshot.sheets)}

    def place(group):
        (_, _, function, _, count, direction), copies = group
        other_sheet, box = copies[0][5]
        return (
            _sort_location(copies[0][0], snapshot), count, direction, function,
            sheets.get(other_sheet, len(sheets)), *box,
        )

    findings = []
    for (_, _, function, how, count, direction), copies in sorted(found.items(), key=place):
        location, cell, first, other, header, _ = copies[0]
        finding = make_finding(
            "ranges_misaligned", location, BLOCKING, after=cell_state(cell),
            range=first, references=[other], function=function, detail=how,
            count=count, direction=direction, header=header,
            locations=[copy[0] for copy in copies] if len(copies) > 1 else None,
        )
        # How far out of line, and which way: further apart is another mistake.
        finding.evidence = Evidence((function, count, direction))
        findings.append(finding)
    return findings


# ------------------------------------------------------------------ ERR002


def _subtotals_counted_twice(snapshot: WorkbookSnapshot) -> list[Finding]:
    formulas = {loc: inline_let(cell.formula) for loc, _, cell in _formulas(snapshot)}
    counted = double_counted(formulas, snapshot.cells)
    findings = []
    for location, pairs in counted.items():
        data = double_count_data(pairs, formulas)
        severity = REVIEW if data.get("detail") == "single_input" else BLOCKING
        findings.append(make_finding(
            "subtotal_counted_twice", location, severity,
            after=cell_state(snapshot.cells[location]), range=pairs[0][0], **data,
        ))
    # Sums that only add, and add some cells twice: a warning, since one
    # such cell may be meant to count double.
    sheets = {name.upper(): name for name in snapshot.sheets}
    for location, (subtotal, twice) in added_twice(formulas, set(counted)).items():
        if not any(holds_a_number(snapshot.cells, sheets.get(sheet), box) for sheet, box, _ in twice):
            continue  # empty or text cells: nothing is counted twice yet
        findings.append(make_finding(
            "cell_counted_twice", location, REVIEW, after=cell_state(snapshot.cells[location]),
            subtotal_locations=[subtotal] if subtotal else None, references=[text for _, _, text in twice],
        ))
    return findings


# ------------------------------------------------------------------ ERR003


def _typed_numbers(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    findings = []
    for location, _, cell in _formulas(snapshot):
        tokens = parsed.tokens(cell.formula)
        if not tokens:
            continue
        if not any(t.type == "OPERAND" and t.subtype == "RANGE" for t in tokens):
            continue  # =1+2 is a calculation, not an assumption hidden in a model
        numbers = []
        for i, token in enumerate(tokens):
            if token.type != "OPERAND" or token.subtype != "NUMBER":
                continue
            # Only numbers in arithmetic: not ROUND(x,2), VLOOKUP(...,3,FALSE)
            # or DATE(2026,1,1), whose numbers are settings, not assumptions.
            near = [tokens[j] for j in (i - 1, i + 1) if 0 <= j < len(tokens)]
            if not any(t.type == "OPERATOR-INFIX" and t.value in "+-*/^" for t in near):
                continue
            value = token.value
            if i > 0 and tokens[i - 1].type == "OPERATOR-PREFIX" and tokens[i - 1].value == "-":
                value = "-" + value
            if value.lstrip("+") not in _ORDINARY_NUMBERS:
                numbers.append(value)
        if numbers:
            findings.append(
                make_finding("number_in_formula", location, INFO, after=cell_state(cell), constants=numbers)
            )
    return findings


# ------------------------------------------------------------------ ERR004 / ERR006


def _spills(snapshot: WorkbookSnapshot) -> list[Finding]:
    return [
        make_finding("spill_blocked", location, BLOCKING, after=cell_state(cell))
        for location, cell in snapshot.cells.items()
        if cell.value_type == "error" and cell.value == "#SPILL!"
    ]


# Other spreadsheet writers can put diagnostic prose in an error cell.
_EXCEL_ERRORS = frozenset({
    "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA", "#SPILL!",
    "#CALC!", "#FIELD!", "#BLOCKED!", "#UNKNOWN!", "#CONNECT!", "#BUSY!", "#PYTHON!", "#TIMEOUT!",
    "#EXTERNAL!", "#DATA!", "#WATERMARK!",
})


def _errors(snapshot: WorkbookSnapshot) -> list[Finding]:
    """Cells showing an Excel error, one finding per sheet and error.

    #N/A is often a deliberate "not found", so it is worth a look rather than
    a problem; any other error is a problem. Each cell is put down to how it
    got its error, where that is certain from its own contents: a formula
    that uses a cell showing an error ("carried"), one that refers to deleted
    cells ("lost_reference") or no formula at all, the error typed or pasted
    as a value ("pasted"). The finding points at the first cell that doesn't
    only carry an error, where fixing starts.
    """
    unknown = []
    by_error: dict[tuple[str, str], list[str]] = defaultdict(list)
    for location, cell in snapshot.cells.items():
        if cell.value_type == "error" and cell.value != "#SPILL!":
            if str(cell.value).upper() not in _EXCEL_ERRORS:
                unknown.append(location)
                continue
            by_error[(location.rpartition("!")[0], str(cell.value))].append(location)
    causes = _error_causes(snapshot, [loc for locations in by_error.values() for loc in locations])
    findings = []
    for (sheet, error), locations in by_error.items():
        counts = defaultdict(int)
        for location in locations:
            if causes[location]:
                counts[causes[location]] += 1
        start = next((loc for loc in locations if causes[loc] != "carried"), locations[0])
        findings.append(
            make_finding(
                "error_shown", start, REVIEW if error == "#N/A" else BLOCKING,
                after=cell_state(snapshot.cells[start]), locations=locations, sheet=sheet,
                **({"causes": dict(sorted(counts.items()))} if counts else {}),
            )
        )
    if unknown:
        findings.append(make_finding(
            "error_shown", unknown[0], REVIEW, locations=unknown, detail="non_excel_error",
        ))
    return findings


def _error_causes(snapshot: WorkbookSnapshot, locations: list[str]) -> dict[str, str | None]:
    """For each error cell: "pasted", "lost_reference", "carried" or None
    (the error arises in the cell, or where it comes from can't be told)."""
    rows_by_column: dict[tuple[str, int], list[int]] = defaultdict(list)
    for location in locations:
        point = split_location(location)
        if point is not None:
            rows_by_column[(point[0], point[1])].append(point[2])
    columns: dict[str, list[int]] = defaultdict(list)
    for sheet, col in sorted(rows_by_column):
        rows_by_column[(sheet, col)].sort()
        columns[sheet].append(col)

    def shows_error(sheet: str, box, own) -> bool:
        c1, r1, c2, r2 = box
        present = columns.get(sheet, [])
        for col in present[bisect_left(present, c1) : bisect_right(present, c2)]:
            rows = rows_by_column[(sheet, col)]
            found = rows[bisect_left(rows, r1) : bisect_right(rows, r2)]
            if any((sheet, col, row) != own for row in found):
                return True
        return False

    sheets = {name.upper() for name in snapshot.sheets}
    names = names_by_key(snapshot)
    boxes: dict = {}
    causes: dict[str, str | None] = {}
    # No tick(): like the errors themselves, their causes are read from the
    # cells alone, so ERR006 finishes even when other rules run out of time.
    for location in locations:
        cell = snapshot.cells[location]
        if not cell.formula:
            causes[location] = "pasted"
            continue
        try:
            tokens = tokens_of(cell.formula)
        except TokenizerError:
            causes[location] = None
            continue
        if any(_deleted_reference(token) for token in tokens):
            causes[location] = "lost_reference"
            continue
        point = split_location(location)
        inputs = None if point is None else formula_inputs(
            point[0], cell.formula, sheets, names, set(), boxes, POSITION_ONLY
        )
        carried = any(shows_error(sheet, box, point) for sheet, box in inputs or ())
        causes[location] = "carried" if carried else None
    return causes


# ------------------------------------------------------------------ ERR008


def _deleted_reference(token) -> bool:
    """Whether a token is a reference Excel lost: #REF! on its own, after a
    sheet (Data!#REF!) or in another workbook ([1]Data!#REF!). Not "#REF!" as text."""
    if token.type != "OPERAND":
        return False
    value = token.value.upper()
    return (token.subtype == "ERROR" and value == "#REF!") or (
        token.subtype == "RANGE" and value.endswith("!#REF!")
    )


def _hidden_deleted_references(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """Formulas that still refer to #REF! (a cell, range or sheet they used was
    deleted, and Excel rewrote the reference) but show a result, because
    IFERROR, an ISERROR/ISNUMBER test or an IF branch not taken keeps the error
    out of it. Cells showing an error are ERR006's, formulas without a saved
    result CALC001's. Copies of one formula on a sheet are one finding."""
    found: dict[tuple, list[str]] = {}
    for location, sheet, cell in _formulas(snapshot):
        if cell.value_type in {"error", "empty"} or "#REF!" not in cell.formula.upper():
            continue
        if not any(_deleted_reference(token) for token in parsed.tokens(cell.formula)):
            continue
        at = split_cell_id(location.rpartition("!")[2])
        shape = relative_form(cell.normalized_formula or "", *at, absolute=True) if at else location
        found.setdefault((sheet, shape), []).append(location)
    return [
        make_finding(
            "deleted_reference_hidden", locations[0], BLOCKING,
            after=cell_state(snapshot.cells[locations[0]]),
            locations=locations if len(locations) > 1 else None,
        )
        for locations in found.values()
    ]


# ------------------------------------------------------------------ ERR007


def _circular(snapshot: WorkbookSnapshot) -> list[Finding]:
    """Formulas that depend on their own result, one finding per loop. With
    iterative calculation on, loops are usually deliberate: worth a look.

    Each loop is classed on its own (through IF results only, or not) before
    loops are grouped, and only loops of the same class are grouped: another
    formula's loop never changes how a loop is reported."""
    severity = REVIEW if snapshot.iterative_calculation else BLOCKING
    loops = circular(snapshot)
    # Cells in a loop that exists whichever way IF conditions go. A loop with
    # none of them runs only through IF branches: it matters only when the
    # conditions pick them, so it's worth a look rather than an error.
    firm = {cell for loop in circular(snapshot, through_if=False) for cell in loop} if loops else set()

    def only_through_if(cells) -> bool:
        return not any(cell in firm for cell in cells)

    # Formulas that each use their own result: one finding per sheet and class.
    own: dict[tuple[str, bool], list[str]] = defaultdict(list)
    for cells in loops:
        if len(cells) == 1:
            own[(cells[0].rpartition("!")[0], only_through_if(cells))].append(cells[0])
    # The same loop copied down (or across): one finding, with every copy.
    copies: dict[tuple, list[list[str]]] = {}
    for cells in loops:
        if len(cells) > 1:
            copies.setdefault((_loop_shape(snapshot, cells), only_through_if(cells)), []).append(cells)
    groups = [
        ([cell for loop in same for cell in loop], False, len(same), through_if)
        for (_, through_if), same in copies.items()
    ]
    groups += [(cells, True, 1, through_if) for (_, through_if), cells in own.items()]
    groups.sort(key=lambda group: _sort_location(group[0][0], snapshot))
    findings = []
    for cells, own_result, repeats, through_if in groups:
        findings.append(make_finding(
            "circular_reference", cells[0], REVIEW if through_if else severity,
            after=cell_state(snapshot.cells[cells[0]]), locations=cells,
            sheet=cells[0].rpartition("!")[0] if own_result or repeats > 1 else None,
            iterative=snapshot.iterative_calculation, own_result=own_result,
            repeats=repeats, through_if=through_if,
        ))
    return findings


def _loop_shape(snapshot: WorkbookSnapshot, cells: list[str]) -> tuple:
    """What a loop looks like wherever it is: its sheet, and each cell's
    offset from the first with its formula's position-independent form. A
    loop that spans sheets is its own shape."""
    sheet = cells[0].rpartition("!")[0]
    first = split_cell_id(cells[0].rpartition("!")[2])
    if first is None or any(cell.rpartition("!")[0] != sheet for cell in cells):
        return (tuple(cells),)
    shape = [sheet]
    for cell in cells:
        at = split_cell_id(cell.rpartition("!")[2])
        if at is None:
            return (tuple(cells),)
        form = relative_form(snapshot.cells[cell].normalized_formula or "", *at, absolute=True)
        shape.append((at[0] - first[0], at[1] - first[1], form))
    return tuple(shape)


# ------------------------------------------------------------------ CALC001


def _not_saved(snapshot: WorkbookSnapshot) -> list[Finding]:
    """Formulas saved without a result, one finding per sheet."""
    by_sheet: dict[str, list[str]] = defaultdict(list)
    for location, cell in snapshot.cells.items():
        if cell.uncalculated:
            by_sheet[location.rpartition("!")[0]].append(location)
    return [
        make_finding(
            "result_not_saved", locations[0], INFO,
            after=cell_state(snapshot.cells[locations[0]]), locations=locations, sheet=sheet,
        )
        for sheet, locations in by_sheet.items()
    ]


# ------------------------------------------------------------------ ERR005

# Function: (argument holding the data, argument holding the match mode,
# modes meaning "approximate, needs ascending data", "... descending").
_APPROXIMATE = {
    "VLOOKUP": (1, 3, {"", "TRUE", "1"}, set()),
    "HLOOKUP": (1, 3, {"", "TRUE", "1"}, set()),
    "MATCH": (1, 2, {"", "1", "TRUE"}, {"-1"}),  # TRUE is read as 1
    "LOOKUP": (1, None, {""}, set()),
}


_EPOCH = dt.datetime(1899, 12, 30)
_EPOCH_1904 = dt.datetime(1904, 1, 1)


def _serial(iso: str, date1904: bool = False) -> float | None:
    """The number Excel stores for a date-formatted cell the reader turned into
    an ISO date, time or date-time: the inverse of openpyxl's from_excel, in
    the workbook's date system, fractions (times of day) kept."""
    try:
        if "T" in iso or "-" in iso:
            moment = dt.datetime.fromisoformat(iso if "T" in iso or " " in iso else iso + "T00:00:00")
            days = (moment - (_EPOCH_1904 if date1904 else _EPOCH)).total_seconds() / 86400
            # from_excel reads 1900-system serials below 60 a day later (Excel
            # counts a 29 February 1900 that didn't exist): take that day back.
            return days - 1 if not date1904 and days < 61 else days
        clock = dt.time.fromisoformat(iso)
    except ValueError:
        return None
    return (clock.hour * 3600 + clock.minute * 60 + clock.second + clock.microsecond / 1e6) / 86400


def _order_key(cell: Cell, date1904: bool = False):
    """Excel's sort order for lookups: numbers (a date as the number stored, so
    formatting doesn't matter), then text (ignoring case), then TRUE/FALSE."""
    if cell.value_type == "number":
        return (0, cell.value)
    if cell.value_type == "date":
        serial = _serial(str(cell.value), date1904)
        return None if serial is None else (0, serial)
    if cell.value_type == "text":
        return (1, str(cell.value).lower())
    if cell.value_type == "bool":
        return (2, bool(cell.value))
    return None


def _line(cells: dict, axis: str, fixed: int, start: int, end: int, date1904: bool = False) -> list:
    """(position, sort key) of the filled cells of one column or row, in order."""
    if axis == "column":
        found = sorted((pos for pos in cells if pos[0] == fixed and start <= pos[1] <= end), key=lambda p: p[1])
    else:
        found = sorted(pos for pos in cells if pos[1] == fixed and start <= pos[0] <= end)
    keyed = [(pos, _order_key(cells[pos], date1904)) for pos in found]
    return [(pos, key) for pos, key in keyed if key is not None]


def _out_of_order(values: list, descending: bool) -> int | None:
    """Index of the first value out of order, or None when sorted."""
    for i in range(1, len(values)):
        before, now = values[i - 1], values[i]
        try:
            wrong = now > before if descending else now < before
        except TypeError:
            return i
        if wrong:
            return i
    return None


def _approximate_lookups(snapshot: WorkbookSnapshot, grid, parsed: _Parsed) -> list[Finding]:
    """Approximate lookups on data that isn't sorted. Lookups on one sheet into
    the same table with the same function, order and class are one finding:
    the fix (sort the table, or match exactly) is the same for each.

    Every lookup in a formula is checked, nested ones included, so one into
    sorted data, or with only a heading out of order, hides none after it.
    A formula with lookups into two tables is in two findings, listed in the
    same order however the formula is written; the same lookup twice is in
    one.

    Keys in Excel's order (numbers, text, FALSE, TRUE) are no finding. Else
    the order that counts is among the keys of the lookup value's type, since
    an approximate lookup skips keys of another type (see _lookup_class)."""
    found: dict[tuple, list] = {}
    lines: dict[tuple, list] = {}
    for location, sheet, cell in _formulas(snapshot):
        for name, arguments in parsed.calls(cell.formula):
            if name not in _APPROXIMATE:
                continue
            data, mode_at, ascending, descending = _APPROXIMATE[name]
            if mode_at is not None and mode_at < len(arguments) and not arguments[mode_at].strip():
                continue  # MATCH(k,A2:A9,) or VLOOKUP(k,T,2,): an empty argument is 0, exact
            mode = argument_at(arguments, mode_at) if mode_at is not None else ""
            if mode not in ascending | descending or data >= len(arguments):
                continue
            area = _area(_unwrapped(arguments[data]), sheet, snapshot)
            if area is None:
                continue
            data_sheet, (c1, r1, c2, r2) = area
            # VLOOKUP searches the first column, HLOOKUP the first row.
            if name == "VLOOKUP" or (name in {"MATCH", "LOOKUP"} and c1 == c2):
                key = (data_sheet, "column", c1, r1, r2)
            elif name == "HLOOKUP" or (name in {"MATCH", "LOOKUP"} and r1 == r2):
                key = (data_sheet, "row", r1, c1, c2)
            else:
                continue
            if key not in lines:
                lines[key] = _line(grid.get(data_sheet, {}), *key[1:], snapshot.date1904)
            keyed = lines[key]
            descend = mode in descending
            if _out_of_order([key for _, key in keyed], descend) is None:
                continue
            order = "descending" if descend else "ascending"
            wanted = _lookup_type(arguments[0] if arguments else "", sheet, snapshot)
            kind, key_type, (before, after), others = _lookup_class(keyed, descend, wanted)
            pair = [_location(data_sheet, before), _location(data_sheet, after)]
            others = [_location(data_sheet, at) for at in others]
            header = str(grid[data_sheet][keyed[0][0]].value) if kind == "heading" else None
            breaks = _breaks(data_sheet, keyed, descend)
            copies = found.setdefault((sheet, key, name, order, kind, key_type), [])
            if not copies or copies[-1][0] != location:  # the same lookup again in this formula
                copies.append((location, cell, arguments[data], pair, header, breaks, others))
    findings = []
    sheets = {name: index for index, name in enumerate(snapshot.sheets)}
    kinds = {"unsorted": 0, "heading": 1, "mixed": 2}

    def place(group):
        (_, (data_sheet, *line), name, order, kind, key_type), copies = group
        return (
            _sort_location(copies[0][0], snapshot), sheets.get(data_sheet, len(sheets)), *line, name, order,
            kinds[kind], key_type or "",
        )

    for (_, _, name, order, kind, key_type), copies in sorted(found.items(), key=place):
        location, cell, data_range, pair, header, breaks, others = copies[0]
        finding = make_finding(
            # Keys of the lookup's type out of order: an error. Only other
            # types out of Excel's order (a heading above the keys, text the
            # lookup skips): worth a look, Excel usually still finds the row.
            "lookup_on_unsorted_data", location, BLOCKING if kind == "unsorted" else REVIEW,
            after=cell_state(cell), range=data_range, references=pair, function=name, detail=order,
            header=header, locations=[copy[0] for copy in copies] if len(copies) > 1 else None,
            key_type=_KEY_TYPES.get(key_type), others=others, lookup_class=kind,
            other_types=sorted({_KEY_TYPES[_order_key(snapshot.cells[at], snapshot.date1904)[0]] for at in others}),
            numbers_as_text=bool(others) and all(
                looks_numeric(snapshot.cells[cell_at].value) for cell_at in others
            ),
        )
        # Every place the keys go out of order, not only the first.
        finding.evidence = Evidence((name, order), breaks)
        findings.append(finding)
    return findings


def _breaks(sheet: str, keyed: list, descending: bool) -> frozenset:
    """Each pair of neighbouring keys out of order, as (cell, next cell)."""
    found = set()
    for i in range(1, len(keyed)):
        before, now = keyed[i - 1][1], keyed[i][1]
        try:
            wrong = now > before if descending else now < before
        except TypeError:
            wrong = True
        if wrong:
            found.add((_location(sheet, keyed[i - 1][0]), _location(sheet, keyed[i][0])))
    return frozenset(found)


_KEY_TYPES = {0: "number", 1: "text", 2: "boolean"}  # _order_key's first item
_NUMBER_LITERAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _lookup_type(argument: str, sheet: str, snapshot: WorkbookSnapshot) -> int | None:
    """The type of the value a lookup looks up, as _order_key's first item
    (0 number or date, 1 text, 2 TRUE/FALSE), when the formula shows it: a
    typed value, or one cell with a value. None for an expression, an empty
    or uncalculated cell, or an error."""
    text = argument.strip()
    if logical_literal(text) in {"TRUE", "FALSE"}:
        return 2
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return 1
    if _NUMBER_LITERAL.fullmatch(text):
        return 0
    area = _area(text, sheet, snapshot) if text else None
    if area is None or area[1][0] != area[1][2] or area[1][1] != area[1][3]:
        return None
    cell = snapshot.cells.get(_location(area[0], area[1][:2]))
    key = _order_key(cell, snapshot.date1904) if cell is not None else None
    return key[0] if key is not None else None


def _lookup_class(keyed: list, descending: bool, wanted: int | None):
    """What's out of order in keys that aren't in Excel's order:
    (kind, key type, pair of positions to name, positions of keys of other types).

    An approximate lookup compares the value it looks up with keys of its own
    type and skips the others (Excel's LOOKUP(9.99E+307, A:A) idiom relies on
    this), so the order that counts is among those. ``wanted`` is the lookup
    value's type; when it can't be told, the keys' own main type counts, and
    with no main type (as many text keys as numbers) nothing can be said.

    - "unsorted": keys of that type out of order (the pair is the first two).
    - "heading": they're in order, and the others are text at the top that
      doesn't look like numbers: a heading kept in the range.
    - "mixed": they're in order, and the others are among them, look like
      numbers, are TRUE/FALSE, or the type can't be told.
    """
    keys = [key for _, key in keyed]
    wrong = _out_of_order(keys, descending)
    first = (keyed[wrong - 1][0], keyed[wrong][0])
    if wanted is None:
        counts: dict[int, int] = {}
        for key in keys:
            counts[key[0]] = counts.get(key[0], 0) + 1
        most = max(counts.values())
        leaders = [kind for kind, count in counts.items() if count == most]
        wanted = leaders[0] if len(leaders) == 1 else None
    if wanted is None:
        return "mixed", None, first, []
    same = [(at, key) for at, key in keyed if key[0] == wanted]
    wrong = _out_of_order([key for _, key in same], descending)
    if wrong is not None:
        return "unsorted", wanted, (same[wrong - 1][0], same[wrong][0]), []
    others = [index for index, (_, key) in enumerate(keyed) if key[0] != wanted]
    on_top = others == list(range(len(others)))
    text = all(keyed[index][1][0] == 1 and not looks_numeric(keyed[index][1][1]) for index in others)
    kind = "heading" if on_top and text else "mixed"
    return kind, wanted, first, [keyed[index][0] for index in others]


# ------------------------------------------------------------------ STR001


def _close_edit(expected, actual):
    """At least 60% token similarity after translating to the same cell.
    Bound the longest common subsequence work. Keep uncertain long formulas.
    """
    if max(len(expected), len(actual)) > 64:
        return True
    scores = [0] * (len(actual) + 1)
    for left in expected:
        previous = 0
        for i, right in enumerate(actual, 1):
            match = (left.type, left.subtype, left.value) == (right.type, right.subtype, right.value)
            previous, scores[i] = scores[i], previous + 1 if match else max(scores[i], scores[i-1])
    return 10 * scores[-1] >= 3 * (len(expected) + len(actual))


def _lone_slip(left, right):
    """Shapes of a slip worth showing even beside only two neighbours: some of
    the expected inputs and nothing else (=H405 where =G405*H405 was
    expected, =200*CMF for =Y$8*$N56*CMF), a large typed adjustment
    (=Data!B9-137200), or a single link one row or column off (=H28 for =I28).
    """
    def ref(token):
        return token.value.replace("$", "").upper()

    mine = {ref(t) for t in right if t.subtype == "RANGE"}
    theirs = {ref(t) for t in left if t.subtype == "RANGE"}
    if mine and mine < theirs:
        return True
    if any(t.subtype == "NUMBER" and float(t.value) >= 1000
           and all(u.value != t.value for u in left) for t in right):
        return True
    if len(left) == len(right) == 1 and left[0].subtype == right[0].subtype == "RANGE":
        sheet, _, cell = ref(left[0]).rpartition("!")
        other_sheet, _, other = ref(right[0]).rpartition("!")
        a, b = split_cell_id(cell), split_cell_id(other)
        return sheet == other_sheet and a is not None and b is not None and abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1
    return False


def _short_pattern(expected, actual, cells, cache, position, neighbours, pattern):
    """Lint has no edit history. Require extra evidence for a pair alone."""
    left, right = plain_tokens(expected), plain_tokens(actual)
    if not left or not right:
        return True
    if not any(t.subtype == "RANGE" for t in right):
        return _plain_spelling(actual[1:].upper()) not in {"0", "NA()", "TRUE()", "FALSE()", "TRUE", "FALSE"}
    if _lone_slip(left, right):
        return True

    def link(token):
        if token.subtype != "RANGE":
            return False
        ref = token.value.rpartition("!")[2]
        parsed = parse_reference(ref)
        return parsed and len(parsed) == 1 and parsed[0][0] == "cell"

    x, y = position
    long_run = False
    for col, row in neighbours:
        dx, dy = col - x, row - y
        if abs(dx) + abs(dy) != 1:
            continue
        third = x + 3 * dx, y + 3 * dy
        if (x + 2 * dx, y + 2 * dy) in neighbours and third in cells and form_at(cells, third, cache) == pattern:
            long_run = True
            break

    if len(left) != 1 or not link(left[0]):
        # At an edge the normal window stops at two. Keep an unexpected
        # calculation or an exact dropped operand beside a longer run.
        if long_run and (len(right) > 1 or any(t.value == right[0].value for t in left)):
            return True
        if _close_edit(left, right):
            return True
        # An alternating series gives independent evidence two positions away.
        x, y = position
        alternate = [(2 * col - x, 2 * row - y) for col, row in neighbours]
        return (all(at in cells for at in alternate)
                and alternate[0][0] + alternate[1][0] == 2 * x
                and alternate[0][1] + alternate[1][1] == 2 * y
                and form_at(cells, alternate[0], cache) == form_at(cells, alternate[1], cache))

    # A multiplication replacing a fixed input is also a structural change.
    if "$" in left[0].value and any(t.value == "*" for t in right):
        return True
    if not link(right[0]) or not (len(right) == 1 or (
        len(right) == 3 and right[1].value in {"+", "-"} and right[2].subtype == "NUMBER"
    )):
        return False
    return long_run


def _broken_patterns(snapshot: WorkbookSnapshot) -> list[Finding]:
    """Formulas that break the pattern of their row or column.

    Not reported: a cell that matches a neighbour across the other way (a
    column of a table whose columns differ by design), also past one blank
    spacer row or column; one whose neighbours' pattern can't be written at
    its place; one that starts or ends a run of its own formula, which the
    pattern doesn't come back after (a change of structure, such as an extra
    term from one month on, not a lone slip); one in a line that alternates
    two formulas (the cell two away has its formula); one that, like its
    neighbours, reads no cell (=24000/4 beside =0/4): numbers typed as
    formulas, with no pattern to copy; one that seeds a series whose
    formulas read the cell before them (=+D10 then =+E10 after a first
    value the series can't compute from itself); a date in a series of
    dates that steps by another number of days (+3 over a weekend); one
    that the next formula past a blank cell on the far side follows (two
    blocks of one line, the cell in line with the second); and one whose
    line across breaks the same neighbours the same way (a whole row that
    reads its own column, where the rows above and below read another).
    """
    grid = formula_grid(snapshot.cells)
    forms: dict[str, dict] = defaultdict(dict)
    breaks: dict[tuple, list] = {}
    for location, sheet, cell in _formulas(snapshot):
        position = split_cell_id(location.rpartition("!")[2])
        if position is None or not cell.normalized_formula:
            continue
        cells, cache = grid.get(sheet, {}), forms[sheet]
        mismatch = inconsistency(cells, sheet, position, cell, cache)
        if mismatch is None:
            continue
        pattern, neighbours = mismatch
        across = [(0, -1), (0, 1)] if neighbours[0][1] == position[1] else [(-1, 0), (1, 0)]
        own = cache.get(position)
        if any(_matches_across(snapshot, sheet, cells, cache, position, step, own) for step in across):
            continue
        if _starts_a_run(cells, cache, position, neighbours, own, pattern):
            continue
        if _alternates(cells, cache, position, neighbours, own):
            continue
        if _seeds_a_series(cells, cache, position, neighbours, pattern):
            continue
        if _date_step(cell, own, pattern, position, neighbours):
            continue
        if _follows_past_gap(snapshot, sheet, cells, cache, position, neighbours, own):
            continue
        if any(_line_breaks_too(snapshot, sheet, cells, cache, position, step, neighbours) for step in across):
            continue
        nearest = min(neighbours, key=lambda at: abs(at[0] - position[0]) + abs(at[1] - position[1]))
        source = snapshot.cells[_location(sheet, nearest)]
        expected = translate(
            source.formula, f"{get_column_letter(nearest[0])}{nearest[1]}", location.rpartition("!")[2]
        )
        if expected is None:
            continue
        if "#REF!" in expected.upper() or same_pattern_inputs(normalize_formula(expected), cell.normalized_formula, sheet, snapshot.cells):
            continue
        if not range_operands(cell.normalized_formula) and not range_operands(normalize_formula(expected)):
            continue  # typed values written as formulas (=24000/4 beside =0/4): no pattern to copy
        if len(neighbours) == 2 and not _short_pattern(
            expected, cell.formula, cells, cache, position, neighbours, pattern
        ):
            continue
        dropped, numbers = replaced_references(normalize_formula(expected), cell.normalized_formula)
        key = (
            sheet, bool(dropped), own,
            relative_form(normalize_formula(expected), *position, absolute=True),
            tuple(dropped), tuple(numbers),
        )
        breaks.setdefault(key, []).append((location, cell, expected, neighbours, dropped, numbers))
    # Cells that break their pattern the same way (same formula and expected
    # formula, wherever they are) are one finding: a workbook can have hundreds.
    # Always to review, even when the cell has a typed number where its
    # neighbours use an input: on its own a workbook can't tell a slip from a
    # deliberate exception (a waived fee, a fixed rate). Compare blocks it only
    # when an edit made the swap (audit's _neighbour_findings).
    findings = []
    for (sheet, *_), cells in breaks.items():
        location, cell, expected, neighbours, dropped, numbers = cells[0]
        findings.append(
            make_finding(
                "inconsistent_with_neighbours", location, REVIEW,
                after=cell_state(cell), expected=expected, range=cells_text(neighbours),
                references=as_written(dropped, expected) if dropped else None,
                constants=numbers or None,
                locations=[at for at, *_ in cells] if len(cells) > 1 else None,
                sheet=sheet if len(cells) > 1 else None,
            )
        )
    return findings


def _starts_a_run(cells, cache, position, neighbours, own, pattern) -> bool:
    """Whether the cell starts (or ends) a run of its own formula rather than
    breaking its neighbours' pattern on its own: the neighbours that set the
    pattern are on one side, the next cell on the other side has the cell's
    form, and past that run the pattern doesn't come back. Where it does
    come back (=A+B, =C, =C, =A+B) the run is an island and still reported."""
    axis = 0 if neighbours[0][1] == position[1] else 1
    sides = {(at[axis] > position[axis]) - (at[axis] < position[axis]) for at in neighbours}
    if len(sides) != 1:
        return False
    step = [0, 0]
    step[axis] = -sides.pop()
    at = (position[0] + step[0], position[1] + step[1])
    if at not in cells or form_at(cells, at, cache) != own:
        return False
    while at in cells and form_at(cells, at, cache) == own:
        at = (at[0] + step[0], at[1] + step[1])
    return not (at in cells and _plain_spelling(form_at(cells, at, cache)) == _plain_spelling(pattern))


def _axis_step(position, neighbours) -> tuple[int, int]:
    """The unit step along the line the neighbours set the pattern on."""
    return (0, 1) if neighbours[0][0] == position[0] else (1, 0)


def _ahead(position, at, step) -> bool:
    """Whether ``at`` comes after ``position`` along ``step``."""
    return (at[0] - position[0]) * step[0] + (at[1] - position[1]) * step[1] > 0


def _reads_previous(form: str, step: tuple[int, int]) -> bool:
    """Whether a position-independent form reads the cell just before it on
    the line (R[0]C[-1] along a row, R[-1]C[0] down a column), on its own
    sheet and on its own, not as a corner of a range."""
    previous = f"R[{-step[1]}]C[{-step[0]}]"
    return re.search(r"(?<![!\]\w:])" + re.escape(previous) + r"(?![\w:])", form, re.ASCII) is not None


def _seeds_a_series(cells, cache, position, neighbours, pattern) -> bool:
    """Whether the cell starts a series whose formulas read the cell before
    them (=+D10, =+E10 after it; =+C16+D14 after =+C10+C14): the neighbours
    that set the pattern all follow it, and the cell before it is not part of
    the series, so the pattern there would read a different block."""
    step = _axis_step(position, neighbours)
    if not all(_ahead(position, at, step) for at in neighbours) or not _reads_previous(pattern, step):
        return False
    before = (position[0] - step[0], position[1] - step[1])
    return not (
        before in cells and _plain_spelling(form_at(cells, before, cache)) == _plain_spelling(pattern)
    )


# A typed number in a position-independent form: not part of R[-1]C[0] or R3C2.
_NUMBER = re.compile(r"(?<![\w\[.\-])\d+(?:\.\d+)?(?![\w\].])", re.ASCII)


def _date_step(cell, own, pattern, position, neighbours) -> bool:
    """Whether the cell is a date in a series of dates (each reads the date
    before it) that steps by another number of days: =+A9+3 among =+A8+1
    skips a weekend. The formulas differ only in their typed numbers."""
    if cell.value_type != "date":
        return False
    step = _axis_step(position, neighbours)
    if not (_reads_previous(own, step) and _reads_previous(pattern, step)):
        return False
    return _NUMBER.sub("#", _plain_spelling(own)) == _NUMBER.sub("#", _plain_spelling(pattern))


def _follows_past_gap(snapshot, sheet, cells, cache, position, neighbours, own) -> bool:
    """Whether, on the side away from the neighbours that set the pattern,
    the next formula past one blank cell has the cell's form: the line is two
    blocks, and the cell is in line with the second (=SUM(G7:G32) beside
    =SUM(I7:I32) past a blank column, where E and F sum one row more)."""
    step = _axis_step(position, neighbours)
    sides = {_ahead(position, at, step) for at in neighbours}
    if len(sides) != 1:
        return False
    away = -1 if sides.pop() else 1
    gap = (position[0] + away * step[0], position[1] + away * step[1])
    if gap in cells or min(gap) < 1 or _location(sheet, gap) in snapshot.cells:
        return False
    at = (gap[0] + away * step[0], gap[1] + away * step[1])
    return at in cells and form_at(cells, at, cache) == own


def _line_breaks_too(snapshot, sheet, cells, cache, position, step, neighbours) -> bool:
    """Whether the next formula across (past one blank spacer) breaks the
    pattern of the cells across from the cell's own neighbours: the whole
    line across differs from the lines beside it, a different kind of row
    (or column), not a lone slip."""
    at = (position[0] + step[0], position[1] + step[1])
    if at not in cells:
        if min(at) < 1 or _location(sheet, at) in snapshot.cells:
            return False
        at = (at[0] + step[0], at[1] + step[1])
    if at not in cells:
        return False
    theirs = inconsistency(cells, sheet, at, cells[at], cache)
    if theirs is None:
        return False
    # Only a line that breaks the pattern there too, not one excused there
    # (alternating formulas, a run that starts).
    other = form_at(cells, at, cache)
    if _starts_a_run(cells, cache, at, theirs[1], other, theirs[0]) or _alternates(
        cells, cache, at, theirs[1], other
    ):
        return False
    shift = (at[0] - position[0], at[1] - position[1])
    return sorted(theirs[1]) == sorted((n[0] + shift[0], n[1] + shift[1]) for n in neighbours)


def _alternates(cells, cache, position, neighbours, own) -> bool:
    """Whether the line alternates two formulas (amount, change, amount,
    change): the cell two (or four) away on either side has the cell's form,
    and the one just before it a different form. Four away, so that a slip
    two away doesn't hide the alternation from its neighbours; then the
    cells one and two away must differ too, or the three between are one
    run of another formula (an exception every fourth row, not alternation)."""
    axis = 0 if neighbours[0][1] == position[1] else 1
    plain = _plain_spelling(own)
    for side in (-1, 1):
        for distance in (2, 4):
            near, far = list(position), list(position)
            near[axis] += side * (distance - 1)
            far[axis] += side * distance
            near, far = tuple(near), tuple(far)
            if (
                near in cells and far in cells
                and _plain_spelling(form_at(cells, far, cache)) == plain
                and _plain_spelling(form_at(cells, near, cache)) != plain
            ):
                if distance == 4:
                    one, two = list(position), list(position)
                    one[axis] += side
                    two[axis] += 2 * side
                    one, two = tuple(one), tuple(two)
                    if one not in cells or two not in cells or _plain_spelling(
                        form_at(cells, one, cache)
                    ) == _plain_spelling(form_at(cells, two, cache)):
                        continue
                return True
    return False


def _matches_across(snapshot, sheet, cells, cache, position, step, own) -> bool:
    """Whether the next formula cell across from ``position`` in ``step`` has
    the cell's form: the adjacent cell, or the one after it when the adjacent
    cell is blank (a spacer between two parallel blocks)."""
    at = (position[0] + step[0], position[1] + step[1])
    if at not in cells:
        if min(at) < 1 or _location(sheet, at) in snapshot.cells:
            return False
        at = (at[0] + step[0], at[1] + step[1])
    return at in cells and form_at(cells, at, cache) == own


# ------------------------------------------------------------------ STR002


def _text_numbers(snapshot: WorkbookSnapshot, grid) -> list[Finding]:
    """Typed text that reads as a number, in a column that is mostly numbers.

    Such a cell drops out of SUM and most arithmetic without an error. Text
    with a leading zero ("00123") is an identifier, not a number, and isn't
    reported; neither are columns with fewer than three numbers. Only text
    in a block of numbers is reported: its unbroken run of cells in the
    column (up to the first empty cell above and below) holds a number. A
    heading or a note set apart from the numbers by an empty cell ("2001",
    "(4)") is not an amount a SUM of the block would cover.
    """
    findings = []
    for sheet, cells in grid.items():
        columns: dict[int, list] = defaultdict(list)
        for position, cell in cells.items():
            tick()
            columns[position[0]].append((position, cell))
        for _, column in sorted(columns.items()):
            numbers = sum(1 for _, c in column if c.value_type == "number")
            texts = [
                position for position, c in column
                if not c.formula and c.value_type == "text" and looks_numeric(c.value)
                and not (str(c.value).strip().startswith("0") and len(str(c.value).strip()) > 1
                         and str(c.value).strip()[1:2].isdigit())
            ]
            # Whether the column is mostly numbers counts every such text cell;
            # those set apart from the numbers are then not reported.
            if texts and numbers >= 3 and numbers >= 2 * len(texts):
                blocks = _blocks_with_numbers(column)
                texts = [p for p in texts if blocks[p[1]]]
            if texts and numbers >= 3 and numbers >= 2 * len(texts):
                texts.sort(key=lambda p: p[1])
                first = snapshot.cells[_location(sheet, texts[0])]
                findings.append(
                    make_finding(
                        "numbers_stored_as_text", _location(sheet, texts[0]), REVIEW,
                        after=cell_state(first), locations=[_location(sheet, p) for p in texts],
                    )
                )
    return findings


def _blocks_with_numbers(column: list) -> dict[int, bool]:
    """For each row of a column's cells, whether its unbroken run of cells
    (no empty cell between them) holds a number."""
    rows = sorted((position[1], cell.value_type == "number") for position, cell in column)
    out: dict[int, bool] = {}
    run: list[int] = []
    has_number = False
    for index, (row, is_number) in enumerate(rows):
        if run and row != run[-1] + 1:
            out.update(dict.fromkeys(run, has_number))
            run, has_number = [], False
        run.append(row)
        has_number = has_number or is_number
        if index == len(rows) - 1:
            out.update(dict.fromkeys(run, has_number))
    return out


# ------------------------------------------------------------------ STR003

_COLUMN_SUM = re.compile(r"^SUM\(\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)\)$")


def _number_text(value) -> str:
    """A number as the message shows it: 480, not 480.0."""
    number = float(value)
    return str(int(number)) if number.is_integer() else repr(number)


def _lines_like(cells, summed, gap) -> bool:
    """Whether every cell of ``gap`` is a formula built like the one at
    ``summed`` (the last cell a total adds up): rows of the same kind."""
    last = cells[summed]
    if not last.is_formula or not last.normalized_formula:
        return False
    form = relative_form(last.normalized_formula, *summed, absolute=True)
    return all(
        cells[p].is_formula and cells[p].normalized_formula
        and relative_form(cells[p].normalized_formula, *p, absolute=True) == form
        for p in gap
    )


def _holds_total_above(cells, col: int, row: int) -> bool:
    """Whether the cell at (col, row) holds the sum of the unbroken run of two
    or more numbers right above it (a total typed or pasted as a value):
    adding it into another total would count those rows twice."""
    cell = cells.get((col, row))
    if cell is None or cell.value_type != "number" or float(cell.value) == 0:
        return False
    above, r = [], row - 1
    while (other := cells.get((col, r))) is not None and other.value_type == "number":
        above.append(float(other.value))
        r -= 1
    return len(above) >= 2 and math.isclose(float(cell.value), sum(above), rel_tol=1e-9, abs_tol=0.005)


def _totals_short(snapshot: WorkbookSnapshot, grid) -> list[Finding]:
    """Column totals =SUM(Xa:Xb) that stop one or two rows short of the total,
    where the rows between hold typed numbers. Excel doesn't extend a total's range to
    a row inserted (or filled in) right above the total, so those amounts are
    left out without an error.

    Rows between that hold formulas count too when each is built like the
    last row the total adds up (=B10*C10 under =B9*C9): the same kind of line,
    added after the total was written.

    Not reported: a total whose neighbour on the left or right has the same
    formula (the whole row of totals stops there: a layout choice), cells
    between that are other formulas (a subtotal, or a line of another kind,
    which the total leaves out as written), cells between that another formula
    adds up (a separate subtotal), a cell between holding the sum of the
    numbers above it (a total pasted as a value, which a subtotal of part of
    those rows leaves out), and ranges of fewer than three rows.
    """
    summed: dict[str, list] = defaultdict(list)  # sheet -> boxes other formulas add up
    for location, sheet, cell in _formulas(snapshot):
        if "SUM" in cell.formula.upper():
            for _, range_sheet, box, _ in summed_ranges(inline_let(cell.formula), sheet):
                summed[range_sheet].append((location, box))
    findings = []
    for location, sheet, cell in _formulas(snapshot):
        read = _as_read(cell)
        match = _COLUMN_SUM.match(read or "")
        if not match or match.group(1) != match.group(3):
            continue
        at = split_cell_id(location.rpartition("!")[2])
        col, row = at
        first, last = int(match.group(2)), int(match.group(4))
        if column_index_from_string(match.group(1)) != col or not (1 <= row - 1 - last <= 2) or last - first < 2:
            continue
        cells = grid.get(sheet, {})
        gap = [(col, r) for r in range(last + 1, row)]
        if not all(cells.get(p) is not None and cells[p].value_type == "number" for p in gap + [(col, last)]):
            continue
        if any(cells[p].is_formula for p in gap) and not _lines_like(cells, (col, last), gap):
            continue  # a subtotal or another kind of line: left out as written
        own = relative_form(read, col, row, absolute=True)
        if any(
            (neighbour := cells.get((col + step, row))) is not None and neighbour.normalized_formula
            and relative_form(_as_read(neighbour), col + step, row, absolute=True) == own
            for step in (-1, 1)
        ):
            continue
        boxes = summed.get(sheet.upper(), [])
        if any(
            other != location and c1 <= c <= c2 and r1 <= r <= r2
            for c, r in gap for other, (c1, r1, c2, r2) in boxes
        ):
            continue
        if any(_holds_total_above(cells, *p) for p in gap):
            continue  # a total of the rows above: a subtotal of part of them leaves it out
        values = [cells[p].value for p in gap]
        findings.append(
            make_finding(
                "total_leaves_out_above", location, REVIEW if any(float(v) != 0 for v in values) else INFO,
                after=cell_state(cell), range=f"{match.group(1)}{first}:{match.group(1)}{last}",
                references=[_location(sheet, p) for p in gap], constants=[_number_text(v) for v in values],
            )
        )
    findings.sort(key=lambda finding: _sort_location(finding.location, snapshot))
    return findings


# ------------------------------------------------------------------ STR004

# Units and calendar numbers, ordinary in formulas: days in a year or a month,
# hours, minutes, months and quarters, powers of ten (thousands, basis points).
# Small whole numbers and a half are counts and ratios, not assumptions.
_UNIT_NUMBERS = {
    "3", "4", "5", "6", "7", "8", "9", "10", "0.5",
    "365.25", "366", "360", "52", "24", "60", "3600", "28", "29", "30", "31", "90", "91", "92", "180",
    "181", "182", "183", "10000", "100000", "1000000000", "0.01", "0.001", "0.0001", "0.00001",
}
# (function, argument) holding a position, a count or a date part, not a quantity.
_POSITIONAL = {
    ("VLOOKUP", 2), ("VLOOKUP", 3), ("HLOOKUP", 2), ("HLOOKUP", 3), ("INDEX", 1), ("INDEX", 2),
    ("MATCH", 2), ("ROUND", 1), ("ROUNDUP", 1), ("ROUNDDOWN", 1), ("OFFSET", 1), ("OFFSET", 2),
    ("OFFSET", 3), ("OFFSET", 4), ("CHOOSE", 0), ("LEFT", 1), ("RIGHT", 1), ("MID", 1), ("MID", 2),
    ("DATE", 0), ("DATE", 1), ("DATE", 2), ("WEEKDAY", 1), ("TEXT", 1), ("FIXED", 1), ("LARGE", 1),
    ("SMALL", 1), ("EDATE", 1), ("EOMONTH", 1), ("SUBTOTAL", 0), ("REPT", 1), ("PERCENTILE", 1),
}
_DATE_PARTS = ("MONTH(", "DAY(", "WEEKDAY(", "YEAR(", "HOUR(", "MINUTE(", "QUARTER(")


def _quantities(tokens, upper: str) -> list[str]:
    """The numbers a formula types as quantities next to cell references: not
    ordinary numbers (0, 1, 12, ...), units or calendar numbers, years, a
    number that is a whole positional argument (a lookup's column, ROUND's
    digits), nor a day or month number in a formula with MONTH, DAY, ... ."""
    if not any(t.type == "OPERAND" and t.subtype == "RANGE" for t in tokens):
        return []
    date_parts = any(part in upper for part in _DATE_PARTS)
    found, stack = [], []  # stack: [function name, argument index]
    for index, token in enumerate(tokens):
        if token.type == "FUNC" and token.subtype == "OPEN":
            stack.append([token.value[:-1].upper().removeprefix("_XLFN."), 0])
        elif token.type == "FUNC" and token.subtype == "CLOSE":
            if stack:
                stack.pop()
        elif token.type == "PAREN" and token.subtype == "OPEN":
            stack.append([None, 0])
        elif token.type == "PAREN" and token.subtype == "CLOSE":
            if stack:
                stack.pop()
        elif token.type == "SEP" and token.subtype == "ARG":
            if stack:
                stack[-1][1] += 1
        elif token.type == "OPERAND" and token.subtype == "NUMBER":
            value = token.value
            if value in _ORDINARY_NUMBERS or value in _UNIT_NUMBERS:
                continue
            if value.isdigit() and (1900 <= int(value) <= 2100 or (date_parts and int(value) <= 31)):
                continue
            before = tokens[index - 1] if index else None
            after = tokens[index + 1] if index + 1 < len(tokens) else None
            whole = (
                before is not None and (before.type == "FUNC" and before.subtype == "OPEN" or before.type == "SEP")
                and after is not None and (after.type == "FUNC" and after.subtype == "CLOSE" or after.type == "SEP")
            )
            if whole and stack and (stack[-1][0], stack[-1][1]) in _POSITIONAL:
                continue
            found.append(value)
    return found


def _repeated_numbers(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """The same number typed into formulas built three or more different ways
    on one sheet (a rate in a tax line, a margin and a forecast): if it's an
    assumption, changing it means finding every copy. One formula copied down
    or across is one way, so a column of =B2*0.05 alone isn't reported. One
    finding per sheet and number, worth a look: it may be a fixed constant."""
    seen: dict[tuple[str, str], dict] = {}
    for location, sheet, cell in _formulas(snapshot):
        if not cell.normalized_formula:
            continue
        numbers = _quantities(parsed.tokens(cell.formula), cell.formula.upper())
        if not numbers:
            continue
        at = split_cell_id(location.rpartition("!")[2])
        shape = relative_form(cell.normalized_formula, *at, absolute=True) if at else location
        for value in dict.fromkeys(numbers):
            entry = seen.setdefault((sheet, value), {"cells": [], "shapes": set()})
            entry["cells"].append(location)
            entry["shapes"].add(shape)
    findings = [
        make_finding(
            "number_typed_in_many_formulas", entry["cells"][0], INFO,
            after=cell_state(snapshot.cells[entry["cells"][0]]), locations=entry["cells"],
            constants=[value], sheet=sheet, shapes=len(entry["shapes"]),
        )
        for (sheet, value), entry in seen.items()
        if len(entry["shapes"]) >= 3
    ]
    findings.sort(key=lambda finding: _sort_location(finding.location, snapshot))
    return findings


# ------------------------------------------------------------------ PERF001


def _volatile(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    by_function: dict[tuple[str, str], list[str]] = defaultdict(list)
    for location, sheet, cell in _formulas(snapshot):
        names = {name for name, _ in parsed.calls(cell.formula)}
        for name in VOLATILE:
            if name in names:
                by_function[(sheet, name)].append(location)
    findings = []
    for (sheet, name), locations in by_function.items():
        findings.append(
            make_finding(
                "volatile_function", locations[0], INFO,
                after=cell_state(snapshot.cells[locations[0]]), locations=locations, function=name,
                sheet=sheet,
            )
        )
    return findings


# ------------------------------------------------------------------ PERF002


# Functions that handle a whole column given to them as an argument without
# working through every row: lookups and conditional sums stop at the last
# used row, INDEX returns one cell, ROW and COLUMN only use positions.
_WHOLE_LINES_FINE = frozenset(
    f"{name}(" for name in (
        "INDEX", "MATCH", "XMATCH", "VLOOKUP", "HLOOKUP", "LOOKUP", "XLOOKUP", "SUMIF", "SUMIFS",
        "COUNTIF", "COUNTIFS", "AVERAGEIF", "AVERAGEIFS", "MAXIFS", "MINIFS", "SUM", "COUNT",
        "COUNTA", "MIN", "MAX", "AVERAGE",
    )
) | POSITION_ONLY


def _whole_line_operands(text: str) -> list[str]:
    """Whole columns or rows (A:A, $3:$3, Data!B:C) a formula calculates over:
    not those given whole to a function in _WHOLE_LINES_FINE (INDEX(A:A,5))."""
    try:
        tokens = [t for t in tokens_of("=" + text.removeprefix("=")) if t.type != "WHITE-SPACE"]
    except TokenizerError:
        return []
    found = []
    calls: list[str | None] = []  # the enclosing functions, innermost last
    for index, token in enumerate(tokens):
        if token.subtype == "OPEN" and token.type in {"FUNC", "PAREN"}:
            calls.append(token.value.upper().removeprefix("_XLFN.").removeprefix("_XLWS.") if token.type == "FUNC" else None)
            continue
        if token.subtype == "CLOSE" and token.type in {"FUNC", "PAREN"}:
            if calls:
                calls.pop()
            continue
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        split = split_operand(token.value)
        parsed = parse_reference(split[1]) if split else None
        if not parsed or parsed[0][0] not in {"col", "row"} or token.value in found:
            continue
        before = tokens[index - 1] if index else None
        after = tokens[index + 1] if index + 1 < len(tokens) else None
        whole = (
            before is not None and (before.subtype == "OPEN" and before.type == "FUNC" or before.type == "SEP")
            and after is not None and (after.subtype == "CLOSE" and after.type == "FUNC" or after.type == "SEP")
        )
        if whole and calls and calls[-1] in _WHOLE_LINES_FINE:
            continue
        found.append(token.value)
    return found


def _whole_lines(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """SUMPRODUCT and array formulas over whole columns or rows, one finding
    per sheet: Excel works through every row. SUMIFS, VLOOKUP and MATCH stop
    at the last used row, so they aren't reported."""
    by_sheet: dict[str, tuple[list[str], list[str]]] = {}
    for location, sheet, cell in _formulas(snapshot):
        if cell.formula_kind == "array":
            texts = [cell.formula]
        else:
            texts = [a for name, arguments in parsed.calls(cell.formula) if name == "SUMPRODUCT" for a in arguments]
        found = [operand for text in texts for operand in _whole_line_operands(text)]
        if found:
            locations, ranges = by_sheet.setdefault(sheet, ([], []))
            locations.append(location)
            ranges += [r for r in found if r not in ranges]
    return [
        make_finding(
            "whole_line_in_array", locations[0], INFO,
            after=cell_state(snapshot.cells[locations[0]]), locations=locations, references=ranges,
            sheet=sheet,
        )
        for sheet, (locations, ranges) in by_sheet.items()
    ]


# ------------------------------------------------------------------ COMP001


def _recent_functions(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """Functions Excel 2019 and earlier don't have, one finding per sheet."""
    by_sheet: dict[str, tuple[list[str], list[str]]] = {}
    for location, sheet, cell in _formulas(snapshot):
        used = [name for name, _ in parsed.calls_as_written(cell.formula) if name in RECENT_FUNCTIONS]
        if used:
            locations, functions = by_sheet.setdefault(sheet, ([], []))
            locations.append(location)
            for name in used:
                if name not in functions:
                    functions.append(name)
    findings = []
    for sheet, (locations, functions) in by_sheet.items():
        newest = max((RECENT_FUNCTIONS[name] for name in functions), key=_VERSIONS.index)
        findings.append(
            make_finding(
                "recent_function", locations[0], INFO,
                after=cell_state(snapshot.cells[locations[0]]), locations=locations,
                references=functions, sheet=sheet, version=newest,
            )
        )
    return findings


# ------------------------------------------------------------------ REF001

# Text in a formula, and a sheet name before "!" in it: 'Q1 Data'! or Data!.
_TEXT = re.compile(r'"((?:[^"]|"")*)"')
_SHEET_IN_TEXT = re.compile(
    r"'((?:[^']|'')+)'!|([A-Za-z_\u00C0-\uFFFF][A-Za-z0-9_.\u00C0-\uFFFF]*)!"
)


def _named_sheets(argument: str, sheets: dict[str, str]) -> list[str]:
    """Sheets of this workbook named in the text of an INDIRECT argument."""
    named = []
    for literal in _TEXT.findall(argument):
        literal = literal.replace('""', '"')
        if "[" in literal:
            continue  # another workbook
        for quoted, plain in _SHEET_IN_TEXT.findall(literal):
            sheet = sheets.get((quoted.replace("''", "'") if quoted else plain).upper())
            if sheet is not None and sheet not in named:
                named.append(sheet)
    return named


def _sheets_in_text(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """INDIRECT reading a sheet named in text: renaming the sheet updates
    ordinary references but not text. One finding per sheet."""
    sheets = {name.upper(): name for name in snapshot.sheets}
    by_sheet: dict[str, tuple[list[str], list[str]]] = {}
    for location, sheet, cell in _formulas(snapshot):
        named = []
        for name, arguments in parsed.calls(cell.formula):
            if name == "INDIRECT" and arguments:
                named += [n for n in _named_sheets(arguments[0], sheets) if n not in named]
        if named:
            locations, all_named = by_sheet.setdefault(sheet, ([], []))
            locations.append(location)
            all_named += [n for n in named if n not in all_named]
    return [
        make_finding(
            "sheet_name_in_text", locations[0], REVIEW,
            after=cell_state(snapshot.cells[locations[0]]), locations=locations, references=named,
            sheet=sheet,
        )
        for sheet, (locations, named) in by_sheet.items()
    ]


# ------------------------------------------------------------------ ERR009

# Text that is wholly a date written d/m/y, d-m-y or d.m.y (or m/d/y): which
# part is the month depends on the computer's regional settings.
_DATE_TEXT = re.compile(r"^[ \t]*((\d{1,2})([/.-])(\d{1,2})\3(\d{4}|\d{2}))[ \t]*$", re.ASCII)
_COMPARISON = re.compile(r"^(<=|>=|<>|<|>|=)", re.ASCII)


def _ambiguous_date(text: str) -> str | None:
    """The date as typed when either of its first two parts could be the
    month and the two readings are different days, else None."""
    match = _DATE_TEXT.match(_COMPARISON.sub("", text, count=1))
    if match is None:
        return None
    first, second = int(match.group(2)), int(match.group(4))
    if not (1 <= first <= 12 and 1 <= second <= 12) or first == second:
        return None
    return match.group(1)


def _dates_as_text(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """Dates typed as text inside formulas ("03/01/2026"): Excel turns such
    text into a date by the computer's regional settings, so the result
    depends on who opens the workbook. One finding per sheet.

    Not reported: ISO dates (2026-03-01), dates whose first two parts can't
    both be months or are equal (one reading), text with more than a date
    in it, and a formula that is only the text (shown as typed)."""
    by_sheet: dict[str, tuple[list[str], list[str]]] = {}
    for location, sheet, cell in _formulas(snapshot):
        if '"' not in cell.formula:
            continue
        tokens = parsed.tokens(cell.formula)
        if len(tokens) == 1:
            continue
        dates = []
        for token in tokens:
            if token.type == "OPERAND" and token.subtype == "TEXT":
                date = _ambiguous_date(token.value[1:-1].replace('""', '"'))
                if date is not None and date not in dates:
                    dates.append(date)
        if dates:
            locations, found = by_sheet.setdefault(sheet, ([], []))
            locations.append(location)
            found += [d for d in dates if d not in found]
    return [
        make_finding(
            "date_typed_as_text", locations[0], REVIEW,
            after=cell_state(snapshot.cells[locations[0]]), locations=locations, references=dates,
            sheet=sheet,
        )
        for sheet, (locations, dates) in by_sheet.items()
    ]


# ------------------------------------------------------------------ lint


def _headline(findings: list[Finding], rules: int, stopped: int = 0, fail_on: str = "error") -> str:
    blocking = sum(1 for f in findings if f.severity == BLOCKING)
    review = sum(1 for f in findings if f.severity == REVIEW)
    unfinished = (
        f" {stopped} rule{'s' if stopped != 1 else ''} stopped at the time limit."
        if stopped else ""
    )
    # Below the default threshold, warnings (and advisories) can fail the check:
    # say so rather than "no problems found".
    failing = sum(1 for f in findings if f.severity in FAIL_ON[fail_on] and f.severity != BLOCKING)
    if failing and not blocking:
        noun = "finding" if failing == 1 else "findings"
        return f"{failing} {noun} at the {fail_on} level or above, which fail the check with --fail-on {fail_on}.{unfinished}"
    if blocking:
        return f"{blocking} problem{'s' if blocking != 1 else ''} found. Review {'them' if blocking != 1 else 'it'} before sharing this workbook.{unfinished}"
    if stopped:
        worth = f"; {review} thing{'s' if review != 1 else ''} worth a look" if review else ""
        return f"No finding reached the failure threshold by the rules that finished{worth}; warnings or advisories may still appear.{unfinished}"
    if review:
        return f"No finding reached the failure threshold; {review} thing{'s' if review != 1 else ''} worth a look; warnings or advisories may still appear."
    return f"No finding reached the failure threshold across the {rules} rules that ran; warnings or advisories may still appear."


# --fail-on: the lowest level that fails a check, and the severities it covers.
FAIL_ON = {"error": {BLOCKING}, "warning": {BLOCKING, REVIEW}, "advisory": {BLOCKING, REVIEW, INFO}}


def lint(
    snapshot: WorkbookSnapshot, select=None, ignore=None, time_limit: float | None = None,
    fail_on: str = "error",
) -> AuditReport:
    """Check one workbook with the selected rules (see ``selected_rules``).

    ``time_limit`` is the seconds each rule may take (None: no limit). A rule
    that runs past it stops; its findings so far are dropped and its check is
    ``incomplete``. Nothing failed and a required rule stopped: INCOMPLETE.

    ``fail_on`` ("error", the default, "warning" or "advisory") is the lowest
    level that fails a check: a check fails when it has a finding at that level
    or above. A check counts toward the outcome when its rule is required or
    can produce findings that fail; so a lower threshold also makes those
    rules' unfinished checks INCOMPLETE, and no threshold turns INCOMPLETE
    into PASS.
    """
    if fail_on not in FAIL_ON:
        raise ValueError(f"fail_on must be one of {', '.join(FAIL_ON)}, not {fail_on!r}.")
    failing = FAIL_ON[fail_on]

    def counts(code: str) -> bool:
        rule = RULE_BY_CODE[code]
        if rule.category == "coverage":
            return False  # what couldn't be checked, not a problem: never fails
        return rule.required or bool(failing & set(rule.severities))

    codes = selected_rules(select, ignore)
    grid = _sheet_cells(snapshot) if {"ERR005", "STR002", "STR003"} & set(codes) else {}
    parsed = _Parsed()
    runners = {
        "ERR001": lambda: _misaligned_ranges(snapshot, parsed),
        "ERR002": lambda: _subtotals_counted_twice(snapshot),
        "ERR003": lambda: _typed_numbers(snapshot, parsed),
        "ERR004": lambda: _spills(snapshot),
        "ERR005": lambda: _approximate_lookups(snapshot, grid, parsed),
        "ERR006": lambda: _errors(snapshot),
        "STR001": lambda: _broken_patterns(snapshot),
        "STR002": lambda: _text_numbers(snapshot, grid),
        "STR003": lambda: _totals_short(snapshot, grid),
        "STR004": lambda: _repeated_numbers(snapshot, parsed),
        "PERF001": lambda: _volatile(snapshot, parsed),
        "ERR007": lambda: _circular(snapshot),
        "ERR008": lambda: _hidden_deleted_references(snapshot, parsed),
        "ERR009": lambda: _dates_as_text(snapshot, parsed),
        "REF001": lambda: _sheets_in_text(snapshot, parsed),
        "CALC001": lambda: _not_saved(snapshot),
        "PERF002": lambda: _whole_lines(snapshot, parsed),
        "COMP001": lambda: _recent_functions(snapshot, parsed),
    }
    labels = {rule.code: rule.label for rule in RULES}
    findings: list[Finding] = []
    checks: list[Check] = []
    stopped: list[str] = []
    for code in codes:
        try:
            with limit(time_limit):
                found = runners[code]()
        except OutOfTime:
            stopped.append(code)
            checks.append(
                Check(
                    code, labels[code], "incomplete", required=counts(code),
                    detail=f"Stopped after {time_limit:g} s: the workbook is too large to finish this rule in time.",
                )
            )
            continue
        for finding in found:
            finding.code = code
        findings.extend(found)
        failed = counts(code) and any(f.severity in failing for f in found)
        checks.append(
            Check(
                code, labels[code], "failed" if failed else "passed",
                required=counts(code),
                detail=f"{len(found)} finding{'s' if len(found) != 1 else ''}" if found else "",
            )
        )
    order = {code: i for i, code in enumerate(RULE_CODES)}
    rank = {BLOCKING: 0, REVIEW: 1, INFO: 2}
    findings.sort(key=lambda f: (rank[f.severity], order[f.code], _sort_location(f.location, snapshot)))
    coverage = _coverage(snapshot, codes, stopped)
    not_inspected = [*snapshot.uninspected]
    if coverage["formulas"]:
        not_inspected.append(
            "formula recalculation. Lint reads saved results and cannot check missing values for errors."
        )
    if snapshot.external_references:
        not_inspected.append("values that come from other workbooks")
    if stopped:
        not_inspected.append(f"rules that stopped at the time limit: {', '.join(stopped)}")
    not_inspected.append("whether formulas are financially correct; only the rules listed ran")
    if any(c.status == "failed" and c.required for c in checks):
        outcome = "FAIL"
    elif any(c.status == "incomplete" and c.required for c in checks):
        outcome = "INCOMPLETE"
    else:
        outcome = "PASS"
    return AuditReport(
        outcome=outcome,
        headline=_headline(findings, len(codes), len(stopped), fail_on),
        baseline_sha256=None,
        candidate_sha256=snapshot.sha256,
        findings=findings,
        checks=checks,
        not_inspected=not_inspected,
        coverage=coverage,
    )


def _coverage(snapshot: WorkbookSnapshot, codes: list[str], stopped: list[str]) -> dict:
    """What the report covered, counted from the workbook: independent of the
    findings, so a clean report says what it looked at."""
    formulas = [cell for cell in snapshot.cells.values() if cell.formula]
    return {
        "sheets": len(snapshot.sheets),
        "formulas": len(formulas),
        "formulas_without_saved_result": sum(1 for cell in formulas if cell.uncalculated),
        "rules_run": [code for code in codes if code not in stopped],
        "rules_stopped": list(stopped),
    }


def _sort_location(location: str, snapshot: WorkbookSnapshot) -> tuple:
    sheet, _, ref = location.rpartition("!")
    position = split_cell_id(ref) or (0, 0)
    index = snapshot.sheets.index(sheet) if sheet in snapshot.sheets else len(snapshot.sheets)
    return index, position[1], position[0]


__all__ = ["FAIL_ON", "RULES", "RULE_CODES", "Rule", "UnknownRuleError", "lint", "selected_rules"]
