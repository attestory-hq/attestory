"""Excel-style cell references and defined-name lookup."""

from __future__ import annotations

import re
from collections import defaultdict
from itertools import pairwise

from openpyxl.utils import column_index_from_string, get_column_letter

_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)$")
_AREA = re.compile(r"^([A-Z]{1,3})([1-9][0-9]*)(?::([A-Z]{1,3})([1-9][0-9]*))?$")

# (sheet, first column, first row, last column, last row), 1-based.
Box = tuple[str, int, int, int, int]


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
            f"The name {reference!r} covers {name_cell_count(info)} cells; "
            "rules need a name that refers to one cell."
        )
    if status == "external":
        return None, f"The name {reference!r} refers to another workbook."
    return None, f"The name {reference!r} isn't a simple cell reference."


# ------------------------------------------------------------------ names over areas
#
# A defined name over cells is kept as areas, never as a list of its cells: a
# filter or print-area name can cover hundreds of thousands of cells. The areas
# are canonical (see canonical_boxes), so two names cover the same cells
# exactly when their areas are equal.


def canonical_boxes(boxes: list[Box]) -> list[Box]:
    """The cells these boxes cover, as runs of rows in each column joined with
    side-by-side columns that have the same run; sorted by sheet, first row,
    last row and first column. The same cells always give the same boxes,
    however the name wrote them (overlapping, split, repeated)."""
    by_sheet: dict[str, list[Box]] = defaultdict(list)
    for box in boxes:
        by_sheet[box[0]].append(box)
    runs: dict[tuple[str, int, int], list[tuple[int, int]]] = defaultdict(list)
    for sheet, items in by_sheet.items():
        # Columns between two consecutive edges are covered by the same boxes,
        # so each such strip has the same runs of rows in all its columns.
        edges = sorted({b[1] for b in items} | {b[3] + 1 for b in items})
        for first, after in pairwise(edges):
            spans = sorted((b[2], b[4]) for b in items if b[1] <= first and b[3] >= after - 1)
            merged: list[list[int]] = []
            for r1, r2 in spans:
                if merged and r1 <= merged[-1][1] + 1:
                    merged[-1][1] = max(merged[-1][1], r2)
                else:
                    merged.append([r1, r2])
            for r1, r2 in merged:
                runs[(sheet, r1, r2)].append((first, after - 1))
    out: list[Box] = []
    for (sheet, r1, r2), strips in sorted(runs.items()):
        strips.sort()
        start, end = strips[0]
        for c1, c2 in strips[1:]:
            if c1 == end + 1:
                end = c2
            else:
                out.append((sheet, start, r1, end, r2))
                start, end = c1, c2
        out.append((sheet, start, r1, end, r2))
    return out


def area_text(box: Box) -> str:
    """"Sheet!A1:B2", or "Sheet!A1" for one cell."""
    sheet, c1, r1, c2, r2 = box
    first = f"{get_column_letter(c1)}{r1}"
    if (c1, r1) == (c2, r2):
        return f"{sheet}!{first}"
    return f"{sheet}!{first}:{get_column_letter(c2)}{r2}"


def parse_area(area: str) -> Box | None:
    sheet, _, ref = area.rpartition("!")
    match = _AREA.match(ref)
    if match is None:
        return None
    c1, r1 = column_index_from_string(match.group(1)), int(match.group(2))
    if match.group(3) is None:
        return sheet, c1, r1, c1, r1
    return sheet, c1, r1, column_index_from_string(match.group(3)), int(match.group(4))


def describe_boxes(boxes: list[Box]) -> dict:
    """A name's entry for these boxes: one cell, or canonical areas."""
    boxes = canonical_boxes(boxes)
    if sum(_size(box) for box in boxes) == 1:
        return {"status": "single", "location": area_text(boxes[0])}
    return {"status": "range", "areas": [area_text(box) for box in boxes]}


def name_boxes(info: dict) -> list[Box] | None:
    """The canonical boxes of a name over cells; None for any other name."""
    if info.get("status") == "single":
        texts = [info["location"]]
    elif info.get("status") == "range":
        texts = info["areas"]
    else:
        return None
    boxes = [parse_area(text) for text in texts]
    return None if None in boxes else boxes  # type: ignore[return-value]


def name_cell_count(info: dict) -> int:
    return sum(_size(box) for box in name_boxes(info) or [])


def _size(box: Box) -> int:
    return (box[3] - box[1] + 1) * (box[4] - box[2] + 1)
