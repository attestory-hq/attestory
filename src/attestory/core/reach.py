"""Which formulas an edit can reach.

A formula saved without a result (files written by scripts) can't be checked
for errors. That only matters when the edit could have changed its result: a
formula whose text is unchanged and whose inputs, followed back through other
formulas, are unchanged gives the result it gave before the edit, so it can't
hold a new error.

:func:`reached` follows the edited cells forward through the formulas that use
them. It errs towards "reached": a formula whose inputs can't be worked out
from its text (INDIRECT, OFFSET, references to other workbooks or across
several sheets, table references, names that don't point at cells) counts as
reached whenever anything was edited, and so does one that uses a defined name
that changed.
"""

from __future__ import annotations

from collections import defaultdict

from openpyxl.formula.tokenizer import TokenizerError

from attestory.core.align import (
    parse_reference,
    range_box,
    split_cell_id,
    split_operand,
)
from attestory.core.formulas import tokens_of
from attestory.core.workbook import WorkbookSnapshot

# Functions whose result reads cells their arguments don't name.
_INDIRECT_FUNCTIONS = {"INDIRECT(", "OFFSET("}
# Ranges with at most this many cells are indexed cell by cell. Larger ones
# are indexed by column and by blocks of _BLOCK_ROWS rows, or by blocks of
# rows alone when they span more than _NARROW_COLUMNS columns; ranges that
# would need more than _MAX_BUCKETS entries are checked for every cell
# reached on their sheet.
_INDEXED_CELLS = 64
_BLOCK_ROWS = 256
_NARROW_COLUMNS = 16
_MAX_BUCKETS = 4096

_Box = tuple[int, int, int, int]


def split_location(location: str) -> tuple[str, int, int] | None:
    sheet, _, ref = location.rpartition("!")
    parsed = split_cell_id(ref)
    if parsed is None:
        return None
    return sheet.upper(), parsed[0], parsed[1]


def formula_inputs(
    sheet: str,
    formula: str,
    sheets: set[str],
    names: dict[str, dict],
    changed: set[str],
    boxes: dict[str, list[tuple[str, _Box]] | None],
    ignore_inside: frozenset[str] = frozenset(),
) -> list[tuple[str, _Box]] | None:
    """The ranges a formula reads, as (upper-case sheet, box), or None when
    they can't all be worked out from its text. ``boxes`` keeps each name's
    boxes once worked out. Ranges given straight to a function named in
    ``ignore_inside`` ("ROWS(") are left out."""
    try:
        tokens = tokens_of(formula)
    except TokenizerError:
        return None
    inputs = []
    calls: list[str | None] = []  # the enclosing functions, innermost last
    for token in tokens:
        if token.subtype == "OPEN" and token.type in {"FUNC", "PAREN"}:
            name = token.value.upper().removeprefix("_XLFN.") if token.type == "FUNC" else None
            if name in _INDIRECT_FUNCTIONS:
                return None
            calls.append(name)
            continue
        if token.subtype == "CLOSE" and token.type in {"FUNC", "PAREN"}:
            if calls:
                calls.pop()
            continue
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        if calls and calls[-1] in ignore_inside:
            continue
        split = split_operand(token.value)
        if split is None:
            return None
        named_sheet, reference = split
        target = named_sheet or sheet
        parsed = parse_reference(reference)
        if parsed is not None:
            if target not in sheets:
                return None
            box = range_box(parsed if len(parsed) == 2 else parsed * 2)
            if box is None:
                return None
            inputs.append((target, box))
            continue
        # A sheet's own name first, then the workbook's, as Excel looks them up.
        key = f"{target}!{reference}".upper()
        if key not in names and named_sheet is None:
            key = reference.upper()
        if key not in names or key in changed:
            return None
        if key not in boxes:
            boxes[key] = _name_boxes(names[key], sheets)
        if boxes[key] is None:
            return None
        inputs.extend(boxes[key])
    return inputs


