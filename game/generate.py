"""Generate the game's questions on the Sales sheet, with answers and levels.

A question asks whether the formula in E2 returns one region's sale, or the
total of the four sales. Its Yes or No is calculated (game/evaluate.py):
No when the formula's value differs from the value asked for. Its level comes
from how complex the formula is (``complexity``), not from anyone's opinion
of how hard it is.

Templates combine a few ingredients (the function, which row the amounts
start on, absolute references, wrappers, an extra condition, how the total
row is written), so mistakes and correct formulas come out of the same
shapes and neither can be told apart by its form alone.
"""

from __future__ import annotations

import hashlib

from openpyxl.formula.tokenizer import Tokenizer

from game.evaluate import Error, Sheet, Unsupported

REGIONS = ("North", "South", "East", "West")
AMOUNTS = (100, 250, 300, 400)


def sales(total=None, result=None, regions=REGIONS, amounts=AMOUNTS) -> dict[str, object]:
    """The Sales sheet the page shows: rows 2-5, with a total in B6 if given."""
    cells: dict[str, object] = {"A1": "Region", "B1": "Amount", "C1": "Active", "E1": "Result"}
    for row, (region, amount) in enumerate(zip(regions, amounts, strict=True), 2):
        cells.update({f"A{row}": region, f"B{row}": amount, f"C{row}": 1})
    if total:
        cells.update(A6="Total", B6=total)
    if result:
        cells["E2"] = result
    return cells


# ------------------------------------------------------------- complexity
# One point for each function, each level of a function inside another,
# each arithmetic operator and each condition beyond SUMIFS's first.
# Brackets, $ signs, spaces and a leading + count for nothing: they can make
# a formula look harder without making it do more.
LEVELS = ((1, "One function"), (3, "Combined"), (None, "Nested"))


def complexity(formula: str) -> int:
    calls = depth = deepest = operators = extra = 0
    stack: list[str] = []
    arguments: list[int] = []
    for token in Tokenizer(formula).items:
        if token.type == "FUNC" and token.subtype == "OPEN":
            calls += 1
            depth += 1
            deepest = max(deepest, depth)
            stack.append(token.value.upper())
            arguments.append(1)
        elif token.type == "FUNC" and token.subtype == "CLOSE":
            depth -= 1
            name, count = stack.pop(), arguments.pop()
            if name == "SUMIFS(":
                extra += (count - 3) // 2
        elif token.type == "SEP" and token.subtype == "ARG" and arguments:
            arguments[-1] += 1
        elif token.type == "OPERATOR-INFIX" and token.value in "+-*/":
            operators += 1
    return calls + max(deepest - 1, 0) + operators + extra


def level(score: int) -> int:
    for number, (limit, _) in enumerate(LEVELS, 1):
        if limit is None or score <= limit:
            return number
    raise AssertionError


# -------------------------------------------------------------- templates
def _rows(column: str, shift: int, absolute: bool = False) -> str:
    dollar = "$" if absolute else ""
    return f"{dollar}{column}{dollar}{2 + shift}:{dollar}{column}{dollar}{5 + shift}"


def _lookups():
    """Find one region's sale. Mistakes put the amounts a row off the regions."""
    for region in REGIONS:
        key = f'"{region}"'
        for shift in (0, 1, -1):
            for absolute in (False, True):
                regions, amounts = _rows("A", 0, absolute), _rows("B", shift, absolute)
                base = {
                    "SUMIFS": f"SUMIFS({amounts},{regions},{key})",
                    "SUMIF": f"SUMIF({regions},{key},{amounts})",
                    "INDEX": f"INDEX({amounts},MATCH({key},{regions},0))",
                    "XLOOKUP": f"XLOOKUP({key},{regions},{amounts})",
                }
                for family, formula in base.items():
                    yield family, region, f"={formula}"
                    if not absolute:
                        yield f"IFERROR {family}", region, f"=IFERROR({formula},0)"
                if absolute:
                    continue
                # An extra condition on Active, its range aligned or a row off.
                for active_shift in (0, 1):
                    active = _rows("C", active_shift)
                    yield "SUMIFS 2", region, f"=SUMIFS({amounts},{regions},{key},{active},1)"
                    if active_shift == 0:
                        offset = "OFFSET(C2,0,0,4,1)"
                        yield "SUMIFS OFFSET", region, f"=SUMIFS({amounts},{regions},{key},{offset},1)"
                # MATCH()+n moves the row back, or a further row off.
                for step in (1, -1):
                    match = f"MATCH({key},{regions},0){'+' if step > 0 else '-'}1"
                    yield "INDEX step", region, f"=INDEX({amounts},{match})"
                    yield "ROUND INDEX step", region, f"=ROUND(INDEX({amounts},{match}),0)"
                # The same row step on amounts that start a row early and run
                # one row longer, so every region's row is still inside them.
                if shift == -1:
                    match = f"MATCH({key},{regions},0)+1"
                    yield "INDEX step", region, f"=INDEX(B1:B5,{match})"
                    yield "ROUND INDEX step", region, f"=ROUND(INDEX(B1:B5,{match}),0)"
                    yield "IFERROR INDEX step", region, f"=IFERROR(INDEX(B1:B5,{match}),0)"
                # The amounts written bottom to top: Excel reads them top to bottom.
                reverse = f"B{5 + shift}:B{2 + shift}"
                yield "SUMIFS reversed", region, f"=SUMIFS({reverse},{regions},{key})"


