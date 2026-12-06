"""Totals that count a subtotal and the cells it adds up.

A total such as ``=SUM(B2:B10)`` over a column that holds a subtotal, say
``B6: =SUM(B3:B5)``, adds B3:B5 twice: once directly and once through B6. AI
edits often do this when they total a whole block, or a whole column, without
noticing the subtotal rows in it.

A subtotal here is a formula that is only ``=SUM(range)`` or
``=SUBTOTAL(9, range)`` (or 109). A total is any formula's SUM, or SUBTOTAL
9/109, whose range arguments contain both the subtotal's cell and its range.
SUBTOTAL skips other SUBTOTAL results, so a SUBTOTAL over SUBTOTAL subtotals
isn't reported.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from functools import lru_cache

from attestory.core.align import (
    parse_reference,
    range_box,
    split_cell_id,
    split_operand,
)
from attestory.core.formulas import tokenize

_Box = tuple[int, int, int, int]
_SUBTOTAL_SUMS = {"9", "109"}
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


def subtotal_of(formula: str, own_sheet: str, tokens=None) -> tuple[str, str, _Box] | None:
    """("sum" or "subtotal", sheet, box) when the formula is a simple subtotal."""
    if tokens is None:
        tokens = plain_tokens(formula) if _sums(formula) else None
    if not tokens or tokens[0].type != "FUNC" or tokens[-1].type != "FUNC":
        return None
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
    return None if area is None else (kind, area[0], area[1])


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


def double_counted(formulas: dict[str, str]) -> dict[str, list[tuple[str, str]]]:
    """Totals that count a subtotal and the cells it adds up.

    ``formulas`` maps "Sheet!A1" locations to formula text (with "=").
    Returns {total location: [(range as written, subtotal location), ...]},
    in the order of ``formulas``.
    """
    # Subtotals by (upper-case sheet, column), then by the sheet and columns
    # they add up, so a range only looks at subtotals whose lines could lie
    # inside it. Each group holds (row, location, kind, box), sorted by row.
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
        kind, target_sheet, box = found
        group = (target_sheet, box[0], box[2])
        by_column[(sheet.upper(), point[0])][group].append((point[1], location, kind, box))
        columns[sheet.upper()].add(point[0])
    if not by_column:
        return {}
    rows = {}
    for key, groups in by_column.items():
        for group, entries in groups.items():
            entries.sort()
            rows[(key, group)] = [entry[0] for entry in entries]

    result: dict[str, list[tuple[str, str]]] = {}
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
                    if group[0] != range_sheet or group[1] < c1 or group[2] > c2:
                        continue
                    keys = rows[((range_sheet, col), group)]
                    for row, subtotal, sub_kind, sub_box in entries[
                        bisect_left(keys, r1) : bisect_right(keys, r2)
                    ]:
                        if subtotal == location or (kind == "subtotal" and sub_kind == "subtotal"):
                            continue
                        if r1 <= sub_box[1] and sub_box[3] <= r2:
                            found.append((row, col, subtotal))
            # Row by row, as the cells are stored.
            pairs.extend((text, subtotal) for _, _, subtotal in sorted(found))
        if pairs:
            result[location] = pairs
    return result
