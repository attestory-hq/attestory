"""Formula text helpers shared by the workbook reader and the audit."""

from __future__ import annotations

import re
from collections import Counter

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

# An external reference names another workbook in brackets before a sheet or
# defined name and a "!": [1]Sheet1!A1, '[Book.xlsx]Q4 Plan'!B4, [1]!Rate.
# Sheet names cannot contain brackets, so structured references such as
# Table1[Amount] or Table1[[#This Row],[Amount]] never match.
EXTERNAL_REFERENCE = re.compile(r"\[[^\[\]]+\][^!\[\]]*!")


def formula_text(raw: object, data_type: str | None) -> str | None:
    """Return the formula text of an openpyxl cell value, or None.

    openpyxl returns ordinary formulas as strings, array (CSE) formulas as
    ArrayFormula objects and what-if data tables as DataTableFormula objects.
    A string is a formula only when its cell's ``data_type`` is "f": text such
    as "=D13/D2-1" typed into a cell reads the same, but Excel shows it
    instead of calculating it.
    """
    if isinstance(raw, str):
        return raw if data_type == "f" and raw.startswith("=") else None
    if isinstance(raw, ArrayFormula):
        text = raw.text or ""
        return text if text.startswith("=") else f"={text}"
    if isinstance(raw, DataTableFormula):
        inputs = ",".join(value for value in (raw.r1, raw.r2) if value)
        return f"=TABLE({inputs})"
    return None


def formula_kind(raw: object) -> str:
    if isinstance(raw, ArrayFormula):
        return "array"
    if isinstance(raw, DataTableFormula):
        return "data_table"
    return "normal"


# Formulas made only of these characters have no text, spaces, arrays,
# brackets or error codes, so tokenizing them can't fail and gives back their
# characters: normalizing is uppercasing.
_PLAIN_FORMULA = re.compile(r"=[A-Za-z0-9$:!._,+\-*/^&=<>%()]*")


def _parens_close_in_order(formula: str) -> bool:
    depth = 0
    for char in formula:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                return False
    return True


def normalize_formula(formula: str | None) -> str | None:
    """Normalize formula tokens without changing quoted text or intersections."""
    if not formula or not formula.startswith("="):
        return None
    if _PLAIN_FORMULA.fullmatch(formula) and _parens_close_in_order(formula):
        return formula[1:].upper()
    return _normalize_tokens(formula)


def _normalize_tokens(formula: str) -> str:
    try:
        tokens = Tokenizer(formula).items
    except TokenizerError:
        return formula

    normalized = []
    for index, token in enumerate(tokens):
        if token.type == "WHITE-SPACE":
            # A space between two ranges is Excel's intersection operator.
            previous = next(
                (
                    item
                    for item in reversed(tokens[:index])
                    if item.type != "WHITE-SPACE"
                ),
                None,
            )
            following = next(
                (item for item in tokens[index + 1 :] if item.type != "WHITE-SPACE"),
                None,
            )
            if (
                previous is not None
                and following is not None
                and (
                    (previous.type == "PAREN" and previous.subtype == "CLOSE")
                    or (previous.type == "OPERAND" and previous.subtype == "RANGE")
                )
                and (
                    (following.type == "PAREN" and following.subtype == "OPEN")
                    or (following.type == "OPERAND" and following.subtype == "RANGE")
                )
            ):
                normalized.append(" ")
            continue
        if token.type == "OPERAND" and token.subtype == "TEXT":
            normalized.append(token.value)
        else:
            normalized.append(token.value.upper())
    return "".join(normalized)


def has_external_reference(formula: str) -> bool:
    """Return whether a formula refers to another workbook."""
    # Every external reference has a "[": skip tokenizing most formulas.
    if "[" not in formula:
        return False
    try:
        operands = [
            token.value
            for token in Tokenizer(formula).items
            if token.type == "OPERAND" and token.subtype == "RANGE"
        ]
    except TokenizerError:
        operands = [formula]
    return any(EXTERNAL_REFERENCE.search(operand) for operand in operands)


_ARITHMETIC_OPERATORS = {"+", "-", "*", "/"}