SUBTOTALS = ("=SUM(B2:B5)", "=SUBTOTAL(9,B2:B5)", "=B2+B3+B4+B5", "=ROUND(SUM(B2:B5),0)", "=SUM(B2:B3,B4:B5)")
TOTALS = (
    "=SUM(B2:B5)", "=SUM(B2:B6)", "=SUM($B$2:$B$6)", "=SUM(B2:B6)-B6", "=SUBTOTAL(9,B2:B6)",
    "=SUBTOTAL(9,B2:B5)", "=SUM(B2:B6)/2", "=SUM(B2:B5)+B6", "=SUM(B2:B6)-SUM(B2:B5)", "=B6",
    "=SUM(B2:B4)+B5", "=SUM(B2:B4,B5:B6)", "=SUM(B2:B6)-B5", "=ROUND(SUM(B2:B6)-B6,0)",
    "=IFERROR(SUM(B2:B6),0)", "=SUM(B2:B6)-SUM(B6)", "=B2+B3+B4+B5+B6", "=SUM(B3:B6)",
    "=ROUND(SUM(B2:B6)/2,0)", "=IFERROR(SUM(B2:B6)-B6,0)", "=ROUND(SUM(B2:B6)-SUM(B6),0)",
    "=IFERROR(SUM(B2:B6)-B5,0)", "=ROUND(SUM(B2:B6)+B6,0)", "=ROUND(SUBTOTAL(9,B2:B6)-B6,0)",
)


def _totals():
    """Add up every sale once, with a total already in B6."""
    for total in SUBTOTALS:
        for formula in TOTALS:
            yield total, formula


# -------------------------------------------------------------- questions
def _describe(value) -> str:
    if isinstance(value, Error):
        return f"the error {value.code}"
    if isinstance(value, str):
        return f'the text "{value}"'
    named = [r for r, a in zip(REGIONS, AMOUNTS, strict=True) if a == value]
    text = f"{value:,}"
    return f"{text}, {named[0]}’s sale" if named else text


def _identity(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:10]


# Other versions of the sheet: regions in another order, other amounts. A
# correct formula must reach its goal on all of them, not only on the sheet
# shown; one that reaches it only there is right by luck and left out.
OTHER_AMOUNTS = (130, 470, 60, 215)


def _versions():
    for amounts in (AMOUNTS, OTHER_AMOUNTS):
        for turn in range(len(REGIONS)):
            yield REGIONS[turn:] + REGIONS[:turn], amounts


def _goal_value(region, regions, amounts):
    return sum(amounts) if region is None else amounts[regions.index(region)]


def question(rule: str, family: str, formula: str, region: str | None, total: str | None = None) -> dict | None:
    """The question, or None when the formula is right only by luck or when
    its result can't be calculated on every version of the sheet."""
    try:
        value = Sheet(sales(total, formula)).value("E2")
        intended = _goal_value(region, REGIONS, AMOUNTS)
        mistake = value != intended
        if not mistake and any(
            Sheet(sales(total, formula, regions, amounts)).value("E2") != _goal_value(region, regions, amounts)
            for regions, amounts in _versions()
        ):
            return None
    except Unsupported:
        return None
    score = complexity(formula)
    shown = value.code if isinstance(value, Error) else value
    if mistake:
        why = f"No. E2 returns {_describe(value)}, not {_describe(intended)}."
    else:
        why = f"Yes. E2 returns {_describe(intended)}."
    # A question of fact, answered by the calculation: never "would you
    # flag it?", which asks for an opinion a careful reviewer could dispute.
    if region is None:
        ask = "Does E2 return the total of the four sales?"
    else:
        ask = f"Does E2 return {region}’s sale?"
    return {
        "id": _identity(formula, total or ""),
        "rule": rule,
        "family": family,
        "pattern": _identity(family, formula.replace(f'"{region}"', '""'), total or ""),
        "question": ask,
        "formula": formula,
        **({"total": total} if total else {}),
        "value": shown,
        "intended": intended,
        "answer": "no" if mistake else "yes",
        "why": why,
        "complexity": score,
        "level": level(score),
    }


def questions() -> list[dict]:
    """Every distinct question, in a stable order."""
    out, seen = [], set()
    candidates = [("ERR001", family, formula, region, None) for family, region, formula in _lookups()]
    candidates += [("ERR002", "total", formula, None, total) for total, formula in _totals()]
    for candidate in candidates:
        q = question(*candidate)
        if q and q["id"] not in seen:
            seen.add(q["id"])
            out.append(q)
    return out
