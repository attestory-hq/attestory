"""Plain-language wording for audit findings.

Findings are written for people who don't use a terminal: what happened, why
it matters, and what to do next.
"""

from __future__ import annotations

from attestory.core.locations import split_sheet


def _upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]


def place(location: str) -> str:
    """'Revenue!B4' -> 'cell B4 on the Revenue sheet'."""
    sheet, ref = split_sheet(location)
    if sheet is None:
        return location
    return f"cell {ref} on the {sheet} sheet"


def show(value: object, value_type: str | None = None) -> str:
    if value_type == "empty" or value is None:
        return "nothing"
    if value_type == "text":
        return f'the text "{value}"'
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    if isinstance(value, int | float) and not isinstance(value, bool):
        return f"{value:,}"
    return str(value)


def describe(kind: str, location: str, data: dict) -> tuple[str, str, str]:
    """Return (title, explanation, next step) for a finding."""
    where = place(location)
    before = data.get("before") or {}
    after = data.get("after") or {}
    if kind == "formula_replaced":
        return (
            "Formula replaced by a typed value",
            (
                f"{_upper_first(where)} used to calculate its value with "
                f"{before.get('formula')}. It now holds the fixed value "
                f"{show(after.get('value'), after.get('value_type'))}, so it won't "
                "update when its inputs change, even if the number looks right today."
            ),
            (
                "Put the formula back, or confirm with the workbook's owner that a fixed "
                "value is intended."
            ),
        )
    if kind == "formula_removed":
        return (
            "Formula deleted",
            (
                f"{_upper_first(where)} had the formula {before.get('formula')}. "
                "It is now empty."
            ),
            "Put the formula back, or confirm the deletion was intended.",
        )
    if kind == "new_error":
        return (
            f"New {after.get('value')} error",
            f"{_upper_first(where)} now shows {after.get('value')}"
            + (f" (formula {after.get('formula')})" if after.get("formula") else "")
            + ". It didn't before the edit.",
            "Fix the formula or the cells it refers to.",
        )
    if kind == "existing_error":
        return (
            f"Existing {after.get('value')} error",
            (
                f"{_upper_first(where)} shows {after.get('value')}. It already did "
                "before the edit, so the edit didn't cause it."
            ),
            "No action needed for this check; fix it if the error isn't intended.",
        )
    if kind == "formula_changed":
        return (
            "Formula changed",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}."
            ),
            "Check that the new formula covers the right cells and is intended.",
        )
    if kind == "formula_added":
        return (
            "Formula added",
            f"{_upper_first(where)} now has the formula {after.get('formula')}.",
            "Check the new formula is intended.",
        )
    if kind == "value_changed":
        what = "calculated value" if after.get("formula") else "value"
        type_note = ""
        if before.get("value_type") not in (None, "empty") and after.get(
            "value_type"
        ) not in (None, "empty", before.get("value_type")):
            type_note = (
                f" It also changed from a {before['value_type']} to a "
                f"{after['value_type']}, which formulas may treat differently."
            )
        return (
            "Value changed",
            (
                f"The {what} in {where} changed from "
                f"{show(before.get('value'), before.get('value_type'))} to "
                f"{show(after.get('value'), after.get('value_type'))}.{type_note}"
            ),
            "Check the change is intended.",
        )
    if kind == "not_calculated":
        count = data.get("count", 1)
        return (
            "Formulas without calculated results",
            (
                f"{count} formula{'s have' if count != 1 else ' has'} no saved result, "
                "which happens when a file is saved by a script instead of Excel. "
                "Without results, Attestory can't check them for errors or test rules "
                "on them."
            ),
            "Open the workbook in Excel or LibreOffice, save it, and check again.",
        )
    if kind == "rule_failed":
        return (
            "Rule not met",
            f"{data.get('rule_label')}: {data.get('reason')}",
            "Fix the workbook, or update the rule if the requirement has changed.",
        )
    if kind == "rule_not_checked":
        return (
            "Rule couldn't be checked",
            f"{data.get('rule_label')}: {data.get('reason')}",
            "Fix the rule or the workbook so the rule can run.",
        )
    if kind == "no_baseline":
        return (
            "No original to compare with",
            (
                "Attestory doesn't have the workbook as it was before the edit, so it "
                "can't tell what changed. It still checked the edited file for errors "
                "and rules."
            ),
            "Check the original and the edited workbook together.",
        )
    return (kind.replace("_", " ").capitalize(), str(data.get("reason", "")), "")
