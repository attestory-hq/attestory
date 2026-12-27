"""Formula text helpers shared by the workbook reader and the audit."""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import unquote

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.formula.translate import Translator, TranslatorError
from openpyxl.utils import column_index_from_string
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from attestory.core.memo import text_cache


@text_cache
def tokenize(formula: str) -> tuple | None:
    """The formula's tokens, or None if it can't be tokenized; worked out once
    per formula text. The tokens are shared: don't change them."""
    try:
        return tuple(Tokenizer(formula).items)
    except (TokenizerError, IndexError):
        # openpyxl raises IndexError, not TokenizerError, for a ")" or "]"
        # with nothing open: =[Person_2],0) in a damaged file.
        return None


def translate(formula: str, origin: str, dest: str) -> str | None:
    """``formula`` written at ``origin`` as Excel fills it into ``dest``
    (relative references move, ``$`` ones stay), or None if it can't be read."""
    if tokenize(formula) is None:
        return None
    try:
        return Translator(formula, origin=origin).translate_formula(dest)
    except (TranslatorError, TokenizerError, ValueError, IndexError):
        return None


def tokens_of(formula: str) -> tuple:
    """``Tokenizer(formula).items``, worked out once per formula text: raises
    TokenizerError as the tokenizer does. The tokens are shared: don't change them."""
    tokens = tokenize(formula)
    if tokens is None:
        raise TokenizerError(formula)
    return tokens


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


# Every byte but "(" and ")", for bytes.translate to delete.
_NOT_PARENS = bytes(byte for byte in range(256) if byte not in b"()")


def _parens_close_in_order(formula: str) -> bool:
    """Whether no ")" closes more than was opened before it."""
    if len(formula) < 200:
        depth = 0
        for char in formula:
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth < 0:
                    return False
        return True
    # A long formula: a Python loop over each character is slow (seconds for
    # a sheet of 5,000-character formulas). Keep only the brackets, in C, and
    # take out matched "()" pairs until none is left: what remains is ")))((("
    # and starts with ")" exactly when one closes too soon.
    parens = formula.encode("utf-8", "surrogatepass").translate(None, _NOT_PARENS)
    while b"()" in parens:
        parens = parens.replace(b"()", b"")
    return not parens.startswith(b")")


# A range written with its sheet on both ends, as Deals!F6:Deals!F8: the same
# cells as Deals!F6:F8, which is how Excel writes it.
_SHEET_ON_BOTH_ENDS = re.compile(r":(?:'[^']*'|[^,():'!]*)!")


_CELL_PART = re.compile(r"(\$?)([A-Z]{1,3})(\$?)(\d+)")
# A range of three or more cells, such as I8:K8:M8: a ":" after a letter,
# digit or "$", a cell, another ":". The search starts at the ":", which it can
# skip to, rather than trying a match at every character of a long formula.
_RANGE_CHAIN_TAIL = re.compile(r":\$?[A-Za-z]{1,3}\$?\d+:")
_BEFORE_RANGE_CHAIN = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789$")


def _has_range_chain(formula: str) -> bool:
    match = _RANGE_CHAIN_TAIL.search(formula)
    while match:
        if match.start() and formula[match.start() - 1] in _BEFORE_RANGE_CHAIN:
            return True
        match = _RANGE_CHAIN_TAIL.search(formula, match.start() + 1)
    return False


def _chain_bounds(value: str) -> str:
    """``I8:K8:M8`` -> ``I8:M8``: Excel reads a chain of ranges as the smallest
    range holding them all, and some programs save it that way. Anything that
    isn't a chain of cells on one sheet is unchanged."""
    sheet, bang, cells = value.rpartition("!")
    parts = [_CELL_PART.fullmatch(part) for part in cells.split(":")]
    if len(parts) < 3 or not all(parts) or "!" in sheet:
        return value
    left = min(parts, key=lambda m: column_index_from_string(m[2]))
    right = max(parts, key=lambda m: column_index_from_string(m[2]))
    top = min(parts, key=lambda m: int(m[4]))
    bottom = max(parts, key=lambda m: int(m[4]))
    return (
        f"{sheet}{bang}{left[1]}{left[2]}{top[3]}{top[4]}:"
        f"{right[1]}{right[2]}{bottom[3]}{bottom[4]}"
    )


