"""Calculate a game formula on the Sales sheet, the way Excel would.

The game's answers come from here: a question's formula is a mistake when
the value it calculates differs from the value its goal asks for. Nobody
labels a question by hand.

This is independent of Attestory, which reads saved results and never
calculates SUMIFS or lookups. It covers only what the game's templates use
(SUM, SUBTOTAL 9, SUMIF, SUMIFS with plain criteria, INDEX, MATCH with 0,
XLOOKUP, OFFSET, ROUND, ABS, IFERROR, + - * /) and raises Unsupported for
anything else rather than guess. tests/test_game_pool.py checks it against
the saved results of every benchmark case.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.utils import column_index_from_string, get_column_letter


class Unsupported(Exception):
    """The formula uses something this evaluator doesn't calculate."""


@dataclass(frozen=True)
class Error:
    code: str  # "#N/A", "#REF!", "#VALUE!", "#DIV/0!"


@dataclass(frozen=True)
class Area:
    """A block of cells, top-left to bottom-right, 1-based."""

    top: int
    left: int
    bottom: int
    right: int

    @property
    def shape(self):
        return (self.bottom - self.top + 1, self.right - self.left + 1)

    def refs(self):
        for row in range(self.top, self.bottom + 1):
            for col in range(self.left, self.right + 1):
                yield f"{get_column_letter(col)}{row}"


_CELL = re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]+)$")


def _cell(text: str) -> tuple[int, int]:
    match = _CELL.match(text.upper())
    if not match:
        raise Unsupported(f"reference {text}")
    return int(match.group(2)), column_index_from_string(match.group(1))


def area(text: str) -> Area:
    first, _, last = text.partition(":")
    (r1, c1), (r2, c2) = _cell(first), _cell(last or first)
    return Area(min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))


def _tokens(formula: str) -> list[tuple[str, str]]:
    """(kind, value) pairs, spaces dropped and "B3 : B5" joined into one range."""
    out: list[tuple[str, str]] = []
    for token in Tokenizer(formula).items:
        if token.type == "WHITE-SPACE":
            continue
        if token.type == "OPERAND" and token.subtype == "RANGE" and token.value == ":":
            out.append(("join", ":"))
            continue
        kind = {
            ("OPERAND", "RANGE"): "ref", ("OPERAND", "NUMBER"): "num", ("OPERAND", "TEXT"): "text",
            ("FUNC", "OPEN"): "call", ("FUNC", "CLOSE"): "close", ("PAREN", "OPEN"): "(",
            ("PAREN", "CLOSE"): "close", ("SEP", "ARG"): ",",
            ("OPERATOR-INFIX", ""): "infix", ("OPERATOR-PREFIX", ""): "prefix",
        }.get((token.type, token.subtype))
        if kind is None:
            raise Unsupported(f"token {token.value!r}")
        if out and out[-1][0] == "join" and kind == "ref":
            out.pop()
            out[-1] = ("ref", out[-1][1] + ":" + token.value)
            continue
        out.append((kind, token.value))
    return out


class Sheet:
    """One sheet of values and formulas, "B3" -> number, text or "=formula"."""

    def __init__(self, cells: dict[str, object]):
        self.cells = {ref.upper(): value for ref, value in cells.items()}
        self._values: dict[str, object] = {}

    def formula(self, ref: str) -> str | None:
        value = self.cells.get(ref)
        return value if isinstance(value, str) and value.startswith("=") else None

    def value(self, ref: str):
        """The cell's value: None when empty, an Error, a number or text."""
        if ref not in self._values:
            formula = self.formula(ref)
            self._values[ref] = self.calculate(formula) if formula else self.cells.get(ref)
        return self._values[ref]

    def calculate(self, formula: str):
        parser = _Parser(self, _tokens(formula))
        result = parser.expression()
        if parser.at < len(parser.items):
            raise Unsupported(f"trailing {parser.items[parser.at][1]!r}")
        result = parser.scalar(result)
        return 0 if result is None else result


def _number(value):
    """A value used in arithmetic: empty is 0, text is #VALUE!."""
    if isinstance(value, Error):
        return value
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    return Error("#VALUE!")