def _name_boxes(info: dict, sheets: set[str]) -> list[tuple[str, _Box]] | None:
    """The cells a name points to, as few boxes as cover exactly them: a name
    over a range lists every cell, and formulas that use it are many."""
    if info.get("status") not in {"single", "range"}:
        return None
    rows: dict[tuple[str, int], list[int]] = defaultdict(list)
    for location in [info["location"]] if info["status"] == "single" else info["locations"]:
        point = split_location(location)
        if point is None or point[0] not in sheets:
            return None
        rows[(point[0], point[1])].append(point[2])
    # Runs of rows in each column, then columns side by side with the same run.
    columns: dict[tuple[str, int, int], list[int]] = defaultdict(list)
    for (sheet, col), found in rows.items():
        found = sorted(set(found))
        start = found[0]
        for previous, row in zip(found, found[1:] + [None]):
            if row != previous + 1:
                columns[(sheet, start, previous)].append(col)
                start = row
    boxes = []
    for (sheet, r1, r2), cols in sorted(columns.items()):
        cols.sort()
        start = cols[0]
        for previous, col in zip(cols, cols[1:] + [None]):
            if col != previous + 1:
                boxes.append((sheet, (start, r1, previous, r2)))
                start = col
    return boxes


def names_by_key(snapshot: WorkbookSnapshot) -> dict[str, dict]:
    """Defined names keyed in upper case ("NAME" or "SHEET!NAME")."""
    return {key.upper(): info for key, info in snapshot.defined_names.items()}


def reached(
    baseline: WorkbookSnapshot, candidate: WorkbookSnapshot, edited: list[str]
) -> set[str]:
    """Locations of the candidate's formulas whose result the edit can change.

    ``edited`` lists the candidate locations that changed: cells edited
    directly, added or removed, and formulas whose result changed.
    """
    names = names_by_key(candidate)
    before = names_by_key(baseline)
    changed = {key for key in before.keys() | names.keys() if before.get(key) != names.get(key)}
    if not edited and not changed:
        return set()
    sheets = {name.upper() for name in candidate.sheets}
    formulas = {
        location: cell.formula
        for location, cell in candidate.cells.items()
        if cell.is_formula and cell.formula
    }
    result: set[str] = set()
    frontier: list[tuple[str, int, int]] = []
    edited_set = set(edited)
    by_cell: dict[tuple[str, int, int], list[str]] = defaultdict(list)
    # Large ranges: (sheet, column or 0 for any column, row block) and sheet.
    by_block: dict[tuple[str, int, int], list[tuple[_Box, str]]] = defaultdict(list)
    by_sheet: dict[str, list[tuple[_Box, str]]] = defaultdict(list)
    boxes: dict[str, list[tuple[str, _Box]] | None] = {}

    def reach(location: str) -> None:
        if location in result:
            return
        result.add(location)
        point = split_location(location)
        if point is not None:
            frontier.append(point)

    for location, formula in formulas.items():
        point = split_location(location)
        inputs = None if point is None else formula_inputs(point[0], formula, sheets, names, changed, boxes)
        if inputs is None or location in edited_set:
            reach(location)
            continue
        for sheet, (c1, r1, c2, r2) in inputs:
            if (c2 - c1 + 1) * (r2 - r1 + 1) <= _INDEXED_CELLS:
                for col in range(c1, c2 + 1):
                    for row in range(r1, r2 + 1):
                        by_cell[(sheet, col, row)].append(location)
                continue
            area = ((c1, r1, c2, r2), location)
            blocks = range(r1 // _BLOCK_ROWS, r2 // _BLOCK_ROWS + 1)
            columns = range(c1, c2 + 1) if c2 - c1 < _NARROW_COLUMNS else [0]
            if len(blocks) * len(columns) > _MAX_BUCKETS:
                by_sheet[sheet].append(area)
                continue
            for col in columns:
                for block in blocks:
                    by_block[(sheet, col, block)].append(area)
    for location in edited:
        point = split_location(location)
        if point is not None:
            frontier.append(point)
    while frontier:
        sheet, col, row = frontier.pop()
        for location in by_cell.get((sheet, col, row), ()):
            reach(location)
        for key in ((sheet, col, row // _BLOCK_ROWS), (sheet, 0, row // _BLOCK_ROWS)):
            areas = by_block.get(key)
            if areas:
                # Drop ranges already reached, so each is checked until it is.
                kept = []
                for area in areas:
                    (c1, r1, c2, r2), location = area
                    if location in result:
                        continue
                    if c1 <= col <= c2 and r1 <= row <= r2:
                        reach(location)
                    else:
                        kept.append(area)
                by_block[key] = kept
        for (c1, r1, c2, r2), location in by_sheet.get(sheet, ()):
            if location not in result and c1 <= col <= c2 and r1 <= row <= r2:
                reach(location)
    return result