def _range_once(value: str) -> str:
    """``DEALS!F6:DEALS!F8`` -> ``DEALS!F6:F8`` and ``I8:K8:M8`` -> ``I8:M8``;
    other ranges unchanged.

    Sheet names can't contain ":", so a range splits into its two ends there.
    """
    parts = value.split(":")
    if len(parts) > 2:
        return _chain_bounds(value)
    if len(parts) != 2 or "!" not in parts[0] or "!" not in parts[1]:
        return value
    first_sheet, first = parts[0].rsplit("!", 1)
    second_sheet, second = parts[1].rsplit("!", 1)
    if first_sheet.upper() != second_sheet.upper():
        return value
    return f"{first_sheet}!{first}:{second}"


def link_name(target: str) -> str:
    """A token-safe name for the workbook an external link points to: its file
    name, upper case, with anything but letters and digits as "_".

    ``../../C:/TEMP/LG&E%20061200v2.xls`` -> ``LG_E_061200V2_XLS``.
    """
    name = unquote(target.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1])
    return re.sub(r"[^A-Z0-9]", "_", name.upper()) or "LINK"


_LINK_INDEX = re.compile(r"\[(\d+)\]")


def name_links(text: str | None, links: dict[str, str]) -> str | None:
    """Replace external link numbers ([1], [2]...) with the workbook each one
    points to, so a workbook that renumbers its links (as other spreadsheet
    apps do on saving) doesn't read as changed formulas."""
    if not text or not links or "[" not in text:
        return text
    try:
        tokens = tokens_of("=" + text)
    except TokenizerError:
        return text
    named = []
    for token in tokens:
        value = token.value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            value = _LINK_INDEX.sub(lambda m: f"[{links.get(m.group(1), m.group(1))}]", value)
        named.append(value)
    return "".join(named)


def normalize_formula(formula: str | None) -> str | None:
    """Normalize formula tokens without changing quoted text or intersections."""
    if not formula or not formula.startswith("="):
        return None
    if (
        _PLAIN_FORMULA.fullmatch(formula)
        and _parens_close_in_order(formula)
        and not _SHEET_ON_BOTH_ENDS.search(formula)
        and not _has_range_chain(formula)
    ):
        return formula[1:].upper()
    return _normalize_tokens(formula)


def _normalize_tokens(formula: str) -> str:
    try:
        tokens = tokens_of(formula)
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
        elif token.type == "OPERAND" and token.subtype == "RANGE":
            normalized.append(_range_once(token.value.upper()))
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
            for token in tokens_of(formula)
            if token.type == "OPERAND" and token.subtype == "RANGE"
        ]
    except TokenizerError:
        operands = [formula]
    return any(EXTERNAL_REFERENCE.search(operand) for operand in operands)


_ARITHMETIC_OPERATORS = {"+", "-", "*", "/"}


def formula_terms(formula: str | None) -> tuple[Counter, Counter, Counter] | None:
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
        tokens = [t for t in tokens_of("=" + body) if t.type != "WHITE-SPACE"]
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


# Formulas longer than this (in tokens, old times new) aren't aligned: an edit
# between them counts as a rewrite.
_MAX_ALIGNMENT = 200_000
# A small edit adds at most this many tokens (or half the original's, if more):
# IFERROR(..., 0) adds four, +5000 two.
_SMALL_EDIT_TOKENS = 8


def _edit_tokens(formula: str | None) -> list[tuple[str, str, str]] | None:
    """A formula's tokens as (type, subtype, upper-case value), for aligning edits."""
    if not formula:
        return None
    body = formula.removeprefix("=")
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    try:
        tokens = tokens_of("=" + body)
    except TokenizerError:
        return None
    return [(t.type, t.subtype, t.value.upper()) for t in tokens if t.type != "WHITE-SPACE"]


def _gaps(old: list, new: list) -> list[tuple[list, list]] | None:
    """The parts of two token lists that a longest common subsequence leaves
    unmatched, in order: (old tokens, new tokens) for each gap between matches.

    None when the formulas are too long to align.
    """
    gaps = _gaps_at(old, new)
    return None if gaps is None else [(gap_old, gap_new) for gap_old, gap_new, _ in gaps]


