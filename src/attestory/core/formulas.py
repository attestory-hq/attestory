"""Formula text helpers shared by the workbook reader and the audit."""

from __future__ import annotations

import re

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

# An external reference names another workbook in brackets before a sheet or
# defined name and a "!": [1]Sheet1!A1, '[Book.xlsx]Q4 Plan'!B4, [1]!Rate.
# Sheet names cannot contain brackets, so structured references such as
# Table1[Amount] or Table1[[#This Row],[Amount]] never match.
EXTERNAL_REFERENCE = re.compile(r"\[[^\[\]]+\][^!\[\]]*!")


def formula_text(raw: object) -> str | None:
    """Return the formula text of an openpyxl cell value, or None.

    openpyxl returns ordinary formulas as strings, array (CSE) formulas as
    ArrayFormula objects and what-if data tables as DataTableFormula objects.
    """
    if isinstance(raw, str):
        return raw if raw.startswith("=") else None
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


def normalize_formula(formula: str | None) -> str | None:
    """Normalize formula tokens without changing quoted text or intersections."""
    if not formula or not formula.startswith("="):
        return None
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
    try:
        operands = [
            token.value
            for token in Tokenizer(formula).items
            if token.type == "OPERAND" and token.subtype == "RANGE"
        ]
    except TokenizerError:
        operands = [formula]
    return any(EXTERNAL_REFERENCE.search(operand) for operand in operands)
