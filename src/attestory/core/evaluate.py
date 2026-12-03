"""Recompute simple formulas from the values saved in the workbook.

A file whose inputs were edited without recalculating (by editing the XML, or
by tools that write values but don't calculate) still carries the old saved
results: totals that no longer match their inputs, with nothing in the file
to show it. Excel and LibreOffice would recalculate on opening; previews,
viewers and anything reading the saved results would not.

Only formulas built from numbers, cell references, + - * / ^ %, and SUM, MIN,
MAX and AVERAGE are recomputed. Anything else (other functions, text,
comparisons, dates, errors, ranges larger than ``MAX_RANGE_CELLS``) is
skipped rather than guessed at, so a mismatch is a real one.
"""

from __future__ import annotations

import math
from dataclasses import replace

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils import column_index_from_string, get_column_letter

from attestory.core.align import _parse_reference, _split_operand
from attestory.core.workbook import Cell, WorkbookSnapshot

MAX_RANGE_CELLS = 10_000
_FUNCTIONS = {"SUM(", "MIN(", "MAX(", "AVERAGE("}


class _Skip(Exception):
    """The formula uses something this module doesn't recompute."""


def _close(first: float, second: float) -> bool:
    return abs(first - second) <= 1e-9 * max(1.0, abs(first), abs(second))


class _Evaluator:
    def __init__(self, snapshot: WorkbookSnapshot) -> None:
        self.cells: dict[tuple[str, str], Cell] = {}
        for location, cell in snapshot.cells.items():
            sheet, _, ref = location.rpartition("!")
            self.cells[(sheet.upper(), ref)] = cell
        self.names = {key.upper(): info for key, info in snapshot.defined_names.items()}
        self.sheets = {name.upper() for name in snapshot.sheets}

    def run(self, sheet: str, ref: str, formula: str) -> float:
        try:
            tokens = Tokenizer(formula).items
        except TokenizerError as error:
            raise _Skip from error
        if any(token.type == "WHITE-SPACE" for token in tokens):
            raise _Skip
        self.tokens, self.index = tokens, 0
        self.own = (sheet.upper(), ref)
        value = self.expression()
        if self.index != len(tokens) or not math.isfinite(value):
            raise _Skip
        return value

    # -- tokens --------------------------------------------------------
    def peek(self):
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self):
        token = self.peek()
        if token is None:
            raise _Skip
        self.index += 1
        return token

    def at(self, kind: str, value: str | None = None) -> bool:
        token = self.peek()
        return (
            token is not None
            and token.type == kind
            and (value is None or token.value == value)
        )

    # -- grammar: + - , * / , ^ , % , unary - , operands -----------------
    def expression(self) -> float:
        value = self.term()
        while self.at("OPERATOR-INFIX", "+") or self.at("OPERATOR-INFIX", "-"):
            operator = self.take().value
            other = self.term()
            value = value + other if operator == "+" else value - other
        return value

    def term(self) -> float:
        value = self.power()
        while self.at("OPERATOR-INFIX", "*") or self.at("OPERATOR-INFIX", "/"):
            operator = self.take().value
            other = self.power()
            if operator == "*":
                value *= other
            elif other == 0:
                raise _Skip
            else:
                value /= other
        return value

    def power(self) -> float:
        value = self.percent()
        while self.at("OPERATOR-INFIX", "^"):
            self.take()
            other = self.percent()
            try:
                value = value**other
            except (OverflowError, ZeroDivisionError) as error:
                raise _Skip from error
            if isinstance(value, complex):
                raise _Skip
        return value

    def percent(self) -> float:
        value = self.unary()
        while self.at("OPERATOR-POSTFIX", "%"):
            self.take()
            value /= 100
        return value

    def unary(self) -> float:
        if self.at("OPERATOR-PREFIX"):
            sign = self.take().value
            value = self.unary()
            return -value if sign == "-" else value
        return self.operand()

    def operand(self) -> float:
        token = self.take()
        if token.type == "OPERAND" and token.subtype == "NUMBER":
            return float(token.value)
        if token.type == "OPERAND" and token.subtype == "RANGE":
            locations = self.resolve(token.value)
            if len(locations) != 1:
                raise _Skip
            return self.number(locations[0])
        if token.type == "PAREN" and token.subtype == "OPEN":
            value = self.expression()
            if not self.at("PAREN"):
                raise _Skip
            self.take()
            return value
        if token.type == "FUNC" and token.subtype == "OPEN":
            return self.function(token.value.upper())
        raise _Skip

    def function(self, name: str) -> float:
        if name not in _FUNCTIONS:
            raise _Skip
        numbers: list[float] = []
        while True:
            token, following = self.peek(), (
                self.tokens[self.index + 1] if self.index + 1 < len(self.tokens) else None
            )
            if token is None:
                raise _Skip
            if (
                token.type == "OPERAND"
                and token.subtype == "RANGE"
                and following is not None
                and following.type in {"SEP", "FUNC"}
            ):
                # A reference argument: text, logical values and empty cells
                # in it are ignored, as Excel does.
                self.take()
                for location in self.resolve(token.value):
                    numbers.extend(self.range_number(location))
            else:
                numbers.append(self.expression())
            if self.at("SEP"):
                self.take()
                continue
            if self.at("FUNC"):
                self.take()
                break
            raise _Skip
        if name == "SUM(":
            total = 0.0
            for number in numbers:
                total += number
            return total
        if name == "AVERAGE(":
            if not numbers:
                raise _Skip
            total = 0.0
            for number in numbers:
                total += number
            return total / len(numbers)
        if not numbers:
            return 0.0
        return min(numbers) if name == "MIN(" else max(numbers)

    # -- references ----------------------------------------------------
    def resolve(self, operand: str) -> list[tuple[str, str]]:
        split = _split_operand(operand)
        if split is None:
            raise _Skip
        sheet, reference = split
        sheet = sheet or self.own[0]
        if sheet not in self.sheets:
            raise _Skip
        parsed = _parse_reference(reference)
        if parsed is None:
            return self.name(sheet, reference, explicit=split[0] is not None)
        if parsed[0][0] != "cell":
            raise _Skip
        cols = [column_index_from_string(m.group(2)) for _, m in parsed]
        rows = [int(m.group(4)) for _, m in parsed]
        first_col, last_col = min(cols), max(cols)
        first_row, last_row = min(rows), max(rows)
        if (last_col - first_col + 1) * (last_row - first_row + 1) > MAX_RANGE_CELLS:
            raise _Skip
        locations = [
            (sheet, f"{get_column_letter(col)}{row}")
            for row in range(first_row, last_row + 1)
            for col in range(first_col, last_col + 1)
        ]
        if self.own in locations:
            raise _Skip
        return locations

    def name(self, sheet: str, name: str, *, explicit: bool) -> list[tuple[str, str]]:
        info = self.names.get(f"{sheet}!{name}".upper())
        if info is None and not explicit:
            info = self.names.get(name.upper())
        if info is None or info.get("status") not in {"single", "range"}:
            raise _Skip
        targets = [info["location"]] if info["status"] == "single" else info["locations"]
        locations = []
        for target in targets:
            target_sheet, _, ref = target.rpartition("!")
            if target_sheet.upper() not in self.sheets:
                raise _Skip
            locations.append((target_sheet.upper(), ref))
        if self.own in locations:
            raise _Skip
        return locations

    def cell(self, location: tuple[str, str]) -> Cell | None:
        cell = self.cells.get(location)
        if cell is not None and (cell.uncalculated or cell.value_type == "error"):
            raise _Skip
        return cell

    def number(self, location: tuple[str, str]) -> float:
        cell = self.cell(location)
        if cell is None or cell.value_type == "empty":
            return 0.0
        if cell.value_type != "number":
            raise _Skip
        return float(cell.value)

    def range_number(self, location: tuple[str, str]) -> list[float]:
        cell = self.cell(location)
        if cell is not None and cell.value_type == "number":
            return [float(cell.value)]
        return []