def _gaps_at(old: list, new: list) -> list[tuple[list, list, int]] | None:
    """As _gaps, with the index in ``new`` of the token after each gap."""
    if len(old) * len(new) > _MAX_ALIGNMENT:
        return None
    # lengths[i][j]: length of the longest common subsequence of old[i:] and new[j:].
    lengths = [[0] * (len(new) + 1) for _ in range(len(old) + 1)]
    for i in range(len(old) - 1, -1, -1):
        for j in range(len(new) - 1, -1, -1):
            lengths[i][j] = (
                lengths[i + 1][j + 1] + 1
                if old[i] == new[j]
                else max(lengths[i + 1][j], lengths[i][j + 1])
            )
    gaps = []
    i = j = 0
    gap_old: list = []
    gap_new: list = []
    while i < len(old) and j < len(new):
        if old[i] == new[j]:
            if gap_old or gap_new:
                gaps.append((gap_old, gap_new, j))
                gap_old, gap_new = [], []
            i += 1
            j += 1
        elif lengths[i + 1][j] >= lengths[i][j + 1]:
            gap_old.append(old[i])
            i += 1
        else:
            gap_new.append(new[j])
            j += 1
    gap_old.extend(old[i:])
    gap_new.extend(new[j:])
    if gap_old or gap_new:
        gaps.append((gap_old, gap_new, len(new)))
    return gaps


