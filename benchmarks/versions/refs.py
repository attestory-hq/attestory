"""References in formula text: moved as Excel moves them, or renamed.

Works on the formula's tokens (openpyxl's tokenizer, as Attestory reads
formulas), so text in quotes is never touched.
"""

from __future__ import annotations

import re

from openpyxl.formula.tokenizer import Token, Tokenizer
from openpyxl.utils import column_index_from_string, get_column_letter

_CELL = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)([0-9]+)")
_ROWS = re.compile(r"(\$?)([0-9]+)")
_COLS = re.compile(r"(\$?)([A-Za-z]{1,3})")
_SIMPLE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")


def split_sheet(operand: str) -> tuple[str | None, str]:
    if "!" not in operand:
        return None, operand
    sheet, _, ref = operand.rpartition("!")
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, ref


def quote(sheet: str) -> str:
    return sheet if _SIMPLE.fullmatch(sheet) else "'" + sheet.replace("'", "''") + "'"


def ranges(formula: str):
    """(token, sheet or None, ref) of each reference operand."""
    for item in Tokenizer(formula).items:
        if item.type == Token.OPERAND and item.subtype == Token.RANGE:
            sheet, ref = split_sheet(item.value)
            yield item, sheet, ref


def _rewrite(formula: str, own_sheet: str, sheet: str, change) -> str:
    items = Tokenizer(formula).items
    for item in items:
        if item.type != Token.OPERAND or item.subtype != Token.RANGE:
            continue
        target, ref = split_sheet(item.value)
        if (target or own_sheet).lower() != sheet.lower():
            continue
        new = change(ref)
        if new is not None:
            item.value = item.value[: len(item.value) - len(ref)] + new
    return "=" + "".join(item.value for item in items)


def shift_rows(formula: str, own_sheet: str, sheet: str, at: int, count: int) -> str:
    """References to rows ``at`` and below on ``sheet`` moved by ``count``
    (negative: rows deleted above them; references into deleted rows aren't
    handled, so delete only rows nothing refers to)."""

    def move(row: str) -> str:
        return str(int(row) + count) if int(row) >= at else row

    def change(ref: str):
        parts = ref.split(":")
        if all(_CELL.fullmatch(p) for p in parts):
            return ":".join(_CELL.sub(lambda m: m[1] + m[2] + m[3] + move(m[4]), p) for p in parts)
        if all(_ROWS.fullmatch(p) for p in parts):
            return ":".join(_ROWS.sub(lambda m: m[1] + move(m[2]), p) for p in parts)
        return None

    return _rewrite(formula, own_sheet, sheet, change)


def swap_columns(formula: str, own_sheet: str, sheet: str, a: int, b: int) -> str:
    """References to column ``a`` on ``sheet`` pointed at ``b`` and back:
    two columns moved past each other, references following their cells.

    A range covers its cells' new places, first column first, as Excel
    writes it: one holding both columns keeps its extent (A2:B7 stays A2:B7,
    though its columns' order changed), and one holding only one of them
    grows or shrinks to where that column went."""

    def moved(index: int) -> int:
        return b if index == a else a if index == b else index

    def col(letters: str) -> str:
        return get_column_letter(moved(column_index_from_string(letters.upper())))

    def span(first: str, last: str) -> tuple[str, str]:
        start, end = column_index_from_string(first.upper()), column_index_from_string(last.upper())
        cols = [moved(i) for i in range(min(start, end), max(start, end) + 1)]
        return get_column_letter(min(cols)), get_column_letter(max(cols))

    def change(ref: str):
        parts = ref.split(":")
        if all(_CELL.fullmatch(p) for p in parts):
            if len(parts) == 1:
                return _CELL.sub(lambda m: m[1] + col(m[2]) + m[3] + m[4], ref)
            first, last = (_CELL.fullmatch(p) for p in parts)
            lo, hi = span(first[2], last[2])
            return f"{first[1]}{lo}{first[3]}{first[4]}:{last[1]}{hi}{last[3]}{last[4]}"
        if all(_COLS.fullmatch(p) for p in parts):
            if len(parts) == 1:
                return _COLS.sub(lambda m: m[1] + col(m[2]), ref)
            first, last = (_COLS.fullmatch(p) for p in parts)
            lo, hi = span(first[2], last[2])
            return f"{first[1]}{lo}:{last[1]}{hi}"
        return None

    return _rewrite(formula, own_sheet, sheet, change)


def rename_sheet(formula: str, old: str, new: str) -> str:
    items = Tokenizer(formula).items
    for item in items:
        if item.type == Token.OPERAND and item.subtype == Token.RANGE:
            target, ref = split_sheet(item.value)
            if target is not None and target.lower() == old.lower():
                item.value = f"{quote(new)}!{ref}"
    return "=" + "".join(item.value for item in items)


def refers_to(formula: str, own_sheet: str, sheet: str) -> bool:
    return any((target or own_sheet).lower() == sheet.lower() for _, target, _ in ranges(formula))