def stale_results(snapshot: WorkbookSnapshot) -> list[dict]:
    """Formulas whose saved result doesn't match the saved values they use.

    Returns ``{"location", "formula", "saved", "calculated"}`` for each.
    """
    evaluator = _Evaluator(snapshot)
    stale = []
    for location, cell in snapshot.cells.items():
        if (
            not cell.is_formula
            or cell.formula_kind != "normal"
            or cell.value_type != "number"
        ):
            continue
        sheet, _, ref = location.rpartition("!")
        try:
            calculated = evaluator.run(sheet, ref, cell.formula)
        except _Skip:
            continue
        saved = float(cell.value)
        if not _close(calculated, saved):
            stale.append(
                {
                    "location": location,
                    "formula": cell.formula,
                    "saved": cell.value,
                    "calculated": float(f"{calculated:.15g}"),
                }
            )
    return stale


def calculate_missing(snapshot: WorkbookSnapshot) -> tuple[WorkbookSnapshot, list[str]]:
    """Fill in results for simple formulas saved without one.

    Files saved by scripts (openpyxl, most AI agents) store formulas without
    their results, so checks that read values can't run. Formulas this module
    can recompute get the result Excel would calculate, rounded to Excel's 15
    significant digits; a formula that uses another such formula is
    calculated once that one is. Anything else keeps no result.

    Returns the snapshot with those results and the locations filled in, in
    the snapshot's order. The original snapshot is not changed.
    """
    pending = [
        location
        for location, cell in snapshot.cells.items()
        if cell.uncalculated and cell.formula_kind == "normal"
    ]
    if not pending:
        return snapshot, []
    evaluator = _Evaluator(snapshot)
    cells = dict(snapshot.cells)
    filled: set[str] = set()
    progress = True
    while pending and progress:
        progress, remaining = False, []
        for location in pending:
            cell = cells[location]
            sheet, _, ref = location.rpartition("!")
            try:
                value = evaluator.run(sheet, ref, cell.formula)
            except _Skip:
                remaining.append(location)
                continue
            number = float(f"{value:.15g}")
            if number.is_integer() and abs(number) < 2**53:
                # Whole numbers read back from a saved file are ints.
                number = int(number)
            result = replace(cell, value=number, value_type="number")
            cells[location] = result
            evaluator.cells[(sheet.upper(), ref)] = result
            filled.add(location)
            progress = True
        pending = remaining
    if not filled:
        return snapshot, []
    order = [location for location in snapshot.cells if location in filled]
    return replace(snapshot, cells=cells), order