def _formula_terms(formula: str | None) -> tuple[Counter, Counter, Counter] | None:
    """References, arithmetic constants and all numbers of a formula, as multisets.

    A constant is a number that is a direct operand of + - * / (with its sign),
    as in ``SUM(B2:B10)+5000`` or ``B4*1.1``. Numbers that are function
    arguments or comparisons, as in ``ROUND(B4,2)`` or ``IF(A1>5,...)``, are not
    constants, but they are among the numbers.
    """
    if not formula:
        return None
    body = formula.removeprefix("=")
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    try:
        tokens = [t for t in Tokenizer("=" + body).items if t.type != "WHITE-SPACE"]
    except TokenizerError:
        return None

    def is_arithmetic(token) -> bool:
        return (
            token is not None
            and token.type == "OPERATOR-INFIX"
            and token.value in _ARITHMETIC_OPERATORS
        )

    references: Counter = Counter()
    constants: Counter = Counter()
    numbers: Counter = Counter()
    for index, token in enumerate(tokens):
        if token.type != "OPERAND":
            continue
        if token.subtype == "RANGE":
            references[token.value.upper()] += 1
            continue
        if token.subtype != "NUMBER":
            continue
        start = index
        sign = ""
        if index and tokens[index - 1].type == "OPERATOR-PREFIX":
            start = index - 1
            sign = "-" if tokens[index - 1].value == "-" else ""
        end = index
        if index + 1 < len(tokens) and tokens[index + 1].type == "OPERATOR-POSTFIX":
            end = index + 1
        before = tokens[start - 1] if start else None
        after = tokens[end + 1] if end + 1 < len(tokens) else None
        suffix = tokens[end].value if end != index else ""
        number = f"{sign}{token.value}{suffix}"
        numbers[number] += 1
        if is_arithmetic(before) or is_arithmetic(after):
            constants[number] += 1
    return references, constants, numbers


def added_constants(old_formula: str | None, new_formula: str | None) -> list[str]:
    """Constants added to a formula that still uses all of its references.

    ``=SUM(B2:B10)`` -> ``=SUM(B2:B10)+5000`` returns ``["5000"]``: the
    calculation is unchanged except for a typed number, a common way to force
    a total. A rewrite that drops a reference returns nothing.
    """
    old_terms = _formula_terms(old_formula)
    new_terms = _formula_terms(new_formula)
    if old_terms is None or new_terms is None:
        return []
    old_references, old_constants, _ = old_terms
    new_references, new_constants, _ = new_terms
    if not old_references or old_references - new_references:
        return []
    return list((new_constants - old_constants).elements())


_LIMIT_FUNCTIONS = {"MAX", "MIN"}


def _lone_number(tokens: list) -> str | None:
    """A function argument that is only a number, as ``-20000`` or ``5%``."""
    sign = suffix = ""
    if tokens and tokens[0].type == "OPERATOR-PREFIX":
        sign = "-" if tokens[0].value == "-" else ""
        tokens = tokens[1:]
    if len(tokens) == 2 and tokens[1].type == "OPERATOR-POSTFIX":
        suffix = tokens[1].value
        tokens = tokens[:1]
    if len(tokens) == 1 and tokens[0].type == "OPERAND" and tokens[0].subtype == "NUMBER":
        return f"{sign}{tokens[0].value}{suffix}"
    return None


def _limits(formula: str) -> Counter | None:
    """(MAX or MIN, number) for each number passed directly to MAX or MIN."""
    body = formula.removeprefix("=")
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    try:
        tokens = [t for t in Tokenizer("=" + body).items if t.type != "WHITE-SPACE"]
    except TokenizerError:
        return None
    limits: Counter = Counter()
    # One frame per open function or parenthesis: its name (None unless a
    # function) and its arguments' tokens at that depth.
    stack: list[tuple[str | None, list[list]]] = []
    for token in tokens:
        if token.subtype == "OPEN":
            if stack:
                stack[-1][1][-1].append(token)
            name = token.value[:-1].upper() if token.type == "FUNC" else None
            stack.append((name, [[]]))
        elif token.subtype == "CLOSE" and stack:
            name, arguments = stack.pop()
            if name in _LIMIT_FUNCTIONS:
                for argument in arguments:
                    number = _lone_number(argument)
                    if number is not None:
                        limits[(name, number)] += 1
        elif token.type == "SEP" and token.subtype == "ARG" and stack:
            stack[-1][1].append([])
        elif stack:
            stack[-1][1][-1].append(token)
    return limits


