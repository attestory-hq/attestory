"""Align two Excel snapshots across inserted and deleted rows and columns.

The Excel diff compares cells by address. When a row is inserted above a total,
every cell below it moves down one row, so an address-based diff sees the
total's old address now holding a typed number and reports a hardcoded
override. This module works out, per sheet, where each old row and column ended
up, and rewrites old formulas the way Excel adjusts references on insertion and
deletion. The diff can then compare every cell with the cell it became.

Alignment is a heuristic: rows (then columns) are matched by content using
formulas in a position-independent form. It is only used when it explains more
of the workbook than comparing addresses does, so an ordinary edit keeps the
address-based comparison.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import pairwise

from openpyxl.utils import column_index_from_string, get_column_letter

from attestory.core.formulas import tokenize

# Sheets larger than this are compared by address only.
MAX_ALIGNED_CELLS = 200_000
MAX_LCS_CELLS = 250_000

_CELL_PART = re.compile(r"^(\$?)([A-Z]{1,3})(\$?)([0-9]+)$")
_COL_PART = re.compile(r"^(\$?)([A-Z]{1,3})$")
_ROW_PART = re.compile(r"^(\$?)([0-9]+)$")
CELL_ID = re.compile(r"^([A-Z]{1,3})([0-9]+)$")
DELETED_SUFFIX = " (deleted)"


@dataclass
class AxisMap:
    """Where each old row (or column) of one sheet went; 1-based."""

    mapping: dict[int, int]
    old_count: int
    new_count: int
    deleted: list[int] = field(default_factory=list)
    inserted: list[int] = field(default_factory=list)
    last_old: int = 0
    non_monotonic: bool = False  # lines moved past each other (a reorder)

    @classmethod
    def build(cls, mapping: dict[int, int], old_count: int, new_count: int) -> AxisMap:
        # Lines after the last matched one are compared at the same offset as
        # it: content added or removed at the end isn't an insertion/deletion.
        last_old = max(mapping, default=0)
        last_new = max(mapping.values(), default=0)
        image = set(mapping.values())
        ordered = sorted(mapping.items())
        return cls(
            mapping=mapping,
            old_count=old_count,
            new_count=new_count,
            deleted=[i for i in range(1, last_old + 1) if i not in mapping],
            inserted=[j for j in range(1, last_new + 1) if j not in image],
            last_old=last_old,
            non_monotonic=any(a[1] > b[1] for a, b in pairwise(ordered)),
        )

    @property
    def is_identity(self) -> bool:
        return not self.deleted and not self.inserted and all(
            old == new for old, new in self.mapping.items()
        )

    def map_index(self, index: int) -> int | None:
        if index in self.mapping:
            return self.mapping[index]
        if not self.mapping:
            return index
        if index > self.last_old:
            return index + self.mapping[self.last_old] - self.last_old
        return None  # deleted

    def map_span(self, start: int, end: int) -> tuple[int, int] | None:
        """Map an inclusive span the way Excel shrinks or grows a range: its
        first and last lines that weren't deleted, looked for from each end.
        Where lines inside it were reordered, it covers its surviving lines'
        new places, first to last, as Excel writes a range: one holding both
        of two swapped columns keeps its extent (A2:B7 stays A2:B7). Formulas
        that read such a range by position are checked on their own
        (audit's lookup_columns_reordered)."""
        if self.non_monotonic:
            mapped = [i for n in range(start, end + 1) if (i := self.map_index(n)) is not None]
            return (min(mapped), max(mapped)) if mapped else None
        first = next((i for i in map(self.map_index, range(start, end + 1)) if i is not None), None)
        return None if first is None else (
            first, next(i for i in map(self.map_index, range(end, start - 1, -1)) if i is not None)
        )


@dataclass
class SheetAlignment:
    rows: AxisMap
    cols: AxisMap

    def map_cell(self, col: int, row: int) -> tuple[int, int] | None:
        new_row = self.rows.map_index(row)
        new_col = self.cols.map_index(col)
        if new_row is None or new_col is None:
            return None
        return new_col, new_row


@lru_cache(maxsize=1 << 16)
def split_cell_id(cell_id: str) -> tuple[int, int] | None:
    match = CELL_ID.match(cell_id or "")
    if not match:
        return None
    return column_index_from_string(match.group(1)), int(match.group(2))


def _cell_id(col: int, row: int) -> str:
    return f"{get_column_letter(col)}{row}"


def split_operand(value: str) -> tuple[str | None, str] | None:
    """Split a range operand into (unquoted upper-case sheet or None, reference).

    Returns None for operands this module doesn't translate: external
    references, 3D references across several sheets and malformed quoting.
    """
    if value.startswith("'"):
        index = 1
        while index < len(value):
            if value[index] == "'":
                if index + 1 < len(value) and value[index + 1] == "'":
                    index += 2
                    continue
                break
            index += 1
        if index + 1 >= len(value) or value[index + 1] != "!":
            return None
        sheet = value[1:index].replace("''", "'")
        reference = value[index + 2 :]
    elif "!" in value:
        sheet, reference = value.rsplit("!", 1)
    else:
        return None, value
    if "[" in sheet or ":" in sheet:
        return None
    return sheet.upper(), reference


@lru_cache(maxsize=1 << 16)
def parse_reference(reference: str) -> tuple[tuple[str, re.Match], ...] | None:
    """A reference's parts, worked out once per text (shared: a tuple)."""
    # Excel addresses are case-insensitive. Never fold quoted text or Unicode names.
    if not reference.isascii():
        return None
    parts = reference.upper().split(":")
    if len(parts) not in (1, 2):
        return None
    if all(_CELL_PART.match(part) for part in parts):
        return tuple(("cell", _CELL_PART.match(part)) for part in parts)
    if len(parts) == 2 and all(_COL_PART.match(part) for part in parts):
        return tuple(("col", _COL_PART.match(part)) for part in parts)
    if len(parts) == 2 and all(_ROW_PART.match(part) for part in parts):
        return tuple(("row", _ROW_PART.match(part)) for part in parts)
    return None


def formula_tokens(norm_formula: str):
    body = norm_formula
    wrapped = body.startswith("{") and body.endswith("}")
    if wrapped:
        body = body[1:-1]
    return tokenize("=" + body), wrapped


def _rewrite(norm_formula: str, rewrite_operand, *, external: bool = False) -> str:
    """Rewrite each range operand of a normalized formula.

    ``rewrite_operand(sheet, parsed_parts)`` returns the new reference text
    (without sheet prefix) or None to keep the operand as written. With
    ``external``, references into other workbooks ([1]Data!A1) are rewritten
    too, their book and sheet passed as written in place of the sheet.
    """
    if not norm_formula:
        return norm_formula
    if _plain(norm_formula):
        # Without text, spaces or quotes, the tokenizer's range operands are
        # exactly the runs of reference characters not followed by "(": skip it.
        def run(match):
            if norm_formula[match.end() : match.end() + 1] == "(":
                return match.group()  # a function's name
            return _rewrite_operand(match.group(), rewrite_operand)

        return _REFERENCE_RUN.sub(run, norm_formula)
    tokens, wrapped = formula_tokens(norm_formula)
    if tokens is None:
        return norm_formula
    pieces = []
    for token in tokens:
        value = token.value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            value = _rewrite_operand(value, rewrite_operand, external=external)
        pieces.append(value)
    rebuilt = "".join(pieces)
    return f"{{{rebuilt}}}" if wrapped else rebuilt


# A normalized formula the tokenizer splits only at these operators, commas
# and parentheses; a range operator next to a parenthesis, as in
# INDEX(...):B5, is left to the tokenizer.
_PLAIN_BODY = re.compile(r"[A-Za-z0-9$:!._,+\-*/^&=<>%()]*")
_REFERENCE_RUN = re.compile(r"[A-Za-z0-9$:!._]+")


def range_operands(norm_formula: str) -> list[str]:
    """The range operands of a normalized formula, in order, as the tokenizer
    finds them (without it for plain formulas)."""
    if _plain(norm_formula):
        return [
            match.group()
            for match in _REFERENCE_RUN.finditer(norm_formula)
            if norm_formula[match.end() : match.end() + 1] != "(" and _is_range(match.group())
        ]
    tokens, _ = formula_tokens(norm_formula)
    return [t.value for t in tokens or () if t.type == "OPERAND" and t.subtype == "RANGE"]


# 1E+5 is one number to the tokenizer but two runs here.
_EXPONENT = re.compile(r"\d[Ee][+-]")


def _plain(norm_formula: str) -> bool:
    return (
        _PLAIN_BODY.fullmatch(norm_formula) is not None
        and "):" not in norm_formula
        and ":(" not in norm_formula
        and not _EXPONENT.search(norm_formula)
    )


def _is_range(operand: str) -> bool:
    """Whether the tokenizer calls an operand a range: not a logical value
    and not something float() reads, as openpyxl decides."""
    if operand in {"TRUE", "FALSE"}:
        return False
    try:
        float(operand)
    except ValueError:
        return True
    return False


def _rewrite_operand(value: str, rewrite_operand, *, external: bool = False) -> str:
    split = split_operand(value)
    if split is None and external:
        split = _split_external(value)
    if split is None:
        return value
    sheet, reference = split
    parsed = parse_reference(reference)
    if parsed is None:
        return value
    new_reference = rewrite_operand(sheet, parsed)
    if new_reference is None:
        return value
    return value[: len(value) - len(reference)] + new_reference


def _split_external(value: str) -> tuple[str, str] | None:
    """A reference into another workbook as (book and sheet as written,
    reference): [1]Data!A1 or '[Plan.xlsx]Q4 Data'!A1:B2. Not one across
    several sheets ([1]A:C!A1)."""
    prefix, bang, reference = value.rpartition("!")
    if not bang or "[" not in prefix or ":" in prefix:
        return None
    return prefix, reference


_PLAIN_SHEET = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


def sheet_prefix(name: str) -> str:
    """A sheet name as a formula writes it before "!", quoted when needed."""
    if _PLAIN_SHEET.match(name) and not _CELL_PART.match(name.upper()):
        return name
    return "'" + name.replace("'", "''") + "'"


def rename_sheets(norm_formula: str, renames: dict[str, str], *, upper: bool = True) -> str:
    """Point references to renamed sheets at their new names, as Excel does.

    ``renames`` maps upper-case old names to new names. ``upper`` matches the
    upper-case operands of a normalized formula; pass False for formula text.
    """
    if not norm_formula or not renames:
        return norm_formula
    tokens, wrapped = formula_tokens(norm_formula)
    if tokens is None:
        return norm_formula
    pieces = []
    for token in tokens:
        value = token.value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            split = split_operand(value)
            if split is not None and split[0] is not None and split[0] in renames:
                value = f"{sheet_prefix(renames[split[0]])}!{split[1]}"
                if upper:
                    value = value.upper()
        pieces.append(value)
    rebuilt = "".join(pieces)
    return f"{{{rebuilt}}}" if wrapped else rebuilt


# The last column and row of a worksheet: C:C is C1:C1048576, 2:2 is A2:XFD2.
MAX_COLUMN = 16_384
MAX_ROW = 1_048_576


def range_box(parsed) -> tuple[int, int, int, int] | None:
    """(first column, first row, last column, last row) of a parsed range."""
    if parsed is None or len(parsed) != 2:
        return None
    kind = parsed[0][0]
    if kind == "col":
        cols = [column_index_from_string(match.group(2)) for _, match in parsed]
        return min(cols), 1, max(cols), MAX_ROW
    if kind == "row":
        rows = [int(match.group(2)) for _, match in parsed]
        return 1, min(rows), MAX_COLUMN, max(rows)
    cols = [column_index_from_string(match.group(2)) for _, match in parsed]
    rows = [int(match.group(4)) for _, match in parsed]
    return min(cols), min(rows), max(cols), max(rows)


def narrowed_ranges(old_formula: str | None, new_formula: str | None) -> list[tuple[str, str]]:
    """Ranges a formula now covers less of, when nothing else about it changed.

    ``=SUM(B2:B13)`` -> ``=SUM(B2:B12)`` returns ``[("B2:B13", "B2:B12")]``:
    the total quietly drops a row. Whole columns and rows count as the full
    sheet height or width, so ``GL!C:C`` -> ``GL!C2:C50`` is narrowed too. A
    range written differently but covering the same cells (``B2:B3`` ->
    ``$B$2:$B$3``) is not. Any other change to the formula returns nothing,
    so ordinary rewrites stay ordinary formula changes.
    """
    if not old_formula or not new_formula:
        return []
    old_tokens, _ = formula_tokens(old_formula)
    new_tokens, _ = formula_tokens(new_formula)
    if old_tokens is None or new_tokens is None or len(old_tokens) != len(new_tokens):
        return []
    narrowed = []
    for old, new in zip(old_tokens, new_tokens, strict=True):
        if (old.type, old.subtype, old.value) == (new.type, new.subtype, new.value):
            continue
        if not (
            old.type == new.type == "OPERAND" and old.subtype == new.subtype == "RANGE"
        ):
            return []
        old_split, new_split = split_operand(old.value), split_operand(new.value)
        if old_split is None or new_split is None or old_split[0] != new_split[0]:
            return []
        outer = range_box(parse_reference(old_split[1]))
        inner = parse_reference(new_split[1])
        if inner is not None and len(inner) == 1 and inner[0][0] == "cell":
            inner = [inner[0], inner[0]]
        inner = range_box(inner)
        if outer is None or inner is None:
            return []
        if not (
            outer[0] <= inner[0]
            and outer[1] <= inner[1]
            and inner[2] <= outer[2]
            and inner[3] <= outer[3]
        ):
            return []
        if inner != outer:
            narrowed.append((old.value, new.value))
    return narrowed


def relative_form(norm_formula: str, col: int, row: int, *, absolute: bool = False) -> str:
    """Position-independent form of a formula.

    References become offsets from the cell (R[-1]C[0]). With ``absolute``,
    parts anchored with "$" stay fixed (R3C2 for $B$3), as Excel copies them;
    without it every part is an offset, which is how rows are matched.
    """

    def part(index: int, anchored: str, own: int, axis: str) -> str:
        if absolute and anchored:
            return f"{axis}{index}"
        return f"{axis}[{index - own}]"

    def rewrite(sheet, parsed):
        out = []
        for kind, match in parsed:
            if kind == "cell":
                target_col = column_index_from_string(match.group(2))
                target_row = int(match.group(4))
                out.append(
                    part(target_row, match.group(3), row, "R")
                    + part(target_col, match.group(1), col, "C")
                )
            elif kind == "col":
                out.append(part(column_index_from_string(match.group(2)), match.group(1), col, "C"))
            else:
                out.append(part(int(match.group(2)), match.group(1), row, "R"))
        return ":".join(out)

    # Excel copies a reference into another workbook as it copies any other:
    # [1]Data!B5 filled down becomes [1]Data!B6.
    return _rewrite(norm_formula, rewrite, external=True)


def translate_formula(
    norm_formula: str, own_sheet: str, alignments: dict[str, SheetAlignment]
) -> str:
    """Adjust an old formula's references for inserted and deleted rows/columns."""
    own = own_sheet.upper()

    def rewrite(sheet, parsed):
        alignment = alignments.get(sheet or own)
        if alignment is None:
            return None
        kinds = [kind for kind, _ in parsed]
        if kinds[0] == "cell":
            cols = [column_index_from_string(m.group(2)) for _, m in parsed]
            rows = [int(m.group(4)) for _, m in parsed]
            if len(parsed) == 1:
                mapped = alignment.map_cell(cols[0], rows[0])
                if mapped is None:
                    return "#REF!"
                (m,) = (match for _, match in parsed)
                return f"{m.group(1)}{get_column_letter(mapped[0])}{m.group(3)}{mapped[1]}"
            col_span = alignment.cols.map_span(min(cols), max(cols))
            row_span = alignment.rows.map_span(min(rows), max(rows))
            if col_span is None or row_span is None:
                return "#REF!"
            first, last = (match for _, match in parsed)
            return (
                f"{first.group(1)}{get_column_letter(col_span[0])}{first.group(3)}{row_span[0]}:"
                f"{last.group(1)}{get_column_letter(col_span[1])}{last.group(3)}{row_span[1]}"
            )
        axis = alignment.cols if kinds[0] == "col" else alignment.rows
        values = [
            column_index_from_string(m.group(2)) if kinds[0] == "col" else int(m.group(2))
            for _, m in parsed
        ]
        span = axis.map_span(min(values), max(values))
        if span is None:
            return "#REF!"
        render = get_column_letter if kinds[0] == "col" else str
        first, last = (match for _, match in parsed)
        return f"{first.group(1)}{render(span[0])}:{last.group(1)}{render(span[1])}"

    return _rewrite(norm_formula, rewrite)


def _is_number(text: str) -> bool:
    try:
        float(text)
    except (TypeError, ValueError):
        return False
    return True


def _grid(rows: list[dict]) -> dict[tuple[int, int], tuple[str, str]]:
    """(col, row) -> exact signature for the populated cells of one sheet."""
    grid = {}
    for record in rows:
        position = split_cell_id(record.get("cell_id") or "")
        if position is None:
            continue
        col, row = position
        if record.get("is_formula"):
            grid[position] = (
                "=",
                relative_form(record.get("norm_formula") or "", col, row, absolute=True),
            )
        elif record.get("val_str"):
            grid[position] = ("v", record["val_str"])
    return grid


def _loose(signature: tuple[str, str]) -> tuple[str, str] | None:
    """Looser signature: text labels only.

    Numbers and formulas are dropped so a row still matches after its formula
    was replaced by a number, the change the audit exists to catch.
    """
    kind, value = signature
    if kind == "=" or _is_number(value):
        return None
    return signature


def _line_signatures(grid, axis: int, count: int, loose: bool) -> list[tuple]:
    lines: list[list] = [[] for _ in range(count)]
    for position, signature in grid.items():
        if loose:
            signature = _loose(signature)
            if signature is None:
                continue
        lines[position[axis] - 1].append((position[1 - axis], signature))
    return [tuple(sorted(line)) for line in lines]


def _lcs_opcodes(old: list, new: list) -> list[tuple[str, int, int, int, int]]:
    width = len(new) + 1
    scores = [[0] * width for _ in range(len(old) + 1)]
    for i in range(len(old) - 1, -1, -1):
        for j in range(len(new) - 1, -1, -1):
            scores[i][j] = (
                scores[i + 1][j + 1] + 1
                if old[i] == new[j]
                else max(scores[i + 1][j], scores[i][j + 1])
            )

    matches = []
    i = j = 0
    while i < len(old) and j < len(new):
        if old[i] == new[j]:
            matches.append((i, j))
            i += 1
            j += 1
        elif scores[i + 1][j] > scores[i][j + 1]:
            i += 1
        else:
            j += 1

    result = []
    i1 = j1 = 0
    for i, j in [*matches, (len(old), len(new))]:
        if i > i1 or j > j1:
            tag = "replace" if i > i1 and j > j1 else "delete" if i > i1 else "insert"
            result.append((tag, i1, i, j1, j))
        if i < len(old):
            result.append(("equal", i, i + 1, j, j + 1))
        i1, j1 = i + 1, j + 1
    return result


def _match(old: list, new: list, old_loose: list, new_loose: list) -> dict[int, int]:
    """Monotonic 1-based mapping of old lines to new lines."""
    mapping: dict[int, int] = {}

    def pair(i1, j1, length):
        for offset in range(length):
            mapping[i1 + offset + 1] = j1 + offset + 1

    opcodes = (
        _lcs_opcodes(old, new)
        if old and new and len(old) * len(new) <= MAX_LCS_CELLS
        else SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    )
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            pair(i1, j1, i2 - i1)
        elif tag == "replace":
            inner = SequenceMatcher(
                None, old_loose[i1:i2], new_loose[j1:j2], autojunk=False
            )
            for inner_tag, a1, a2, b1, b2 in inner.get_opcodes():
                if inner_tag == "equal" or (inner_tag == "replace" and a2 - a1 == b2 - b1):
                    pair(i1 + a1, j1 + b1, a2 - a1)
    return mapping


def _typed(grid):
    """The grid's typed values, without its formulas."""
    return {position: signature for position, signature in grid.items() if signature[0] != "="}


def _unique_matches(old_lines: list, new_lines: list, taken_old, taken_new) -> dict[int, int]:
    """Old line -> new line (1-based) for non-empty lines that occur exactly
    once on each side, leaving out lines already matched."""
    def unique(lines, taken):
        counts = Counter(lines)
        return {line: i for i, line in enumerate(lines, 1) if line and counts[line] == 1 and i not in taken}

    old, new = unique(old_lines, taken_old), unique(new_lines, taken_new)
    return dict(sorted((old[line], new[line]) for line in old.keys() & new.keys()))


def _axis_map(old_grid, new_grid, axis: int) -> AxisMap:
    old_count = max((position[axis] for position in old_grid), default=0)
    new_count = max((position[axis] for position in new_grid), default=0)
    old_exact = _line_signatures(old_grid, axis, old_count, loose=False)
    new_exact = _line_signatures(new_grid, axis, new_count, loose=False)
    old_loose = _line_signatures(old_grid, axis, old_count, loose=True)
    new_loose = _line_signatures(new_grid, axis, new_count, loose=True)
    mapping = _match(old_exact, new_exact, old_loose, new_loose)
    if axis == 0:
        # Moved columns (a reorder) are found by content that occurs once on
        # each side: the whole column (values, and formulas as copied), then
        # its typed values alone (its formulas may read moved cells), then
        # its text labels. Anchors only say where cells went: a column a
        # script moved without adjusting references is found the same way,
        # and its formulas are then compared with the ones Excel would have
        # written, so the references it didn't update are still reported.
        old_values = _line_signatures(_typed(old_grid), axis, old_count, loose=False)
        new_values = _line_signatures(_typed(new_grid), axis, new_count, loose=False)
        anchors: dict[int, int] = {}
        for old_lines, new_lines in ((old_exact, new_exact), (old_values, new_values), (old_loose, new_loose)):
            anchors.update(_unique_matches(old_lines, new_lines, anchors, set(anchors.values())))
        anchored_new = set(anchors.values())
        mapping = {
            i: j for i, j in mapping.items() if i not in anchors and j not in anchored_new
        }
        mapping.update(anchors)
    return AxisMap.build(mapping, old_count, new_count)


def _identity(count_old: int, count_new: int) -> AxisMap:
    shared = min(count_old, count_new)
    return AxisMap.build({i: i for i in range(1, shared + 1)}, count_old, count_new)


def _score(old_grid, new_grid, alignment: SheetAlignment) -> int:
    score = 0
    for (col, row), signature in old_grid.items():
        mapped = alignment.map_cell(col, row)
        if mapped is not None and new_grid.get(mapped) == signature:
            score += 1
    return score


def _has_moves(old_grid, new_grid, axis_map: AxisMap, axis: int) -> bool:
    """True when a "deleted" line reappears as an "inserted" one.

    That's a move (for example a sort), not an insertion or deletion. Moves
    are left to the address-based comparison, which handles sorted tables.
    """
    # Old lines after the last matched one move by its offset; those pushed
    # past the end of the sheet are gone too (a sort that brings the last row
    # to the top reads as a row inserted above, the last row pushed out).
    gone = axis_map.deleted + [
        i for i in range(axis_map.last_old + 1, axis_map.old_count + 1)
        if axis_map.mapping and axis_map.map_index(i) > axis_map.new_count
    ]
    if not gone or not axis_map.inserted:
        return False
    old_lines = _line_signatures(old_grid, axis, axis_map.old_count, loose=False)
    new_lines = _line_signatures(new_grid, axis, axis_map.new_count, loose=False)
    deleted = {old_lines[i - 1] for i in gone if old_lines[i - 1]}
    return any(new_lines[j - 1] in deleted for j in axis_map.inserted)


def _contents(rows: list[dict]) -> dict[str, tuple[str, str]]:
    """What _grid reads from each cell, before working out relative forms."""
    contents = {}
    for record in rows:
        if record.get("is_formula"):
            contents[record.get("cell_id") or ""] = ("=", record.get("norm_formula") or "")
        elif record.get("val_str"):
            contents[record.get("cell_id") or ""] = ("v", record["val_str"])
    return contents


def align_sheet(old_rows: list[dict], new_rows: list[dict]) -> SheetAlignment | None:
    """Return an alignment for one sheet, or None to compare by address."""
    if _contents(old_rows) == _contents(new_rows):
        # The same cells give the same grids, whose alignment is the identity:
        # most sheets of a saved workbook weren't touched.
        return None
    old_grid, new_grid = _grid(old_rows), _grid(new_rows)
    if not old_grid or not new_grid:
        return None
    if len(old_grid) + len(new_grid) > MAX_ALIGNED_CELLS:
        return None

    old_rows_count = max(row for _, row in old_grid)
    new_rows_count = max(row for _, row in new_grid)
    old_cols_count = max(col for col, _ in old_grid)
    new_cols_count = max(col for col, _ in new_grid)
    identity = SheetAlignment(
        rows=_identity(old_rows_count, new_rows_count),
        cols=_identity(old_cols_count, new_cols_count),
    )

    rows = _axis_map(old_grid, new_grid, axis=1)
    if _has_moves(old_grid, new_grid, rows, axis=1):
        return None
    # Columns are matched after moving old cells to their new rows.
    shifted = {}
    for (col, row), signature in old_grid.items():
        new_row = rows.map_index(row)
        if new_row is not None:
            shifted[(col, new_row)] = signature
    cols = _axis_map(shifted, new_grid, axis=0) if shifted else identity.cols
    cols = AxisMap.build(cols.mapping, old_cols_count, new_cols_count)
    if _has_moves(shifted, new_grid, cols, axis=0):
        return None
    candidate = SheetAlignment(rows=rows, cols=cols)

    if candidate.rows.is_identity and candidate.cols.is_identity:
        return None
    if _score(old_grid, new_grid, candidate) <= _score(old_grid, new_grid, identity):
        return None
    return candidate


def align_snapshots(
    old_rows: list[dict], new_rows: list[dict]
) -> dict[str, SheetAlignment]:
    """Alignments keyed by upper-case sheet name, for sheets whose layout moved."""
    by_sheet_old: dict[str, list[dict]] = {}
    by_sheet_new: dict[str, list[dict]] = {}
    for record in old_rows:
        by_sheet_old.setdefault(record.get("sheet_name") or "", []).append(record)
    for record in new_rows:
        by_sheet_new.setdefault(record.get("sheet_name") or "", []).append(record)
    alignments = {}
    for sheet, rows in by_sheet_old.items():
        if not sheet or sheet not in by_sheet_new:
            continue
        alignment = align_sheet(rows, by_sheet_new[sheet])
        if alignment is not None:
            alignments[sheet.upper()] = alignment
    return alignments


def remap_old_rows(
    old_rows: list[dict], alignments: dict[str, SheetAlignment]
) -> tuple[list[dict], dict[str, str]]:
    """Move old cells to their new addresses and translate old formulas.

    Returns the remapped rows and a map of new location -> old location for
    cells that moved. Cells on deleted rows or columns keep their old address
    with a "(deleted)" marker so they can't collide with a new cell.
    """
    remapped = []
    moved: dict[str, str] = {}
    for record in old_rows:
        record = dict(record)
        sheet = record.get("sheet_name") or ""
        alignment = alignments.get(sheet.upper())
        position = split_cell_id(record.get("cell_id") or "")
        if alignment is not None and position is not None:
            mapped = alignment.map_cell(*position)
            if mapped is None:
                record["cell_id"] = record["cell_id"] + DELETED_SUFFIX
            else:
                new_id = _cell_id(*mapped)
                if new_id != record["cell_id"]:
                    moved[f"{sheet}!{new_id}"] = f"{sheet}!{record['cell_id']}"
                record["cell_id"] = new_id
        if record.get("is_formula") and record.get("norm_formula"):
            record["norm_formula"] = translate_formula(
                record["norm_formula"], sheet, alignments
            )
        remapped.append(record)
    return remapped, moved


def _runs(indices: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for index in sorted(indices):
        if runs and index == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs


def structural_changes(
    alignments: dict[str, SheetAlignment], sheet_names: dict[str, str]
) -> list[dict]:
    """Describe inserted and deleted rows and columns, in Excel's 2:3 / B:C notation."""
    changes = []
    for key in sorted(alignments):
        alignment = alignments[key]
        sheet = sheet_names.get(key, key)
        for axis_name, axis, render in (
            ("row", alignment.rows, str),
            ("column", alignment.cols, get_column_letter),
        ):
            for action, indices in (("inserted", axis.inserted), ("deleted", axis.deleted)):
                for start, end in _runs(indices):
                    count = end - start + 1
                    noun = axis_name if count == 1 else f"{axis_name}s"
                    changes.append(
                        {
                            "location": f"{sheet}!{render(start)}:{render(end)}",
                            "change": f"{axis_name}s_{action}",
                            "count": count,
                            "old_val": "",
                            "new_val": f"{count} {noun} {action}",
                        }
                    )
    return changes


def ranges_not_extended(
    new_rows: list[dict],
    alignments: dict[str, SheetAlignment],
    new_values: dict[tuple[str, int, int], str],
) -> list[dict]:
    """Ranges that end right before (or start right after) inserted rows or
    columns holding values, and so leave the inserted data out."""
    findings = []
    inserted_rows = {
        key: _runs(alignment.rows.inserted) for key, alignment in alignments.items()
    }
    inserted_cols = {
        key: _runs(alignment.cols.inserted) for key, alignment in alignments.items()
    }
    for record in new_rows:
        if not record.get("is_formula") or not record.get("norm_formula"):
            continue
        own = (record.get("sheet_name") or "").upper()
        seen: set[str] = set()

        def check(sheet, parsed, record=record, own=own, seen=seen):
            key = sheet or own
            if key not in alignments or parsed[0][0] != "cell" or len(parsed) != 2:
                return
            cols = sorted(column_index_from_string(m.group(2)) for _, m in parsed)
            rows = sorted(int(m.group(4)) for _, m in parsed)
            text = ":".join(m.group(0) for _, m in parsed)
            # Where the formula is, when the range is on its own sheet.
            here = split_cell_id(record.get("cell_id") or "") if key == own else None
            # Only a range that runs down rows can miss inserted rows, and only
            # one that runs across columns can miss inserted columns: a row
            # total such as SUM(B8:M8) beside an inserted row 9 can't.
            for start, end in inserted_rows.get(key, []) if rows[1] > rows[0] else []:
                if rows[1] == start - 1 or rows[0] == end + 1:
                    has_data = any(
                        new_values.get((key, c, r))
                        for c in range(cols[0], cols[1] + 1)
                        for r in range(start, end + 1)
                    )
                    if has_data and text not in seen:
                        seen.add(text)
                        # The inserted rows lie between the range and the
                        # formula, as a new line above its total.
                        between = here is not None and cols[0] <= here[0] <= cols[1] and (
                            (rows[1] == start - 1 and here[1] > end)
                            or (rows[0] == end + 1 and here[1] < start)
                        )
                        findings.append(
                            _range_finding(record, text, "rows", start, end, str, between)
                        )
            for start, end in inserted_cols.get(key, []) if cols[1] > cols[0] else []:
                if cols[1] == start - 1 or cols[0] == end + 1:
                    has_data = any(
                        new_values.get((key, c, r))
                        for c in range(start, end + 1)
                        for r in range(rows[0], rows[1] + 1)
                    )
                    if has_data and text not in seen:
                        seen.add(text)
                        between = here is not None and rows[0] <= here[1] <= rows[1] and (
                            (cols[1] == start - 1 and here[0] > end)
                            or (cols[0] == end + 1 and here[0] < start)
                        )
                        findings.append(
                            _range_finding(
                                record, text, "columns", start, end, get_column_letter, between
                            )
                        )
            return

        _rewrite(record["norm_formula"], check)
    return findings


def _range_finding(record, text, axis, start, end, render, between=False) -> dict:
    span = f"{render(start)}:{render(end)}"
    return {
        "between": between,
        "location": f"{record['sheet_name']}!{record['cell_id']}",
        "formula": record.get("formula", ""),
        "range": text,
        "inserted": span,
        "old_val": "",
        "new_val": f"{text} stops next to inserted {axis} {span}",
        "reason": (
            f"The range {text} ends next to the {axis} inserted at {span}, which "
            "hold values, so the inserted data isn't included. Extend the range "
            "if it should be."
        ),
    }
