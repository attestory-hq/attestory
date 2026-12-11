"""Rewrites of formula text that keep what the formula means in Excel.

Each works on the formula's tokens (openpyxl's tokenizer, as Attestory reads
formulas), so text in quotes and the space that is Excel's intersection
operator are never touched. Each returns None when it doesn't apply.
"""

from __future__ import annotations

import random
import re

from openpyxl.formula.tokenizer import Token, Tokenizer

_SIMPLE_SHEET = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_CELL = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)([0-9]+)")
_ROWS = re.compile(r"(\$?)([0-9]+)")


def tokens(formula: str) -> list[Token]:
    return Tokenizer(formula).items


def render(items: list[Token]) -> str:
    return "=" + "".join(item.value for item in items)


def _matching_close(items: list[Token], start: int) -> int:
    depth = 0
    for index in range(start, len(items)):
        item = items[index]
        if item.subtype == Token.OPEN:
            depth += 1
        elif item.subtype == Token.CLOSE:
            depth -= 1
            if depth == 0:
                return index
    raise ValueError("unbalanced formula")


# ------------------------------------------------------------------ invariance


def function_case(formula: str, rng: random.Random) -> str | None:
    """MATCH( -> match( or Match(: Excel's function names ignore case."""
    items = tokens(formula)
    calls = [item for item in items if item.type == Token.FUNC and item.subtype == Token.OPEN]
    if not calls:
        return None
    for item in calls:
        name = item.value[:-1]
        item.value = (name.lower() if rng.random() < 0.5 else name.title()) + "("
    changed = render(items)
    return changed if changed != formula else None


def whitespace(formula: str, rng: random.Random) -> str | None:
    """Spaces after argument commas and around arithmetic operators. Never
    next to a space already there (an intersection), never inside quotes."""
    items = tokens(formula)
    out, added = [], False
    for index, item in enumerate(items):
        before = items[index - 1] if index else None
        after = items[index + 1] if index + 1 < len(items) else None
        near_space = Token.WSPACE in {getattr(before, "type", None), getattr(after, "type", None)}
        if item.type == Token.OP_IN and item.value in {"+", "-", "*", "/", "&"} and not near_space and rng.random() < 0.7:
            out.append(f" {item.value} ")
            added = True
        elif item.type == Token.SEP and item.subtype == Token.ARG and not near_space and rng.random() < 0.7:
            out.append(item.value + " ")
            added = True
        else:
            out.append(item.value)
    return "=" + "".join(out) if added else None


def wrap_whole(formula: str, rng: random.Random) -> str | None:
    """=X -> =(X)."""
    return "=(" + formula[1:] + ")"


def wrap_call(formula: str, rng: random.Random) -> str | None:
    """MATCH(...) -> (MATCH(...)) for one call."""
    items = tokens(formula)
    calls = [i for i, item in enumerate(items) if item.type == Token.FUNC and item.subtype == Token.OPEN]
    if not calls:
        return None
    start = rng.choice(calls)
    end = _matching_close(items, start)
    values = [item.value for item in items]
    values[start] = "(" + values[start]
    values[end] = values[end] + ")"
    return "=" + "".join(values)


def wrap_range_argument(formula: str, rng: random.Random) -> str | None:
    """MATCH(6,A1:A4,1) -> MATCH(6,(A1:A4),1): a reference in parentheses is
    still the same reference, also where a function needs a range."""
    items = tokens(formula)
    found = []
    for index, item in enumerate(items):
        if item.type != Token.OPERAND or item.subtype != Token.RANGE or ":" not in item.value:
            continue
        before = items[index - 1] if index else None
        after = items[index + 1] if index + 1 < len(items) else None
        opens = before is not None and (before.type == Token.FUNC and before.subtype == Token.OPEN or before.type == Token.SEP)
        closes = after is not None and (after.type == Token.FUNC and after.subtype == Token.CLOSE or after.type == Token.SEP)
        if opens and closes:
            found.append(index)
    if not found:
        return None
    index = rng.choice(found)
    values = [item.value for item in items]
    values[index] = f"({values[index]})"
    return "=" + "".join(values)


def swap_terms(formula: str, rng: random.Random) -> str | None:
    """=F(...)+G(...) -> =G(...)+F(...) (or *): two whole calls added or
    multiplied are the same either way."""
    items = tokens(formula)
    if not items or items[0].type != Token.FUNC or items[0].subtype != Token.OPEN:
        return None
    first_end = _matching_close(items, 0)
    if first_end + 2 >= len(items):
        return None
    operator, second = items[first_end + 1], items[first_end + 2]
    if operator.type != Token.OP_IN or operator.value not in {"+", "*"}:
        return None
    if second.type != Token.FUNC or second.subtype != Token.OPEN:
        return None
    if _matching_close(items, first_end + 2) != len(items) - 1:
        return None
    left = "".join(item.value for item in items[: first_end + 1])
    right = "".join(item.value for item in items[first_end + 2 :])
    return f"={right}{operator.value}{left}"


# ------------------------------------------------------------------ references


def _split_sheet(operand: str) -> tuple[str | None, str]:
    if "!" not in operand:
        return None, operand
    sheet, _, ref = operand.rpartition("!")
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, ref


def quote_sheet(name: str) -> str:
    return name if _SIMPLE_SHEET.fullmatch(name) else "'" + name.replace("'", "''") + "'"


def text_mentions(formula: str, name: str) -> bool:
    """Whether text in quotes names ``name`` (INDIRECT("Data!A1")): renaming
    or moving that sheet's cells doesn't update text."""
    return any(
        item.type == Token.OPERAND and item.subtype == Token.TEXT and name.lower() in item.value.lower()
        for item in tokens(formula)
    )


def shift_rows(formula: str, own_sheet: str, sheet: str, at: int, count: int) -> str:
    """References to ``sheet``'s rows ``at`` and below, moved down ``count``
    rows, as Excel adjusts them when rows are inserted (absolute ones too)."""

    def move(row: str) -> str:
        return str(int(row) + count) if int(row) >= at else row

    items = tokens(formula)
    for item in items:
        if item.type != Token.OPERAND or item.subtype != Token.RANGE:
            continue
        target, ref = _split_sheet(item.value)
        if (target or own_sheet).lower() != sheet.lower():
            continue
        parts = ref.split(":")
        if all(_CELL.fullmatch(part) for part in parts):
            parts = [_CELL.sub(lambda m: m[1] + m[2] + m[3] + move(m[4]), part) for part in parts]
        elif all(_ROWS.fullmatch(part) for part in parts):
            parts = [_ROWS.sub(lambda m: m[1] + move(m[2]), part) for part in parts]
        else:
            continue  # whole columns, names: unchanged
        prefix = item.value[: len(item.value) - len(ref)]
        item.value = prefix + ":".join(parts)
    return render(items)


def rename_sheet(formula: str, old: str, new: str) -> str:
    items = tokens(formula)
    for item in items:
        if item.type == Token.OPERAND and item.subtype == Token.RANGE:
            target, ref = _split_sheet(item.value)
            if target is not None and target.lower() == old.lower():
                item.value = f"{quote_sheet(new)}!{ref}"
    return render(items)
