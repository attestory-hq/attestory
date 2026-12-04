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

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError

from attestory.core.align import _box, _parse_reference, _split_operand, split_cell_id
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


def _split(location: str) -> tuple[str, int, int] | None:
    sheet, _, ref = location.rpartition("!")
    parsed = split_cell_id(ref)
    if parsed is None:
        return None
    return sheet.upper(), parsed[0], parsed[1]


def _inputs(
    sheet: str, formula: str, sheets: set[str], names: dict[str, dict], changed: set[str]
) -> list[tuple[str, _Box]] | None:
    """The ranges a formula reads, as (upper-case sheet, box), or None when
    they can't all be worked out from its text."""
    try:
        tokens = Tokenizer(formula).items
    except TokenizerError:
        return None
    inputs = []
    for token in tokens:
        if token.type == "FUNC" and token.subtype == "OPEN":
            if token.value.upper().removeprefix("_XLFN.") in _INDIRECT_FUNCTIONS:
                return None
            continue
        if token.type != "OPERAND" or token.subtype != "RANGE":
            continue
        split = _split_operand(token.value)
        if split is None:
            return None
        named_sheet, reference = split
        target = named_sheet or sheet
        parsed = _parse_reference(reference)
        if parsed is not None:
            if target not in sheets:
                return None
            box = _box(parsed if len(parsed) == 2 else parsed * 2)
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
        info = names[key]
        if info.get("status") not in {"single", "range"}:
            return None
        targets = [info["location"]] if info["status"] == "single" else info["locations"]
        for location in targets:
            point = _split(location)
            if point is None or point[0] not in sheets:
                return None
            inputs.append((point[0], (point[1], point[2], point[1], point[2])))
    return inputs


def _names(snapshot: WorkbookSnapshot) -> dict[str, dict]:
    """Defined names keyed in upper case ("NAME" or "SHEET!NAME")."""
    return {key.upper(): info for key, info in snapshot.defined_names.items()}


def reached(
    baseline: WorkbookSnapshot, candidate: WorkbookSnapshot, edited: list[str]
) -> set[str]:
    """Locations of the candidate's formulas whose result the edit can change.

    ``edited`` lists the candidate locations that changed: cells edited
    directly, added or removed, and formulas whose result changed.
    """
    names = _names(candidate)
    before = _names(baseline)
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

    def reach(location: str) -> None:
        if location in result:
            return
        result.add(location)
        point = _split(location)
        if point is not None:
            frontier.append(point)

    for location, formula in formulas.items():
        point = _split(location)
        inputs = None if point is None else _inputs(point[0], formula, sheets, names, changed)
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
        point = _split(location)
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