def _tidy(number):
    """Whole floats as ints, so 1050.0 and 1050 compare and print alike."""
    if isinstance(number, float) and number.is_integer():
        return int(number)
    return number


class _Parser:
    def __init__(self, sheet: Sheet, items: list[tuple[str, str]]):
        self.sheet, self.items, self.at = sheet, items, 0

    def peek(self):
        return self.items[self.at] if self.at < len(self.items) else ("end", "")

    def take(self, kind=None):
        item = self.peek()
        if kind and item[0] != kind:
            raise Unsupported(f"expected {kind}, found {item[1]!r}")
        self.at += 1
        return item

    # Grammar: expression = term (+|- term)*; term = unary (*|/ unary)*;
    # unary = (+|-)* atom.
    def expression(self):
        left = self.term()
        while self.peek() in (("infix", "+"), ("infix", "-")):
            op = self.take()[1]
            left = self.arith(op, left, self.term())
        return left

    def term(self):
        left = self.unary()
        while self.peek() in (("infix", "*"), ("infix", "/")):
            op = self.take()[1]
            left = self.arith(op, left, self.unary())
        return left

    def unary(self):
        if self.peek()[0] == "prefix":
            op = self.take()[1]
            value = self.unary()
            if op == "+":
                return value
            number = _number(self.scalar(value))
            return number if isinstance(number, Error) else -number
        return self.atom()

    def atom(self):
        kind, text = self.take()
        if kind == "num":
            return _tidy(float(text))
        if kind == "text":
            return text[1:-1].replace('""', '"')
        if kind == "ref":
            if "!" in text:
                raise Unsupported("other sheets")
            return area(text)
        if kind == "(":
            value = self.expression()
            self.take("close")
            return value
        if kind == "call":
            name = text[:-1].upper()
            args = []
            if self.peek()[0] != "close":
                args.append(self.expression())
                while self.peek()[0] == ",":
                    self.take()
                    args.append(self.expression())
            self.take("close")
            return self.call(name, args)
        raise Unsupported(f"unexpected {text!r}")

    def scalar(self, value):
        """A single value: a one-cell area becomes its cell's value."""
        if isinstance(value, Area):
            if value.shape != (1, 1):
                raise Unsupported("a range where one value is expected")
            return self.sheet.value(next(value.refs()))
        return value

    def arith(self, op, left, right):
        a, b = _number(self.scalar(left)), _number(self.scalar(right))
        if isinstance(a, Error):
            return a
        if isinstance(b, Error):
            return b
        if op == "/":
            return Error("#DIV/0!") if b == 0 else _tidy(a / b)
        return _tidy({"+": a + b, "-": a - b, "*": a * b}[op])

    def values(self, area_: Area):
        return [self.sheet.value(ref) for ref in area_.refs()]

    def call(self, name, args):
        handler = getattr(self, "f_" + name, None)
        if handler is None:
            raise Unsupported(f"function {name}")
        return handler(*args)

    # SUM adds numbers in ranges and ignores text and empty cells there;
    # a number typed as an argument is added as it is.
    def f_SUM(self, *args):
        total = 0
        for arg in args:
            items = self.values(arg) if isinstance(arg, Area) else [_number(arg)]
            for item in items:
                if isinstance(item, Error):
                    return item
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    total += item
        return _tidy(total)

    # SUBTOTAL leaves out cells that are themselves SUBTOTALs, so a grand
    # total over a column of subtotals counts each number once.
    def f_SUBTOTAL(self, kind, *ranges):
        if self.scalar(kind) not in (9, 109) or not all(isinstance(r, Area) for r in ranges):
            raise Unsupported("SUBTOTAL other than 9")
        total = 0
        for range_ in ranges:
            for ref in range_.refs():
                formula = self.sheet.formula(ref) or ""
                if "SUBTOTAL(" in formula.upper():
                    continue
                item = self.sheet.value(ref)
                if isinstance(item, Error):
                    return item
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    total += item
        return _tidy(total)

    def _matches(self, cell, criterion):
        criterion = self.scalar(criterion)
        if isinstance(criterion, str):
            if re.search(r"^[<>=]|[*?~]", criterion):
                raise Unsupported("criteria with operators or wildcards")
            return isinstance(cell, str) and cell.lower() == criterion.lower()
        return isinstance(cell, (int, float)) and not isinstance(cell, bool) and cell == criterion

    # SUMIF sizes its sum range to the criteria range, from its top-left.
    def f_SUMIF(self, range_, criterion, sum_range=None):
        sum_range = sum_range or range_
        rows, cols = range_.shape
        sum_range = Area(sum_range.top, sum_range.left, sum_range.top + rows - 1, sum_range.left + cols - 1)
        return self._conditional_sum(sum_range, [(range_, criterion)])

    # SUMIFS needs every range the same shape, or it returns #VALUE!.
    def f_SUMIFS(self, sum_range, *pairs):
        if not pairs or len(pairs) % 2:
            raise Unsupported("SUMIFS arguments")
        conditions = list(zip(pairs[::2], pairs[1::2], strict=True))
        if any(r.shape != sum_range.shape for r, _ in conditions):
            return Error("#VALUE!")
        return self._conditional_sum(sum_range, conditions)

    def _conditional_sum(self, sum_range, conditions):
        total = 0
        lists = [(list(r.refs()), c) for r, c in conditions]
        for index, ref in enumerate(sum_range.refs()):
            if all(self._matches(self.sheet.value(refs[index]), c) for refs, c in lists):
                item = self.sheet.value(ref)
                if isinstance(item, Error):
                    return item
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    total += item
        return _tidy(total)

    def f_MATCH(self, wanted, range_, kind=1):
        if self.scalar(kind) != 0 or range_.shape[1] != 1 and range_.shape[0] != 1:
            raise Unsupported("MATCH other than exact")
        wanted = self.scalar(wanted)
        for position, ref in enumerate(range_.refs(), 1):
            if self._matches(self.sheet.value(ref), wanted):
                return position
        return Error("#N/A")

    # INDEX of a single column: the row'th cell, or #REF! outside it.
    def f_INDEX(self, range_, row, col=None):
        if col is not None or range_.shape[1] != 1:
            raise Unsupported("INDEX of more than one column")
        row = _number(self.scalar(row))
        if isinstance(row, Error):
            return row
        row = int(row)
        if row == 0:
            raise Unsupported("INDEX row 0 returns the whole column")
        if not 1 <= row <= range_.shape[0]:
            return Error("#REF!")
        return Area(range_.top + row - 1, range_.left, range_.top + row - 1, range_.left)

    def f_XLOOKUP(self, wanted, lookup, result, missing=None):
        if lookup.shape != result.shape:
            return Error("#VALUE!")
        wanted = self.scalar(wanted)
        for position, ref in enumerate(lookup.refs()):
            if self._matches(self.sheet.value(ref), wanted):
                cell = list(result.refs())[position]
                return area(cell)
        return Error("#N/A") if missing is None else self.scalar(missing)

    def f_OFFSET(self, base, rows, cols, height=None, width=None):
        rows, cols = self.scalar(rows), self.scalar(cols)
        height = base.shape[0] if height is None else self.scalar(height)
        width = base.shape[1] if width is None else self.scalar(width)
        top, left = base.top + rows, base.left + cols
        if top < 1 or left < 1:
            return Error("#REF!")
        return Area(top, left, top + height - 1, left + width - 1)

    # ROUND rounds halves away from zero, as Excel does.
    def f_ROUND(self, value, digits):
        value, digits = _number(self.scalar(value)), _number(self.scalar(digits))
        if isinstance(value, Error):
            return value
        exponent = Decimal(1).scaleb(-int(digits))
        result = Decimal(str(value)).quantize(exponent, rounding=ROUND_HALF_UP)
        return _tidy(float(result))

    def f_ABS(self, value):
        value = _number(self.scalar(value))
        return value if isinstance(value, Error) else abs(value)

    def f_IFERROR(self, value, fallback):
        value = self.scalar(value)
        return self.scalar(fallback) if isinstance(value, Error) else value
