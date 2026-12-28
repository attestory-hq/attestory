"""Totals that count a subtotal and the cells it adds up.

A total such as ``=SUM(B2:B10)`` over a column that holds a subtotal, say
``B6: =SUM(B3:B5)``, adds B3:B5 twice: once directly and once through B6. AI
edits often do this when they total a whole block, or a whole column, without
noticing the subtotal rows in it.

A subtotal here is a formula that is only ``=SUM(range)`` or
``=SUBTOTAL(9, range)`` (or 109), or one of those rounded:
``=ROUND(SUM(range), 0)`` (or ROUNDUP, ROUNDDOWN) with a number of digits. A
total is any formula's SUM, or SUBTOTAL 9/109, with a range argument that
holds the subtotal's cell and some of the cells it adds up. SUBTOTAL skips
other SUBTOTAL results, so a SUBTOTAL over SUBTOTAL subtotals isn't reported.

A total that takes the subtotal back out, ``=SUM(B2:B6)-B6``, isn't reported
either, when the formula's structure proves it adds the subtotal up as often as
it takes it out, so its value can't depend on it: in parentheses, as SUM(B6),
or with the difference rounded, negated, scaled by a typed number or in an IF
branch. See _cancelled.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import pairwise

from openpyxl.utils import get_column_letter

from attestory.core.align import (
    parse_reference,
    range_box,
    split_cell_id,
    split_operand,
)
from attestory.core.deadline import tick
from attestory.core.formulas import tokenize
from attestory.core.memo import text_cache

_Box = tuple[int, int, int, int]
_SUBTOTAL_SUMS = {"9", "109"}
_ROUNDING = {"ROUND(", "ROUNDUP(", "ROUNDDOWN("}
# A range wider than this many columns is matched against every column of
# subtotals on its sheet instead of column by column.
_COLUMN_SCAN = 64


def _area(operand: str, own_sheet: str) -> tuple[str, _Box] | None:
    split = split_operand(operand)
    if split is None:
        return None
    sheet, reference = split
    parsed = parse_reference(reference)
    if parsed is None:
        return None
    box = range_box(parsed if len(parsed) == 2 else parsed * 2)
    return None if box is None else ((sheet or own_sheet).upper(), box)


@text_cache
def plain_tokens(formula: str):
    """Tokens without white space, worked out once per formula text (shared:
    don't change them)."""
    tokens = tokenize(formula)
    return None if tokens is None else tuple(t for t in tokens if t.type != "WHITE-SPACE")


def _function(token) -> str:
    return token.value.upper().removeprefix("_XLFN.")


def _sums(formula: str) -> bool:
    text = formula.upper()
    return "SUM(" in text or "SUBTOTAL(" in text


def _closing(tokens, start: int) -> int | None:
    """Index of the token that closes the function or parenthesis opened at ``start``."""
    depth = 0
    for index in range(start, len(tokens)):
        token = tokens[index]
        if token.type in {"FUNC", "PAREN"}:
            depth += 1 if token.subtype == "OPEN" else -1
            if depth == 0:
                return index
    return None


def _sum_tokens(formula):
    """Drop grouping around a single range operand. Keep expression grouping."""
    tokens = plain_tokens(formula)
    if not tokens or not any(t.type == "PAREN" for t in tokens):
        return tokens
    result = []
    for token in tokens:
        if (
            token.type == "PAREN" and token.subtype == "CLOSE" and len(result) >= 2
            and result[-2].type == "PAREN" and result[-2].subtype == "OPEN"
            and result[-1].type == "OPERAND" and result[-1].subtype == "RANGE"
        ):
            operand = result.pop()
            result[-1] = operand
        else:
            result.append(token)
    return result


def _unrounded(tokens):
    """The call inside ROUND(call, digits) (or ROUNDUP, ROUNDDOWN), with digits
    a number, possibly negative; None for anything else."""
    if _function(tokens[0]) not in _ROUNDING or _closing(tokens, 0) != len(tokens) - 1:
        return None
    body = tokens[1:-1]
    if not body or body[0].type != "FUNC" or body[0].subtype != "OPEN":
        return None
    end = _closing(body, 0)
    if end is None:
        return None
    rest = body[end + 1 :]
    if rest and rest[0].type == "SEP" and rest[0].subtype == "ARG":
        digits = rest[1:]
        if digits and digits[0].type == "OPERATOR-PREFIX" and digits[0].value == "-":
            digits = digits[1:]
        if len(digits) == 1 and digits[0].type == "OPERAND" and digits[0].subtype == "NUMBER":
            return body[: end + 1]
    return None


def _ungroup(tokens):
    while tokens and tokens[0].type == "PAREN" and _closing(tokens, 0) == len(tokens) - 1:
        tokens = tokens[1:-1]
    return tokens


def _single_cell(tokens):
    if not tokens or len(tokens) != 1 or tokens[0].subtype != "RANGE":
        return False
    part = split_operand(tokens[0].value)
    return bool(part and split_cell_id(part[1].replace("$", "")))


def _single_sum(tokens):
    if not tokens:
        return False
    if tokens[0].value == "+":
        tokens = tokens[1:]
    return (len(tokens) == 3 and _function(tokens[0]) == "SUM("
            and tokens[-1].subtype == "CLOSE" and _single_cell(tokens[1:2]))


def subtotal_of(formula: str, own_sheet: str, tokens=None) -> tuple[str, str, _Box, bool] | None:
    """("sum" or "subtotal", sheet, box, rounded) when the formula is a simple
    subtotal, rounded when it's in ROUND, ROUNDUP or ROUNDDOWN."""
    if tokens is None:
        tokens = _sum_tokens(formula) if _sums(formula) else None
    tokens = _ungroup(tokens)
    if tokens and tokens[0].value == "+" and _single_sum(tokens):
        tokens = tokens[1:]
    if not tokens or tokens[0].type != "FUNC" or tokens[-1].type != "FUNC":
        return None
    rounded = False
    inner = _unrounded(tokens)
    if inner is not None:
        tokens, rounded = inner, True
    name = _function(tokens[0])
    body = tokens[1:-1]
    if name == "SUM(" and len(body) == 1:
        kind, operand = "sum", body[0]
    elif (
        name == "SUBTOTAL("
        and len(body) == 3
        and body[0].type == "OPERAND"
        and body[0].value in _SUBTOTAL_SUMS
        and body[1].type == "SEP"
    ):
        kind, operand = "subtotal", body[2]
    else:
        return None
    if operand.type != "OPERAND" or operand.subtype != "RANGE":
        return None
    area = _area(operand.value, own_sheet)
    return None if area is None else (kind, area[0], area[1], rounded)


def _term_boxes(term, own_sheet):
    """Same-sheet boxes of a flat SUM or a scalar reference. Bare ranges may spill."""
    areas = []
    summed = (
        term[0].type == "FUNC" and _function(term[0]) == "SUM("
        and _closing(term, 0) == len(term) - 1
    )
    arguments = _split(term[1:-1], _ARGUMENTS) if summed else [(None, term)]
    if not arguments:
        return None
    for _, arg in arguments:
        if len(arg) != 1 or arg[0].type != "OPERAND" or arg[0].subtype != "RANGE":
            return None
        area = _area(arg[0].value, own_sheet)
        if not area or area[0] != own_sheet.upper():
            return None
        box = area[1]
        if not summed and box[:2] != box[2:]:
            return None
        areas.append(box)
    return areas


# Only tokenize possible additions or multi-argument sums here.
_ADDITIVE_TEXT = re.compile(r"^=[A-Za-z0-9$:()_. ]*[+,][A-Za-z0-9$:()+,_. ]*$")


def additive_subtotal(formula: str, own_sheet: str, point) -> tuple[str, str, _Box, bool] | None:
    """Prove that direct additions and SUM arguments cover one contiguous
    row or column once. Compare intervals without expanding large ranges."""
    if not _ADDITIVE_TEXT.match(formula) or point is None:
        return None
    tokens = _sum_tokens(formula)
    if not tokens:
        return None
    if tokens[0].type == "OPERATOR-PREFIX" and tokens[0].value == "+":
        tokens = tokens[1:]
    terms = _split(tokens, {("OPERATOR-INFIX", "+")})
    if not terms:
        return None
    boxes = []
    sheet = own_sheet.upper()
    for _, term in terms:
        if _number(term) == 0:
            continue
        spans = _term_boxes(term, own_sheet)
        if not spans:
            return None
        boxes.extend(spans)
    for axis in (0, 1):
        fixed = 1 - axis
        if not boxes or any(b[fixed] != boxes[0][fixed] or b[fixed + 2] != boxes[0][fixed] for b in boxes):
            continue
        spans = sorted((b[axis], b[axis + 2]) for b in boxes)
        if any(left[1] + 1 != right[0] for left, right in pairwise(spans)):
            return None
        start, end = spans[0][0], spans[-1][1]
        if start == end or (point[fixed] == boxes[0][fixed] and start <= point[axis] <= end):
            return None
        x, y = boxes[0][:2]
        return ("sum", sheet, (start, y, end, y) if axis == 0 else (x, start, x, end), False)
    return None


def summed_ranges(
    formula: str, own_sheet: str, tokens=None
) -> list[tuple[str, str, _Box, str]]:
    """The ranges a formula adds up with SUM or SUBTOTAL 9/109.

    Returns ("sum" or "subtotal", sheet, box, range as written) for each range
    given directly as an argument of one of those functions.
    """
    if tokens is None:
        tokens = _sum_tokens(formula) if _sums(formula) else None
    if not tokens:
        return []
    found = []
    # One frame per open function or parenthesis: its kind ("sum",
    # "subtotal", "subtotal?" until the function number is read, or None)
    # and its argument index.
    stack: list[list] = []
    for index, token in enumerate(tokens):
        if token.type == "FUNC" and token.subtype == "OPEN":
            name = _function(token)
            kind = "sum" if name == "SUM(" else "subtotal?" if name == "SUBTOTAL(" else None
            stack.append([kind, 0])
            continue
        if token.type == "PAREN" and token.subtype == "OPEN":
            stack.append([None, 0])
            continue
        if token.type in {"FUNC", "PAREN"} and token.subtype == "CLOSE":
            if stack:
                stack.pop()
            continue
        if not stack:
            continue
        frame = stack[-1]
        if token.type == "SEP" and token.subtype == "ARG":
            frame[1] += 1
            continue
        if frame[0] == "subtotal?" and frame[1] == 0:
            following = tokens[index + 1] if index + 1 < len(tokens) else None
            whole = following is not None and following.type == "SEP"
            frame[0] = (
                "subtotal" if token.type == "OPERAND" and token.value in _SUBTOTAL_SUMS and whole
                else None
            )
            continue
        if frame[0] not in {"sum", "subtotal"} or token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        # Only a range that is a whole argument on its own: SUM(B2:B9), not
        # SUM(B2:B9*C2:C9).
        previous = tokens[index - 1]
        following = tokens[index + 1] if index + 1 < len(tokens) else None
        alone = (previous.type == "FUNC" or previous.type == "SEP") and (
            following is not None and following.type in {"FUNC", "SEP"}
        )
        if not alone:
            continue
        area = _area(token.value, own_sheet)
        if area is not None:
            found.append((frame[0], area[0], area[1], token.value))
    return found


def _holds(area, point) -> bool:
    sheet, (c1, r1, c2, r2) = area
    return sheet == point[0] and c1 <= point[1] <= c2 and r1 <= point[2] <= r2


def _split(tokens, kinds) -> list | None:
    """The token runs between the top-level tokens whose (type, value) is in
    ``kinds`` (or whose (type, subtype) is, for argument separators), as
    [(separating token or None, run)]; None if a run is empty."""
    runs, current, depth, before = [], [], 0, None
    for token in tokens:
        if token.type in {"FUNC", "PAREN"}:
            depth += 1 if token.subtype == "OPEN" else -1
        elif depth == 0 and ((token.type, token.value) in kinds or (token.type, token.subtype) in kinds):
            if not current:
                return None
            runs.append((before, current))
            before, current = token, []
            continue
        current.append(token)
    if not current:
        return None
    runs.append((before, current))
    return runs


_ADDITIVE = {("OPERATOR-INFIX", "+"), ("OPERATOR-INFIX", "-")}
_SCALING = {("OPERATOR-INFIX", "*"), ("OPERATOR-INFIX", "/")}
_ARGUMENTS = {("SEP", "ARG")}


def _number(tokens) -> float | None:
    """The value of a number typed in the formula, possibly signed or in
    parentheses: 1000, -1, (12); None for anything else."""
    sign = 1
    while tokens and tokens[0].type == "OPERATOR-PREFIX":
        sign = -sign if tokens[0].value == "-" else sign
        tokens = tokens[1:]
    while len(tokens) > 2 and tokens[0].type == "PAREN" and _closing(tokens, 0) == len(tokens) - 1:
        tokens = tokens[1:-1]
    if len(tokens) == 1 and tokens[0].type == "OPERAND" and tokens[0].subtype == "NUMBER":
        try:
            return sign * float(tokens[0].value)
        except ValueError:
            return None
    return None


def _times(tokens, own_sheet: str, point, sub_kind: str) -> int | None:
    """How many times, net, the expression adds up the subtotal at ``point``,
    when the formula's own structure proves it; None when it doesn't.

    Only exact steps are followed: + and -, parentheses, a leading + or -,
    SUM, SUBTOTAL 9/109, and three wrappers that can only keep a count of
    nothing at nothing: * or / by a typed number, ROUND (ROUNDUP, ROUNDDOWN)
    with digits that don't use the subtotal, IF whose condition doesn't use
    it, and MAX or MIN, which return one of their arguments. Anything else that uses the subtotal (ABS(B5), B5*0.5,
    IF(A1,B5,0), .../C1) is None.
    """

    def mentions(run) -> bool:
        for token in run:
            if token.type == "OPERAND" and token.subtype == "RANGE":
                area = _area(token.value, own_sheet)
                if area is not None and _holds(area, point):
                    return True
        return False

    cell = (point[0], (point[1], point[2], point[1], point[2]))

    def times(run) -> int | None:
        if not mentions(run):
            return 0
        terms = _split(run, _ADDITIVE)
        if terms is None:
            return None
        if len(terms) > 1:
            total = 0
            for before, term in terms:
                count = times(term)
                if count is None:
                    return None
                total += -count if before is not None and before.value == "-" else count
            return total
        factors = _split(run, _SCALING)
        if factors is None:
            return None
        if len(factors) > 1:
            # Only scale a proven cancellation. A cell divisor could be zero.
            for before, factor in factors:
                if mentions(factor):
                    if before is not None and before.value == "/" or times(factor) != 0:
                        return None
                else:
                    if (before is None or before.value == "*") and _single_cell(_ungroup(factor)):
                        continue
                    value = _number(factor)
                    if value is None or before is not None and before.value == "/" and value == 0:
                        return None
            return 0
        first = run[0]
        if first.type == "OPERATOR-PREFIX":
            count = times(run[1:])
            return None if count is None else -count if first.value == "-" else count
        if first.type == "PAREN" and _closing(run, 0) == len(run) - 1:
            return times(run[1:-1])
        if len(run) == 1 and first.type == "OPERAND" and first.subtype == "RANGE":
            return 1 if _area(first.value, own_sheet) == cell else None
        if first.type != "FUNC" or _closing(run, 0) != len(run) - 1:
            return None
        name = _function(first)
        arguments = _split(run[1:-1], _ARGUMENTS)
        if arguments is None:
            return None
        arguments = [argument for _, argument in arguments]
        if name in {"SUM(", "SUBTOTAL("}:
            if name == "SUBTOTAL(":
                number = arguments[0]
                if len(number) != 1 or number[0].type != "OPERAND" or number[0].value not in _SUBTOTAL_SUMS:
                    return None
                arguments = arguments[1:]
            total = 0
            for argument in arguments:
                if len(argument) == 1 and argument[0].type == "OPERAND" and argument[0].subtype == "RANGE":
                    # A range adds the subtotal once; SUBTOTAL skips another SUBTOTAL.
                    held = mentions(argument)
                    total += held and not (name == "SUBTOTAL(" and sub_kind == "subtotal")
                elif name == "SUBTOTAL(":
                    if mentions(argument):
                        return None
                else:
                    count = times(argument)
                    if count is None:
                        return None
                    total += count
            return total
        if name in _ROUNDING:
            if len(arguments) == 2 and not mentions(arguments[1]) and times(arguments[0]) == 0:
                return 0
            return None
        if name == "IF(":
            if (
                len(arguments) in {2, 3}
                and not mentions(arguments[0])
                and all(times(branch) == 0 for branch in arguments[1:])
            ):
                return 0
            return None
        if name in {"MAX(", "MIN("}:
            # The result is one of the arguments: nothing when each nets nothing.
            return 0 if arguments and all(times(argument) == 0 for argument in arguments) else None
        return None

    return times(list(tokens))


def _cancelled(tokens, own_sheet: str, point: tuple[str, int, int], sub_kind: str = "sum") -> bool:
    """Whether the formula takes the subtotal at ``point`` (upper-case sheet,
    column, row) back out exactly as often as it adds it up, so its value
    can't depend on the subtotal (see _times for what counts as proof).

    =SUM(B2:B6)-B6, =SUM(B2:B6)-(B6), =SUM(B2:B6)-SUM(B6),
    =ROUND(SUM(B2:B6)-B6,2), =-(SUM(B2:B6)-B6), =(SUM(B2:B6)-B6)/1000 and
    =IF(A1,SUM(B2:B6)-B6,0) are; =SUM(B2:B6)-B2, =SUM(B2:B6)+B6-B6,
    =SUM(B2:B6)-B6*0.5, =SUM(B2:B6)-ABS(B6), =ROUND(SUM(B2:B6),2),
    =(SUM(B2:B6)-B6)/C1 and =IF(A1,SUM(B2:B6)-B6,SUM(B2:B6)) aren't.
    """
    return _times(tokens, own_sheet, point, sub_kind) == 0


def _overlap_text(text: str, box: _Box) -> str:
    """The cells of ``box`` as a reference, on the sheet ``text`` names."""
    prefix = text[: text.rindex("!") + 1] if "!" in text else ""
    c1, r1, c2, r2 = box
    start = f"{get_column_letter(c1)}{r1}"
    end = f"{get_column_letter(c2)}{r2}"
    return prefix + (start if start == end else f"{start}:{end}")


def _block_weights(tokens, own_sheet, *, addition_only=False):
    """Signed contributions of flat sums across rectangular ranges.

    Store changes at interval boundaries, never one entry per worksheet cell.
    A plain cell outside SUM is a scalar. A bare range could be an array.
    """
    tokens = _ungroup(tokens)
    terms = _split(tokens, _ADDITIVE)
    if not terms:
        return None
    divisor = 1
    if not addition_only and len(terms) == 1:
        factors = _split(tokens, _SCALING)
        if factors and len(factors) == 2:
            (_, left), (operator, right) = factors
            if operator.value == "*" and _number(left) == 0.5:
                left, right = right, left
            if _number(right) != (2 if operator.value == "/" else 0.5):
                return None
            terms, divisor = [(None, left)], 2
    areas = []
    weights = {}
    for operator, term in terms:
        sign = -1 if operator and operator.value == "-" else 1
        if addition_only and sign < 0:
            return None
        term = _ungroup(term)
        if not term:
            return None
        boxes = _term_boxes(term, own_sheet)
        if not boxes:
            return None
        for box in boxes:
            areas.append(box)
            _add_box(weights, box, sign)
    if not addition_only and len(areas) == 1 and divisor == 1:
        return None
    return weights, divisor, areas


def same_addition(left, right, sheet, cells):
    """Positive terms only, so equal weights also prove equal input sets."""
    a = _block_weights(left, sheet, addition_only=True)
    b = _block_weights(right, sheet, addition_only=True)
    if not a or not b or a[0] != b[0]:
        return False
    remaining = 512
    for x, y, end_x, end_y in a[2]:
        remaining -= (end_x - x + 1) * (end_y - y + 1)
        if remaining < 0:
            return False
        for col in range(x, end_x + 1):
            tick()
            prefix = f"{sheet}!{get_column_letter(col)}"
            for row in range(y, end_y + 1):
                cell = cells.get(f"{prefix}{row}")
                # Blank cells are absent. A formula without a cache is present and empty.
                if cell is not None and (cell.value_type != "number" or cell.value is None):
                    return False
    return True


def _add_box(weights, box, sign):
    # Corner differences uniquely encode coverage. Shared edges cancel.
    left, top, right, bottom = box
    for x, dx in ((left, 1), (right + 1, -1)):
        for y, dy in ((top, 1), (bottom + 1, -1)):
            value = weights.get((x, y), 0) + sign * dx * dy
            if value:
                weights[x, y] = value
            else:
                weights.pop((x, y), None)


def _block_total(proof, sheet, subtotals):
    """Prove an exact one- or two-copy total of a single unrounded SUM.

    Return None for unknown shapes, [] for a proven cancellation, or the
    duplicated details. Keep the usual overlap check for partial coverage.
    """
    if not proof:
        return None
    weights, divisor, areas = proof
    # A combined subtotal cell and detail range have at most eight corners.
    if len(weights) > 8:
        return None
    for area in areas:
        for x, y in (area[:2], area[2:]):
            candidate = subtotals.get((sheet.upper(), x, y))
            if not candidate:
                continue
            location, details = candidate
            cell = (x, y, x, y)
            expected = {}
            _add_box(expected, cell, 1)
            if weights == expected:
                return []
            _add_box(expected, details, 1)
            if weights == expected and divisor == 2:
                return []
            if divisor != 1 or area != cell:
                continue
            if weights != expected:
                # The subtotal itself cancels but its details remain twice.
                _add_box(expected, cell, -1)
                _add_box(expected, details, 1)
                if weights != expected:
                    continue
            text = _overlap_text("", details)
            return [(None, location, text, False)]
    return None


def _separate_blocks(area, sheet, pairs, tokens, cells):
    """Walk the already ordered overlaps once. Each SUM must close the next
    block exactly. Only absent cells before, between and after the blocks
    can be skipped."""
    x, y, right, bottom = area
    if x != right and y != bottom:
        return False
    vertical = x == right
    cursor, end = (y, bottom) if vertical else (x, right)
    gap_budget = 4096

    def blank(start, stop):
        # Cells start..stop-1 along the line are all absent.
        nonlocal gap_budget
        if start == stop:
            return True
        gap_budget -= stop - start
        if cells is None or gap_budget < 0:
            return False
        for i in range(start, stop):
            tick()
            ref = f"{get_column_letter(x)}{i}" if vertical else f"{get_column_letter(i)}{y}"
            if f"{sheet}!{ref}" in cells:
                return False
        return True

    for _, location, _, _ in pairs:
        tick()
        source = tokens.get(location)
        subtotal = subtotal_of("", sheet, source) if source else None
        if not subtotal or subtotal[0] != "sum" or subtotal[1] != sheet.upper() or subtotal[3]:
            return False
        left, top, last, low = subtotal[2]
        if vertical:
            if left != x or last != x:
                return False
            start, stop = top, low
        else:
            if top != y or low != y:
                return False
            start, stop = left, last
        if start < cursor or stop >= end or stop < start or not blank(cursor, start):
            return False
        col, row = (x, stop + 1) if vertical else (stop + 1, y)
        if location != f"{sheet}!{get_column_letter(col)}{row}":
            return False
        cursor = stop + 2
    # A total's range often runs on to the blank row above it.
    return blank(cursor, end + 1)


def double_counted(formulas: dict[str, str], cells=None) -> dict[str, list[tuple[str | None, str, str, bool]]]:
    """Totals that count a subtotal and some of the cells it adds up.

    ``formulas`` maps "Sheet!A1" locations to formula text (with "=").
    Returns {total location: [(range as written or None for separate terms, subtotal location, cells
    counted twice, whether the subtotal is rounded), ...]}, in the order of
    ``formulas``. A total that takes the subtotal back out (_cancelled) isn't
    listed.
    """
    # Subtotals by (upper-case sheet, column), then by the sheet and columns
    # they add up, so a range only looks at subtotals whose lines could lie
    # inside it. Each group holds (row, location, kind, box, rounded), sorted by row.
    by_column: dict[tuple[str, int], dict[tuple[str, int, int], list]] = defaultdict(
        lambda: defaultdict(list)
    )
    simple = {}
    columns: dict[str, set[int]] = defaultdict(set)
    # Only formulas that add something up, each read once.
    tokens = {
        location: _sum_tokens(formula) for location, formula in formulas.items() if _sums(formula)
    }
    for location, formula in formulas.items():
        tick()
        sheet, _, ref = location.rpartition("!")
        point = split_cell_id(ref)
        found = None
        if location in tokens and point and tokens[location]:
            found = subtotal_of("", sheet, tokens[location])
        if found is None:
            found = additive_subtotal(formula, sheet, point)
        if found is None:
            continue
        kind, target_sheet, box, rounded = found
        if kind == "sum" and not rounded and target_sheet == sheet.upper():
            simple[(target_sheet, *point)] = (location, box)
        group = (target_sheet, box[0], box[2])
        by_column[(sheet.upper(), point[0])][group].append((point[1], location, kind, box, rounded))
        columns[sheet.upper()].add(point[0])
    if not by_column:
        return {}
    rows = {}
    for key, groups in by_column.items():
        for group, entries in groups.items():
            entries.sort()
            rows[(key, group)] = [entry[0] for entry in entries]

    result: dict[str, list[tuple[str | None, str, str, bool]]] = {}
    for location, formula_tokens in tokens.items():
        tick()
        if not formula_tokens:
            continue
        sheet, _, _ref = location.rpartition("!")
        proof = _block_weights(formula_tokens, sheet) if simple and len(formula_tokens) > 3 else None
        block = _block_total(proof, sheet, simple)
        # A matching outer subtotal can itself contain other subtotals.
        half = proof[2][0] if proof and proof[1] == 2 and len(proof[2]) == 1 else None
        if block == [] and not half:
            continue
        pairs = []
        for kind, range_sheet, (c1, r1, c2, r2), text in summed_ranges("", sheet, formula_tokens):
            if c2 - c1 < _COLUMN_SCAN:
                cols = range(c1, c2 + 1)
            else:
                cols = sorted(col for col in columns.get(range_sheet, ()) if c1 <= col <= c2)
            found = []
            for col in cols:
                groups = by_column.get((range_sheet, col))
                if not groups:
                    continue
                for group, entries in groups.items():
                    # The subtotal adds up some of the range's columns...
                    if group[0] != range_sheet or group[2] < c1 or group[1] > c2:
                        continue
                    keys = rows[((range_sheet, col), group)]
                    for row, subtotal, sub_kind, sub_box, rounded in entries[
                        bisect_left(keys, r1) : bisect_right(keys, r2)
                    ]:
                        if subtotal == location or (kind == "subtotal" and sub_kind == "subtotal"):
                            continue
                        # ...and some of its rows.
                        if sub_box[3] < r1 or sub_box[1] > r2:
                            continue
                        if _cancelled(formula_tokens, sheet, (range_sheet, col, row), sub_kind):
                            continue
                        overlap = (
                            max(c1, sub_box[0]), max(r1, sub_box[1]),
                            min(c2, sub_box[2]), min(r2, sub_box[3]),
                        )
                        found.append((row, col, subtotal, _overlap_text(text, overlap), rounded))
            # Row by row, as the cells are stored.
            pairs.extend((text, subtotal, overlap, rounded) for _, _, subtotal, overlap, rounded in sorted(found))
        if half:
            if len(pairs) <= 1 and block == []:
                continue
            if len(pairs) > 1 and _separate_blocks(half, sheet, pairs, tokens, cells):
                continue
        if pairs or block:
            result[location] = pairs or block
    return result


def double_count_data(pairs, formulas) -> dict:
    """A finding's data for a total's pairs from double_counted: the
    subtotals (subtotal_locations), the cells counted twice through each, in the same
    order (references), and detail "rounded" when a subtotal is rounded."""
    first = {}
    for _, subtotal, overlap, rounded in pairs:
        first.setdefault(subtotal, (overlap, rounded))
    data = {
        "subtotal_locations": list(first),
        "references": [overlap for overlap, _ in first.values()],
    }
    if all(_single_sum(_sum_tokens(formulas[loc])) for loc in first):
        data["detail"] = "single_input"
    if any(rounded for _, rounded in first.values()):
        data["detail"] = "rounded"
    return data


# A formula that may only add: no operator but + (and a leading sign), no text.
_PLAIN_ADDITION = re.compile(r'=[+-]?[^*/^&<>=%"{}]*[+,:][^*/^&<>=%"{}]*')


def _added_terms(formula: str, own_sheet: str) -> list[tuple[str, str, _Box]] | None:
    """The references a formula adds, as (text as written, upper-case sheet,
    box), when it does nothing else: references joined by "+", SUM, commas
    inside SUM, parentheses, and a leading sign. Otherwise None."""
    if not _PLAIN_ADDITION.fullmatch(formula):
        return None
    tokens = plain_tokens(formula)
    if not tokens:
        return None
    terms, depth = [], 0
    for index, token in enumerate(tokens):
        if token.type == "OPERAND" and token.subtype == "RANGE":
            area = _area(token.value, own_sheet)
            if area is None:
                return None
            terms.append((token.value, *area))
        elif token.type == "FUNC" and token.subtype == "OPEN":
            if _function(token) != "SUM(":
                return None
            depth += 1
        elif token.type == "FUNC" and token.subtype == "CLOSE":
            depth -= 1
        elif token.type == "SEP" and token.subtype == "ARG":
            if depth == 0:
                return None
        elif token.type == "OPERATOR-INFIX":
            if token.value != "+":
                return None
        elif token.type == "OPERATOR-PREFIX":
            if index != 0:
                return None
        elif token.type != "PAREN":
            return None
    return terms


def _intersection(a: _Box, b: _Box) -> _Box | None:
    box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    return box if box[0] <= box[2] and box[1] <= box[3] else None


def added_twice(
    formulas: dict[str, str], skip: frozenset[str] | set[str] = frozenset()
) -> dict[str, tuple[str | None, list[tuple[str, _Box, str]]]]:
    """Sums that add some cells twice, for formulas that only add (see
    _added_terms) and aren't in ``skip``: one cell or range given in two
    terms (=C2+C3+C4+C3, =SUM(C2:C4,C3)), or a subtotal (as double_counted
    takes one) given with some of the cells it adds up (=B6+B3+B4 where B6 is
    =SUM(B2:B5)).

    Returns {location: (subtotal location or None, [(upper-case sheet, box,
    text) of the cells counted twice])}. A sum of one cell with itself
    (=B4+B4) isn't listed: doubling a cell that way is often meant.
    """
    located: dict[tuple[str, int, int], str] | None = None
    result = {}
    for location, formula in formulas.items():
        tick()
        if location in skip:
            continue
        sheet = location.rpartition("!")[0]
        terms = _added_terms(formula, sheet)
        if not terms or len(terms) < 2:
            continue
        if len({(s, b) for _, s, b in terms}) == 1 and terms[0][2][:2] == terms[0][2][2:]:
            continue  # =B4+B4
        twice = []
        for i, (text, s1, b1) in enumerate(terms):
            for _, s2, b2 in terms[i + 1:]:
                box = _intersection(b1, b2) if s1 == s2 else None
                if box:
                    twice.append((s1, box, _overlap_text(text, box)))
        if twice:
            result[location] = (None, twice)
            continue
        for i, (_text, term_sheet, box) in enumerate(terms):
            if box[:2] != box[2:]:
                continue
            if located is None:
                located = {}
                for loc in formulas:
                    point = split_cell_id(loc.rpartition("!")[2])
                    if point:
                        located[(loc.rpartition("!")[0].upper(), *point)] = loc
            inner = located.get((term_sheet, box[0], box[1]))
            if inner is None:
                continue
            inner_sheet = inner.rpartition("!")[0]
            found = subtotal_of(formulas[inner], inner_sheet) or additive_subtotal(
                formulas[inner], inner_sheet, split_cell_id(inner.rpartition("!")[2])
            )
            if found is None:
                continue
            _, details_sheet, details, _ = found
            for j, (other_text, other_sheet, other) in enumerate(terms):
                overlap = _intersection(details, other) if j != i and other_sheet == details_sheet else None
                if overlap:
                    twice.append((other_sheet, overlap, _overlap_text(other_text, overlap)))
            if twice:
                result[location] = (inner, twice)
                break
    return result


def holds_a_number(cells: dict, sheet: str | None, box: _Box) -> bool:
    """Whether a cell of the box (on the sheet named as the workbook names it)
    holds a number other than 0, looking at 1000 cells at most: a larger
    range is taken to hold numbers."""
    if sheet is None:
        return False
    c1, r1, c2, r2 = box
    for col in range(c1, c2 + 1):
        for row in range(r1, r2 + 1):
            if (col - c1) * (r2 - r1 + 1) + row - r1 >= 1000:
                return True
            cell = cells.get(f"{sheet}!{get_column_letter(col)}{row}")
            if cell is not None and cell.value_type == "number" and cell.value not in (0, None):
                return True
    return False