def _shape(tokens: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Tokens with every reference made alike, so a moved or extended range
    doesn't count as a change of shape."""
    return [
        (kind, sub, "REF") if kind == "OPERAND" and sub == "RANGE" else (kind, sub, value)
        for kind, sub, value in tokens
    ]


def _small_edit(
    old_formula: str | None, new_formula: str | None, *, new_references: bool = True
) -> bool:
    """Whether a changed formula kept its shape: references may differ, and
    the edit only added tokens or replaced numbers with others.

    ``=SUM(B2:B10)`` -> ``=SUM(B2:B11)+5000``, ``=A1/B1`` ->
    ``=IFERROR(A1/B1,0)`` and ``=B4+1`` -> ``=B4+2`` are small edits; a
    rewrite such as ``=VLOOKUP(A7,A1:A5,6,FALSE)`` -> ``=INDEX(B:B,MATCH(A7,
    A:A,0))`` is not. Checks that read typed numbers or error handlers into
    an edit only apply to small edits: in a rewrite, they can't tell what
    replaced what.
    """
    old, new = _edit_tokens(old_formula), _edit_tokens(new_formula)
    if old is None or new is None:
        return False
    gaps = _gaps(_shape(old), _shape(new))
    if gaps is None:
        return False
    # A wrap, a typed adjustment or an added argument adds a few tokens; a
    # rewrite adds many.
    added = sum(len(gap_new) for _, gap_new in gaps)
    if not new_references and any(
        kind == "OPERAND" and sub == "RANGE" for gap_old, gap_new in gaps if not gap_old
        for kind, sub, _ in gap_new
    ):
        # Added cells make it new logic, not a typed adjustment.
        return False
    return added <= max(_SMALL_EDIT_TOKENS, len(old) // 2) and all(
        all(sub == "NUMBER" or kind == "OPERATOR-PREFIX" for kind, sub, _ in gap_old)
        for gap_old, _ in gaps
    )


def _wraps(old_formula: str | None, new_formula: str | None) -> bool:
    """Whether the edit only added around and inside the original formula,
    which is still there intact (references aside), as in ``=A1/B1`` ->
    ``=IFERROR(A1/B1,VLOOKUP(A1,T,2,FALSE))``."""
    old, new = _edit_tokens(old_formula), _edit_tokens(new_formula)
    if old is None or new is None:
        return False
    gaps = _gaps(_shape(old), _shape(new))
    return gaps is not None and all(not gap_old for gap_old, _ in gaps)


# x+0, x-0, x*1 and x/1 turn text that looks like a number into a number,
# without changing the value: they aren't typed adjustments.
_COERCIONS = {
    (("OPERATOR-INFIX", "", "+"), ("OPERAND", "NUMBER", "0")),
    (("OPERATOR-INFIX", "", "-"), ("OPERAND", "NUMBER", "0")),
    (("OPERATOR-INFIX", "", "*"), ("OPERAND", "NUMBER", "1")),
    (("OPERATOR-INFIX", "", "/"), ("OPERAND", "NUMBER", "1")),
}


def _inserted_numbers(old_formula: str | None, new_formula: str | None) -> bool | None:
    """Whether the edit added numbers where there were none, other than to
    turn text into numbers (x+0, x*1). None when the formulas can't be aligned."""
    old, new = _edit_tokens(old_formula), _edit_tokens(new_formula)
    if old is None or new is None:
        return None
    gaps = _gaps(_shape(old), _shape(new))
    if gaps is None:
        return None
    return any(
        not gap_old
        and tuple(gap_new) not in _COERCIONS
        and any(sub == "NUMBER" for _, sub, _ in gap_new)
        for gap_old, gap_new in gaps
    )


def _number_inserted(old_formula: str | None, new_formula: str | None) -> bool:
    """Whether the edit added a number where there was nothing, as the 100 in
    ``=SUM(B2:B3)`` -> ``=SUM(B2:B4)+100`` (not a number changed into another)."""
    return bool(_inserted_numbers(old_formula, new_formula))


def _swaps_reference_for_number(old_formula, new_formula, dropped: list[str]) -> bool:
    """Whether a dropped reference's place in the formula now holds a number,
    as in ``=D3*(1+Inputs!$B$3)`` -> ``=D3*(1+0.15)``."""
    old, new = _edit_tokens(old_formula), _edit_tokens(new_formula)
    if old is None or new is None:
        return False
    gaps = _gaps(old, new)
    if gaps is None:
        return False
    references = set(dropped)

    def swapped_out(token) -> bool:  # references and the operators between them
        kind, sub, _ = token
        return (kind == "OPERAND" and sub == "RANGE") or kind == "OPERATOR-INFIX" or (
            kind == "PAREN"
        )

    def swapped_in(token) -> bool:  # numbers, with their sign or percent
        kind, sub, _ = token
        return (kind == "OPERAND" and sub == "NUMBER") or kind in {
            "OPERATOR-PREFIX",
            "OPERATOR-POSTFIX",
        }

    def is_swap(gap_old, gap_new) -> bool:
        return bool(
            gap_old
            and gap_new
            and all(swapped_out(token) for token in gap_old)
            and all(swapped_in(token) for token in gap_new)
            and any(kind == "OPERAND" and value in references for kind, _, value in gap_old)
            and any(sub == "NUMBER" for _, sub, _ in gap_new)
        )

    def is_minor(gap_old, gap_new) -> bool:  # a number changed, or tokens added
        return all(sub == "NUMBER" or kind == "OPERATOR-PREFIX" for kind, sub, _ in gap_old)

    # The swap must be the edit, not one piece of a rewrite that happens to
    # line up with it.
    return any(is_swap(*gap) for gap in gaps) and all(
        is_swap(*gap) or is_minor(*gap) for gap in gaps
    )


def added_constants(old_formula: str | None, new_formula: str | None) -> list[str]:
    """Constants added to a formula that still uses all of its references.

    ``=SUM(B2:B10)`` -> ``=SUM(B2:B10)+5000`` returns ``["5000"]``: the
    calculation is unchanged except for a typed number, a common way to force
    a total. A rewrite that drops a reference returns nothing.
    """
    old_terms = formula_terms(old_formula)
    new_terms = formula_terms(new_formula)
    if old_terms is None or new_terms is None:
        return []
    old_references, old_constants, _ = old_terms
    new_references, new_constants, _ = new_terms
    if not old_references or old_references - new_references:
        return []
    added = list((new_constants - old_constants).elements())
    # Only a small edit that adds no cells: a rewrite, or new logic, isn't a
    # typed adjustment; nor is x+0 or x*1, which turns text into a number.
    if not added or not _small_edit(old_formula, new_formula, new_references=False):
        return []
    if _inserted_numbers(old_formula, new_formula) is False:
        return []
    return added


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
        tokens = [t for t in tokens_of("=" + body) if t.type != "WHITE-SPACE"]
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
    old_terms = formula_terms(old_formula)
    new_terms = formula_terms(new_formula)
    if old_terms is None or new_terms is None:
        return []
    old_references, new_references = old_terms[0], new_terms[0]
    if not old_references or old_references - new_references:
        return []
    old_limits, new_limits = _limits(old_formula), _limits(new_formula)
    if old_limits is None or new_limits is None:
        return []
    added = list((new_limits - old_limits).elements())
    return added if added and _small_edit(old_formula, new_formula, new_references=False) else []


# How Excel saves the variables LET and LAMBDA define: =LET(_xlpm.rate,0.2,...).
LOCAL_NAME = "_XLPM."


@text_cache
def inline_let(formula: str) -> str:
    """The formula with each LET call replaced by its last argument, its
    variables written out as what they hold: ``=LET(r,B2:B9,SUM(r))`` reads
    as ``=SUM(B2:B9)``, so rules that look at a function's arguments see the
    ranges. A value or result of more than one term is put in parentheses.
    LAMBDA's own parameters stay names. Unchanged when it holds no variable,
    can't be read, or would grow past a few times its length: variables built
    from variables used several times each can write out to millions of
    characters, which would take the rules longer to read than the rest of
    the workbook."""
    if LOCAL_NAME not in formula.upper() or not formula.startswith("="):
        return formula
    try:
        tokens = tokens_of(formula)
    except TokenizerError:
        return formula
    # A tree: a token's text, or [opener, [argument nodes...], separators, closer].
    root: list = [None, [[]], [], None]
    stack = [root]
    for token in tokens:
        if token.subtype == "OPEN":
            node = [token, [[]], [], None]
            stack[-1][1][-1].append(node)
            stack.append(node)
        elif token.subtype == "CLOSE":
            if len(stack) == 1:
                return formula
            stack.pop()[3] = token.value
        elif token.type == "SEP" and stack[-1][0] is not None:
            stack[-1][1].append([])
            stack[-1][2].append(token.value)
        else:
            stack[-1][1][-1].append(token)
    if len(stack) != 1:
        return formula
    try:
        return "=" + _rendered(root[1][0], {}, _let_budget(formula))
    except _TooLong:
        return formula


def _let_budget(formula: str) -> int:
    return 4 * len(formula) + 256


class _TooLong(Exception):
    pass


def _terms(nodes: list) -> list:
    return [n for n in nodes if isinstance(n, list) or n.type != "WHITE-SPACE"]


def _local(nodes: list) -> str | None:
    terms = _terms(nodes)
    if len(terms) == 1 and not isinstance(terms[0], list) and terms[0].type == "OPERAND" \
            and terms[0].value[:6].upper() == LOCAL_NAME:
        return terms[0].value.upper()
    return None


def _wrapped(nodes: list, text: str) -> str:
    return text if len(_terms(nodes)) == 1 else f"({text})"


def _rendered(nodes: list, held: dict[str, str], budget: int) -> str:
    out: list[str] = []
    size = 0

    def add(text: str) -> None:
        nonlocal size
        size += len(text)
        if size > budget:
            raise _TooLong
        out.append(text)

    alone = len(_terms(nodes)) == 1  # a LET that is all of it needs no parentheses
    for node in nodes:
        if not isinstance(node, list):
            local = node.value.upper() if node.type == "OPERAND" else None
            add(held.get(local, node.value) if local else node.value)
            continue
        opener, arguments, separators, closer = node
        name = opener.value.upper().removeprefix("_XLFN.") if opener.type == "FUNC" else None
        names = [_local(a) for a in arguments[:-1:2]]
        if name == "LET(" and len(arguments) >= 3 and len(arguments) % 2 and all(names):
            inner = dict(held)
            for key, value in zip(names, arguments[1::2], strict=False):
                inner[key] = _wrapped(value, _rendered(value, inner, budget))
            result = _rendered(arguments[-1], inner, budget)
            add(result if alone else _wrapped(arguments[-1], result))
            continue
        inside = held
        if name == "LAMBDA(":
            # Its parameters are new names inside it, whatever outer LETs hold.
            own = {_local(a) for a in arguments[:-1]}
            inside = {k: v for k, v in held.items() if k not in own}
        parts = [_rendered(a, inside, budget) for a in arguments]
        text = parts[0] + "".join(sep + part for sep, part in zip(separators, parts[1:], strict=True))
        add(opener.value + text + closer)
    return "".join(out)


def function_calls(formula: str | None) -> list[tuple[str, list[str]]] | None:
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
        tokens = [t for t in tokens_of("=" + body) if t.type != "WHITE-SPACE"]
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


_LOGICAL_CALL = re.compile(r"(TRUE|FALSE)\s*\(\s*\)")


def logical_literal(argument: str) -> str:
    """An argument upper-cased, with the functions TRUE() and FALSE() read as
    the values TRUE and FALSE. LibreOffice Calc saves a typed TRUE as TRUE(),
    and Excel accepts both, so a lookup's match type reads the same either way."""
    text = argument.strip().upper()
    match = _LOGICAL_CALL.fullmatch(text)
    return match.group(1) if match else argument.upper()


def argument_at(arguments: list[str], index: int) -> str:
    return logical_literal(arguments[index]) if index < len(arguments) else ""


_ERROR_CATCHERS = {"IFERROR", "IFNA"}


def hidden_errors(old_formula: str | None, new_formula: str | None) -> list[tuple[str, str]]:
    """Ways a changed formula newly turns errors into a value.

    ``=C2/B2-1`` -> ``=IFERROR(C2/B2-1,0)`` returns ``[("IFERROR", "0")]``:
    a division by zero or a broken input now shows 0 instead of an error.
    IFERROR and IFNA calls the formula gained count, and so does a not-found
    value given to an XLOOKUP that had none (``("XLOOKUP", "0")``).
    """
    old_calls, new_calls = function_calls(old_formula), function_calls(new_formula)
    if old_calls is None or new_calls is None:
        return []
    # Only a wrap, or an added argument: an IFERROR that comes with a rewrite
    # is part of a new formula, shown for review.
    if not _wraps(old_formula, new_formula):
        return []
    old = _by_name(old_calls, _ERROR_CATCHERS | {"XLOOKUP"})
    new = _by_name(new_calls, _ERROR_CATCHERS | {"XLOOKUP"})
    hidden = []
    for name in sorted(_ERROR_CATCHERS):
        before = Counter(argument_at(arguments, 1) for arguments in old.get(name, []))
        after = Counter(argument_at(arguments, 1) for arguments in new.get(name, []))
        extra = sum(after.values()) - sum(before.values())
        if extra > 0:
            gained = list((after - before).elements()) or list(after.elements())
            hidden.extend((name, fallback) for fallback in gained[:extra])
    old_lookups, new_lookups = old.get("XLOOKUP", []), new.get("XLOOKUP", [])
    if len(old_lookups) == len(new_lookups):
        for before, after in zip(old_lookups, new_lookups, strict=True):
            if not argument_at(before, 3) and argument_at(after, 3):
                hidden.append(("XLOOKUP", after[3]))
    return hidden


# For each lookup function: the argument that says how to match, the values
# meaning an exact match (including "" for omitted), and those meaning an
# approximate one.
_MATCH_MODES = {
    "MATCH": (2, {"0", "FALSE"}, {"", "1", "-1", "TRUE"}),  # Excel reads TRUE as 1, FALSE as 0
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
    old_calls, new_calls = function_calls(old_formula), function_calls(new_formula)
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
            was, now = argument_at(before, index), argument_at(after, index)
            # Only when the match type is all that changed: a lookup rewritten
            # another way is shown for review.
            others = [
                [argument_at(arguments, i).replace("$", "") for i in range(index)]
                for arguments in (before, after)
            ]
            if was in exact and now in approximate and others[0] == others[1]:
                changed.append((name, was, now))
    return changed


_LOOKUPS = {"MATCH", "XMATCH", "VLOOKUP", "HLOOKUP", "XLOOKUP"}


def retyped_lookup_keys(
    old_formula: str | None, new_formula: str | None
) -> list[tuple[str, str, str]]:
    """Lookups whose typed text key changed, when that is the whole edit.

    ``=XLOOKUP("Peer C",A2:A6,B2:B6)`` -> ``=XLOOKUP("Peer B",A2:A6,B2:B6)``
    returns ``[("XLOOKUP", "Peer C", "Peer B")]``, the keys without quotes.
    Calls are compared in order, when the formula has as many as before.
    """
    old, new = _edit_tokens(old_formula), _edit_tokens(new_formula)
    gaps = _gaps(old, new) if old is not None and new is not None else None
    if not gaps or not all(
        len(gap_old) == len(gap_new) == 1
        and gap_old[0][:2] == gap_new[0][:2] == ("OPERAND", "TEXT")
        for gap_old, gap_new in gaps
    ):
        return []
    old_calls, new_calls = function_calls(old_formula), function_calls(new_formula)
    if old_calls is None or new_calls is None:
        return []
    before, after = _by_name(old_calls, _LOOKUPS), _by_name(new_calls, _LOOKUPS)
    changed = []
    for name in sorted(_LOOKUPS):
        if len(before.get(name, [])) != len(after.get(name, [])):
            continue
        for was, now in zip(before.get(name, []), after.get(name, []), strict=True):
            old_key, new_key = (args[0].strip() if args else "" for args in (was, now))
            if (
                old_key != new_key
                and len(old_key) >= 2 and old_key[0] == old_key[-1] == '"'
                and len(new_key) >= 2 and new_key[0] == new_key[-1] == '"'
                and was[1:] == now[1:]
            ):
                changed.append((name, old_key[1:-1].replace('""', '"'), new_key[1:-1].replace('""', '"')))
    return changed


_PLUS = ("OPERATOR-INFIX", "", "+")
_MINUS = ("OPERATOR-INFIX", "", "-")
_NEGATE = ("OPERATOR-PREFIX", "", "-")


def swapped_terms(
    old_formula: str | None, new_formula: str | None
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]] | None:
    """References swapped one for one, and terms whose sign flipped, when
    that is the whole edit; None when the edit is anything else.

    ``=F4*(1+Inputs!$B$2)`` -> ``=F4*(1+Inputs!$B$3)`` returns
    ``([("INPUTS!$B$2", "INPUTS!$B$3")], [])``; ``=B2+B6`` -> ``=B2-B6``
    returns ``([], [("B6", "subtracted")])``: the term after the operator and
    what is done with it now. Values are upper case, as the tokens are.
    """
    old, new = _edit_tokens(old_formula), _edit_tokens(new_formula)
    if old is None or new is None:
        return None
    gaps = _gaps_at(old, new)
    if not gaps:
        return None
    swaps: list[tuple[str, str]] = []
    flips: list[tuple[str, str]] = []
    for gap_old, gap_new, after in gaps:
        if (
            len(gap_old) == len(gap_new) == 1
            and gap_old[0][:2] == gap_new[0][:2] == ("OPERAND", "RANGE")
        ):
            swaps.append((gap_old[0][2], gap_new[0][2]))
            continue
        pair = (gap_old, gap_new)
        if pair in (([_PLUS], [_MINUS]), ([], [_NEGATE])):
            now = "subtracted"
        elif pair in (([_MINUS], [_PLUS]), ([_NEGATE], [])):
            now = "added"
        else:
            return None
        term = new[after] if after < len(new) else None
        if term is None or term[0] not in {"OPERAND", "FUNC"}:
            return None  # a sign before brackets: no one term to name
        flips.append((term[2] if term[0] == "OPERAND" else f"{term[2]}...)", now))
    return swaps, flips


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
    old_terms = formula_terms(old_formula)
    new_terms = formula_terms(new_formula)
    if old_terms is None or new_terms is None:
        return [], []
    old_references, _, old_numbers = old_terms
    new_references, _, new_numbers = new_terms
    dropped = list((old_references - new_references).elements())
    added = list((new_numbers - old_numbers).elements())
    # A numeric formula freezes every reference, even when the old formula
    # wrapped them in a function or already contained the same number.
    if dropped and not new_references and new_numbers:
        tokens = tokenize("=" + new_formula.removeprefix("="))
        literal = _lone_number([t for t in tokens or () if t.type != "WHITE-SPACE"])
        if literal is not None:
            return dropped, [literal]
    if not dropped or not added:
        return [], []
    # The number must stand where a dropped reference was, or the formula must
    # otherwise keep its shape: a rewrite that drops one reference and gains
    # an unrelated number isn't this.
    if not (
        _swaps_reference_for_number(old_formula, new_formula, dropped)
        or (
            _small_edit(old_formula, new_formula, new_references=False)
            and _number_inserted(old_formula, new_formula)
        )
    ):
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
        tokens = tokens_of("=" + body)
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