def added_limits(old_formula: str | None, new_formula: str | None) -> list[tuple[str, str]]:
    """Typed limits a formula gained through MAX or MIN, keeping its references.

    ``=SUM(D2:D13)`` -> ``=MAX(SUM(D2:D13),20000)`` returns
    ``[("MAX", "20000")]``: the total can no longer fall below 20000, however
    its inputs change. Only numbers passed directly to MAX or MIN count, so
    ``ROUND(x,2)`` and ``ROUNDUP``/``ROUNDDOWN`` digits never do. A rewrite
    that drops a reference returns nothing.
    """
    old_terms = _formula_terms(old_formula)
    new_terms = _formula_terms(new_formula)
    if old_terms is None or new_terms is None:
        return []
    old_references, new_references = old_terms[0], new_terms[0]
    if not old_references or old_references - new_references:
        return []
    old_limits, new_limits = _limits(old_formula), _limits(new_formula)
    if old_limits is None or new_limits is None:
        return []
    return list((new_limits - old_limits).elements())


def _calls(formula: str | None) -> list[tuple[str, list[str]]] | None:
    """Each function call in a formula: (name, arguments as written).

    Names are upper case without Excel's ``_xlfn.`` prefix; an omitted
    argument is "". Calls are listed as they close, inner ones first.
    """
    if not formula:
        return None
    body = formula.removeprefix("=")
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    try:
        tokens = [t for t in Tokenizer("=" + body).items if t.type != "WHITE-SPACE"]
    except TokenizerError:
        return None
    calls = []
    stack: list[tuple[str | None, list[list[str]]]] = []
    for token in tokens:
        if token.subtype == "OPEN":
            if stack:
                stack[-1][1][-1].append(token.value)
            name = (
                token.value[:-1].upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
                if token.type == "FUNC"
                else None
            )
            stack.append((name, [[]]))
        elif token.subtype == "CLOSE" and stack:
            name, arguments = stack.pop()
            written = ["".join(argument) for argument in arguments]
            if stack:
                # The opener is already there: add the call's arguments.
                stack[-1][1][-1].append(",".join(written) + token.value)
            if name is not None:
                calls.append((name, written))
        elif token.type == "SEP" and token.subtype == "ARG" and stack:
            stack[-1][1].append([])
        elif stack:
            stack[-1][1][-1].append(token.value)
    return calls


def _by_name(calls: list[tuple[str, list[str]]], names: set[str]) -> dict[str, list[list[str]]]:
    found: dict[str, list[list[str]]] = {}
    for name, arguments in calls:
        if name in names:
            found.setdefault(name, []).append(arguments)
    return found


def _argument(arguments: list[str], index: int) -> str:
    return arguments[index].upper() if index < len(arguments) else ""


_ERROR_CATCHERS = {"IFERROR", "IFNA"}


def hidden_errors(old_formula: str | None, new_formula: str | None) -> list[tuple[str, str]]:
    """Ways a changed formula newly turns errors into a value.

    ``=C2/B2-1`` -> ``=IFERROR(C2/B2-1,0)`` returns ``[("IFERROR", "0")]``:
    a division by zero or a broken input now shows 0 instead of an error.
    IFERROR and IFNA calls the formula gained count, and so does a not-found
    value given to an XLOOKUP that had none (``("XLOOKUP", "0")``).
    """
    old_calls, new_calls = _calls(old_formula), _calls(new_formula)
    if old_calls is None or new_calls is None:
        return []
    old = _by_name(old_calls, _ERROR_CATCHERS | {"XLOOKUP"})
    new = _by_name(new_calls, _ERROR_CATCHERS | {"XLOOKUP"})
    hidden = []
    for name in sorted(_ERROR_CATCHERS):
        before = Counter(_argument(arguments, 1) for arguments in old.get(name, []))
        after = Counter(_argument(arguments, 1) for arguments in new.get(name, []))
        extra = sum(after.values()) - sum(before.values())
        if extra > 0:
            gained = list((after - before).elements()) or list(after.elements())
            hidden.extend((name, fallback) for fallback in gained[:extra])
    old_lookups, new_lookups = old.get("XLOOKUP", []), new.get("XLOOKUP", [])
    if len(old_lookups) == len(new_lookups):
        for before, after in zip(old_lookups, new_lookups, strict=True):
            if not _argument(before, 3) and _argument(after, 3):
                hidden.append(("XLOOKUP", after[3]))
    return hidden


# For each lookup function: the argument that says how to match, the values
# meaning an exact match (including "" for omitted), and those meaning an
# approximate one.
_MATCH_MODES = {
    "MATCH": (2, {"0"}, {"", "1", "-1"}),
    "VLOOKUP": (3, {"FALSE", "0"}, {"", "TRUE", "1"}),
    "HLOOKUP": (3, {"FALSE", "0"}, {"", "TRUE", "1"}),
    "XLOOKUP": (4, {"", "0"}, {"1", "-1"}),
    "XMATCH": (2, {"", "0"}, {"1", "-1"}),
}


