"""Excel-style cell references and defined-name lookup."""

from __future__ import annotations

import re

_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)$")


def split_sheet(reference: str) -> tuple[str | None, str]:
    """Split "Sheet!Ref" or "'My Sheet'!Ref" into (sheet, ref)."""
    if "!" not in reference:
        return None, reference.strip()
    sheet, rest = reference.rsplit("!", 1)
    sheet = sheet.strip()
    if len(sheet) >= 2 and sheet[0] == sheet[-1] == "'":
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, rest.strip()


def normalize_cell(reference: str) -> str | None:
    """Return "Sheet!A1" for an Excel cell reference, or None if it isn't one.

    Accepts quoted sheet names, absolute references and lowercase columns:
    "'Q4 Plan'!$b$4" -> "Q4 Plan!B4".
    """
    sheet, ref = split_sheet(reference)
    match = _CELL.match(ref)
    if sheet is None or match is None:
        return None
    return f"{sheet}!{match.group(1).upper()}{match.group(2)}"


def canonical_sheet(sheet: str, sheets: list[str]) -> str:
    """Excel sheet names are case-insensitive; return the workbook's spelling."""
    for name in sheets:
        if name.casefold() == sheet.casefold():
            return name
    return sheet


def resolve(
    reference: str, sheets: list[str], defined_names: dict[str, dict]
) -> tuple[str | None, str | None]:
    """Resolve a cell reference or defined name to one "Sheet!A1" location.

    Returns (location, None) or (None, reason it can't be resolved).
    """
    cell = normalize_cell(reference)
    if cell is not None:
        sheet, ref = cell.rsplit("!", 1)
        return f"{canonical_sheet(sheet, sheets)}!{ref}", None

    sheet, name = split_sheet(reference)
    folded = {key.casefold(): key for key in defined_names}
    if sheet is not None:
        candidates = [f"{sheet}!{name}", name]
        keys = [folded[c.casefold()] for c in candidates if c.casefold() in folded][:1]
    else:
        key = folded.get(name.casefold())
        keys = (
            [key]
            if key is not None
            else [
                original
                for lowered, original in folded.items()
                if "!" in lowered and lowered.rsplit("!", 1)[1] == name.casefold()
            ]
        )
    if not keys:
        return None, f"There is no cell or name called {reference!r} in this workbook."
    if len(keys) > 1:
        return None, (
            f"The name {reference!r} is defined on several sheets; "
            "write it as 'Sheet name'!Name."
        )
    info = defined_names[keys[0]]
    status = info.get("status")
    if status == "single":
        return info["location"], None
    if status == "range":
        return None, (
            f"The name {reference!r} covers {len(info['locations'])} cells; "
            "rules need a name that refers to one cell."
        )
    if status == "external":
        return None, f"The name {reference!r} refers to another workbook."
    return None, f"The name {reference!r} isn't a simple cell reference."
