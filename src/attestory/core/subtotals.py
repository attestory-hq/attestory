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
either, when the formula is plainly a sum and difference of terms: see
_cancelled.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from functools import lru_cache

from openpyxl.utils import get_column_letter

from attestory.core.align import (
    parse_reference,
    range_box,
    split_cell_id,
    split_operand,
)
from attestory.core.formulas import tokenize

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


@lru_cache(maxsize=1 << 16)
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


def subtotal_of(formula: str, own_sheet: str, tokens=None) -> tuple[str, str, _Box, bool] | None:
    """("sum" or "subtotal", sheet, box, rounded) when the formula is a simple
    subtotal, rounded when it's in ROUND, ROUNDUP or ROUNDDOWN."""
    if tokens is None:
        tokens = plain_tokens(formula) if _sums(formula) else None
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


def summed_ranges(
    formula: str, own_sheet: str, tokens=None
) -> list[tuple[str, str, _Box, str]]:
    """The ranges a formula adds up with SUM or SUBTOTAL 9/109.

    Returns ("sum" or "subtotal", sheet, box, range as written) for each range
    given directly as an argument of one of those functions.
    """
    if tokens is None:
        tokens = plain_tokens(formula) if _sums(formula) else None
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


def _terms(tokens):
    """The formula's top-level terms as [(1 or -1, tokens)] when it is a sum
    and difference of terms: only + and - join them at its top level (*, / and
    ^ stay inside a term). None for any other formula."""
    terms, sign, current, depth = [], 1, [], 0
    for token in tokens:
        if token.type in {"FUNC", "PAREN"}:
            depth += 1 if token.subtype == "OPEN" else -1
        elif depth == 0 and token.type == "OPERATOR-INFIX":
            if token.value in {"+", "-"}:
                terms.append((sign, current))
                sign, current = (1 if token.value == "+" else -1), []
                continue
            if token.value not in {"*", "/", "^"}:
                return None
        current.append(token)
    terms.append((sign, current))
    signed = []
    for sign, term in terms:
        while term and term[0].type == "OPERATOR-PREFIX":
            sign = -sign if term[0].value == "-" else sign
            term = term[1:]
        if not term:
            return None
        signed.append((sign, term))
    return signed


def _holds(area, point) -> bool:
    sheet, (c1, r1, c2, r2) = area
    return sheet == point[0] and c1 <= point[1] <= c2 and r1 <= point[2] <= r2


def _cancelled(tokens, own_sheet: str, point: tuple[str, int, int]) -> bool:
    """Whether the formula takes the subtotal at ``point`` (upper-case sheet,
    column, row) back out as often as it adds it up.

    Only when the formula is a sum and difference of terms, every range that
    holds the subtotal is a whole argument of a SUM or SUBTOTAL that is itself
    a term added at the top level, every other reference to it is a term of
    its own, and those terms take it out exactly as often as it's added:
    =SUM(B2:B6)-B6 is, =SUM(B2:B6)-B2, =SUM(B2:B6)+B6-B6, =SUM(B2:B6)-B6*0.5
    and =SUM(B2:B6)-MAX(B6,0) aren't.
    """
    terms = _terms(tokens)
    if terms is None:
        return False
    references = 0
    for token in tokens:
        if token.type == "OPERAND" and token.subtype == "RANGE":
            area = _area(token.value, own_sheet)
            references += area is not None and _holds(area, point)
    cell = (point[0], (point[1], point[2], point[1], point[2]))
    counted = accounted = 0
    for sign, term in terms:
        if len(term) == 1 and term[0].type == "OPERAND" and term[0].subtype == "RANGE":
            if _area(term[0].value, own_sheet) == cell:
                counted += sign
                accounted += 1
        elif (
            sign == 1
            and term[0].type == "FUNC"
            and _function(term[0]) in {"SUM(", "SUBTOTAL("}
            and _closing(term, 0) == len(term) - 1
        ):
            for _, sheet, box, _ in summed_ranges("", own_sheet, tuple(term)):
                if _holds((sheet, box), point):
                    counted += 1
                    accounted += 1
    return accounted == references and counted == 0


def _overlap_text(text: str, box: _Box) -> str:
    """The cells of ``box`` as a reference, on the sheet ``text`` names."""
    prefix = text[: text.rindex("!") + 1] if "!" in text else ""
    c1, r1, c2, r2 = box
    start = f"{get_column_letter(c1)}{r1}"
    end = f"{get_column_letter(c2)}{r2}"
    return prefix + (start if start == end else f"{start}:{end}")


def double_counted(formulas: dict[str, str]) -> dict[str, list[tuple[str, str, str, bool]]]:
    """Totals that count a subtotal and some of the cells it adds up.

    ``formulas`` maps "Sheet!A1" locations to formula text (with "=").
    Returns {total location: [(range as written, subtotal location, cells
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
    columns: dict[str, set[int]] = defaultdict(set)
    # Only formulas that add something up, each read once.
    tokens = {
        location: plain_tokens(formula) for location, formula in formulas.items() if _sums(formula)
    }
    for location, formula_tokens in tokens.items():
        sheet, _, ref = location.rpartition("!")
        point = split_cell_id(ref)
        found = subtotal_of("", sheet, formula_tokens) if point and formula_tokens else None
        if found is None:
            continue
        kind, target_sheet, box, rounded = found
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

    result: dict[str, list[tuple[str, str, str, bool]]] = {}
    for location, formula_tokens in tokens.items():
        if not formula_tokens:
            continue
        sheet, _, _ref = location.rpartition("!")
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
                        if _cancelled(formula_tokens, sheet, (range_sheet, col, row)):
                            continue
                        overlap = (
                            max(c1, sub_box[0]), max(r1, sub_box[1]),
                            min(c2, sub_box[2]), min(r2, sub_box[3]),
                        )
                        found.append((row, col, subtotal, _overlap_text(text, overlap), rounded))
            # Row by row, as the cells are stored.
            pairs.extend((text, subtotal, overlap, rounded) for _, _, subtotal, overlap, rounded in sorted(found))
        if pairs:
            result[location] = pairs
    return result


def double_count_data(pairs) -> dict:
    """A finding's data for a total's pairs from double_counted: the
    subtotals (locations), the cells counted twice through each, in the same
    order (references), and detail "rounded" when a subtotal is rounded."""
    first = {}
    for _, subtotal, overlap, rounded in pairs:
        first.setdefault(subtotal, (overlap, rounded))
    data = {
        "locations": list(first),
        "references": [overlap for overlap, _ in first.values()],
    }
    if any(rounded for _, rounded in first.values()):
        data["detail"] = "rounded"
    return data