def approximate_lookups(
    old_formula: str | None, new_formula: str | None
) -> list[tuple[str, str, str]]:
    """Lookups a changed formula switched from an exact to an approximate match.

    ``MATCH(k,A2:A9,0)`` -> ``MATCH(k,A2:A9,1)`` returns
    ``[("MATCH", "0", "1")]``; an omitted argument is "". An approximate
    match returns the nearest value when the key is missing, and wrong
    results unless the data is sorted. Calls are compared in order, only
    when the formula has as many calls of that function as before.
    """
    old_calls, new_calls = _calls(old_formula), _calls(new_formula)
    if old_calls is None or new_calls is None:
        return []
    old = _by_name(old_calls, set(_MATCH_MODES))
    new = _by_name(new_calls, set(_MATCH_MODES))
    changed = []
    for name, (index, exact, approximate) in _MATCH_MODES.items():
        before_calls, after_calls = old.get(name, []), new.get(name, [])
        if len(before_calls) != len(after_calls):
            continue
        for before, after in zip(before_calls, after_calls, strict=True):
            was, now = _argument(before, index), _argument(after, index)
            if was in exact and now in approximate:
                changed.append((name, was, now))
    return changed


def replaced_references(
    old_formula: str | None, new_formula: str | None
) -> tuple[list[str], list[str]]:
    """References a formula dropped and the typed numbers it gained instead.

    ``=D3*(1+Inputs!$B$3)`` -> ``=D3*(1+0.15)`` returns
    ``(["INPUTS!$B$3"], ["0.15"])``: the formula no longer follows its input.
    Any new number counts, whether it is calculated with, compared with
    (``IF(F2>1000,...)``) or passed to a function. Returns two empty lists
    unless the formula both dropped a reference and gained a number, so a
    rewritten or narrowed range on its own is not reported here.
    """
    old_terms = _formula_terms(old_formula)
    new_terms = _formula_terms(new_formula)
    if old_terms is None or new_terms is None:
        return [], []
    old_references, _, old_numbers = old_terms
    new_references, _, new_numbers = new_terms
    dropped = list((old_references - new_references).elements())
    added = list((new_numbers - old_numbers).elements())
    if not dropped or not added:
        return [], []
    return dropped, added


def _operand_sheets(operand: str) -> list[str]:
    """Sheet names a range operand refers to, unquoted, as written.

    ``'Q4 Plan'!B4`` -> ``["Q4 Plan"]``; ``Jan:Dec!B4`` (a 3D reference) ->
    ``["Jan", "Dec"]``; ``Inputs!A1:Inputs!B2`` -> ``["Inputs", "Inputs"]``.
    """
    sheets = []
    start = 0  # where the text before the next "!" starts
    after_sheet = False
    index = 0
    while index < len(operand):
        character = operand[index]
        if character == "'":
            index += 1
            while index < len(operand):
                if operand[index] == "'":
                    if operand[index + 1 : index + 2] == "'":
                        index += 2
                        continue
                    break
                index += 1
        elif character == ":" and after_sheet:
            # Inputs!A1:Inputs!B2: a second sheet prefix may follow.
            start, after_sheet = index + 1, False
        elif character == "!":
            prefix = operand[start:index]
            if len(prefix) >= 2 and prefix[0] == prefix[-1] == "'":
                parts = [prefix[1:-1].replace("''", "'")]
            else:
                parts = [part.replace("''", "'") for part in prefix.split(":")]
            # Sheet names can't contain ":", so a quoted 3D reference
            # ('Jan 1:Dec 1'!B4) splits the same way.
            sheets.extend(name for part in parts for name in part.split(":"))
            after_sheet = True
        index += 1
    return sheets


def sheet_references(formula: str | None) -> list[str]:
    """The worksheets of this workbook that a formula refers to, unquoted.

    Each name appears once, as first written. References to other workbooks
    (``[1]Inputs!B1``, ``'[Book.xlsx]Inputs'!B1``), text in string literals
    (``"Inputs!B1"``) and ``#REF!`` are not worksheet references.
    """
    if not formula or not formula.startswith("="):
        return []
    body = formula.removeprefix("=")
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    try:
        tokens = Tokenizer("=" + body).items
    except TokenizerError:
        return []
    found: dict[str, str] = {}
    for token in tokens:
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        if "[" in token.value and EXTERNAL_REFERENCE.search(token.value):
            continue
        for name in _operand_sheets(token.value):
            name = name.strip()
            if name and not name.startswith(("#", "[")):
                found.setdefault(name.lower(), name)
    return list(found.values())
