"""Compare an edited workbook with its original and apply checks.

Outcomes:
- PASS: every required check ran and passed.
- FAIL: a required check failed (other checks may still be incomplete).
- INCOMPLETE: nothing failed, but at least one required check couldn't run.

Checks that run with no configuration:
- the original is available for comparison;
- formulas weren't replaced by typed values or deleted;
- numbers weren't replaced by text that looks like a number;
- formulas still use the cells and numbers they did: none was left pointing
  at cells that moved, had a range narrowed, or gained a typed number, and no
  name they use was pointed at different cells;
- saved results match the saved values they're calculated from (simple
  formulas only; see attestory.core.evaluate);
- the edit didn't introduce Excel errors (#REF!, #DIV/0!, ...);
- formulas don't refer to sheets that no longer exist (a sheet deleted by a
  script leaves them with their old saved result until recalculated).

Cells are compared with where they moved to when rows or columns were
inserted or deleted (see attestory.core.align), and with their sheet's new
name when a sheet was renamed.

Rules (``must_be_formula`` and ``assertions``) add more checks.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace

from openpyxl.utils import get_column_letter

from attestory.core import changelist
from attestory.core.align import (
    DELETED_SUFFIX,
    align_snapshots,
    formula_tokens,
    narrowed_ranges,
    parse_reference,
    range_box,
    range_operands,
    ranges_not_extended,
    relative_form,
    remap_old_rows,
    rename_sheets,
    split_cell_id,
    split_operand,
    structural_changes,
    translate_formula,
)
from attestory.core.evaluate import calculate_missing, stale_results
from attestory.core.formulas import (
    added_constants,
    added_limits,
    approximate_lookups,
    function_calls,
    hidden_errors,
    normalize_formula,
    replaced_references,
    retyped_lookup_keys,
    sheet_references,
    swapped_terms,
    translate,
)
from attestory.core.locations import (
    Box,
    area_text,
    canonical_boxes,
    describe_boxes,
    name_boxes,
    resolve,
)
from attestory.core.memo import text_cache
from attestory.core.messages import describe, place
from attestory.core.reach import reached
from attestory.core.subtotals import (
    added_twice,
    double_count_data,
    double_counted,
    holds_a_number,
    same_addition,
)
from attestory.core.values import looks_numeric
from attestory.core.workbook import Cell, WorkbookSnapshot

BLOCKING = "blocking"
REVIEW = "review"
INFO = "info"
CALCULATION_LIMIT = "full workbook recalculation. Attestory can recompute only supported simple formulas."
# What each severity is called wherever findings are shown. The JSON keeps the
# severity values; only the display names are these.
SEVERITY_NAMES = {BLOCKING: "error", REVIEW: "warning", INFO: "advisory"}
_NO_CELL = Cell(None, None, None, None, "empty")


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number} {singular if number == 1 else plural}"


@dataclass(frozen=True)
class Evidence:
    """What a lint finding shows, to tell whether the original had the same.

    ``signature`` must match exactly (ERR001: the function, how many rows or
    columns apart and which way); ``parts`` are the separate things wrong
    (ERR005: each pair of neighbouring keys out of order), and a finding with
    only parts the original had is no new mistake. Kept on a finding as the
    attribute ``evidence``, never in its JSON.
    """

    signature: tuple
    parts: frozenset = frozenset()

    def within(self, earlier: Evidence | None) -> bool:
        return earlier is not None and self.signature == earlier.signature and self.parts <= earlier.parts


@dataclass
class Finding:
    kind: str
    location: str
    severity: str
    title: str
    explanation: str
    next_step: str
    before: dict | None = None
    after: dict | None = None
    locations: list[str] | None = None
    # Where the cell was in the original, when inserted or deleted rows or
    # columns moved it.
    moved_from: str | None = None
    # constant_added, limit_added, reference_replaced: the typed numbers added
    # to the formula.
    constants: list[str] | None = None
    # reference_replaced: the references the formula no longer uses.
    # reads_empty_cells, reference_repointed: the references it uses now;
    # sign_flipped: the terms whose sign flipped.
    references: list[str] | None = None
    # reads_empty_cells, reference_repointed: the references those replaced.
    instead_of: list[str] | None = None
    # range_not_extended: the range, and the inserted rows or columns it skips.
    # inconsistent_with_neighbours: the neighbours whose pattern it breaks.
    # range_narrowed: the range the formula used, and what it uses now.
    range: str | None = None
    inserted: str | None = None
    narrowed_to: str | None = None
    # references_not_updated: the formula as Excel would have adjusted it.
    # inconsistent_with_neighbours: the neighbours' formula as it would read here.
    expected: str | None = None
    # result_out_of_date: the result recomputed from the saved values.
    calculated: float | None = None
    # missing_sheet, existing_missing_sheet: the sheet the formula refers to.
    sheet: str | None = None
    # The group of identical changes the finding belongs to (FindingGroup.id).
    group: str | None = None
    # request_done_wrong, request_not_done: the request's ID in the change list.
    request: str | None = None
    # Findings from attestory.core.lint: the rule's code (ERR001, ...), the
    # function concerned (SUMIFS, VLOOKUP, ...) and a short detail
    # ("start 1 row apart", "ascending").
    code: str | None = None
    function: str | None = None
    detail: str | None = None
    # ranges_misaligned: the text label at the head of the range paired with
    # the first one (its column header), and where each paired cell lies
    # from the value it's matched with: above, below, left or right.
    header: str | None = None
    direction: str | None = None
    # circular_reference: whether the loop runs only through the results of IF
    # functions, and whether iterative calculation is on. Independent.
    through_if: bool | None = None
    iterative: bool | None = None
    # lookup_on_unsorted_data: the type of keys whose order was checked, the
    # lookup value's (number, text or boolean); None when it can't be told.
    key_type: str | None = None
    # Subtotals whose inputs are also included in the total at location.
    subtotal_locations: list[str] | None = None
    # error_shown: how many of its cells got their error from a cell they use
    # ("carried"), from a reference to deleted cells ("lost_reference") or
    # hold it with no formula ("pasted"). Cells whose error arises in them
    # aren't counted.
    causes: dict[str, int] | None = None


@dataclass
class FindingGroup:
    """Findings of one kind whose formulas changed the same way, side by side.

    Reports list a group once instead of each of its findings, which keep
    their place in ``findings`` with ``group`` set. Blocking findings are
    never grouped.
    """

    id: str
    kind: str
    severity: str
    location: str
    count: int
    locations: list[str]
    change: str | None
    title: str
    explanation: str
    next_step: str


@dataclass
class Check:
    id: str
    label: str
    status: str  # passed, failed, incomplete, not_applicable
    required: bool = True
    detail: str = ""


@dataclass
class AuditReport:
    outcome: str
    headline: str
    baseline_sha256: str | None
    candidate_sha256: str
    findings: list[Finding] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    not_inspected: list[str] = field(default_factory=list)
    groups: list[FindingGroup] = field(default_factory=list)
    # Cells the edit changed itself (typed values, formulas, cells added or
    # removed), and formula cells whose result changed only because of them.
    direct_edits: list[str] = field(default_factory=list)
    knock_on_changes: list[str] = field(default_factory=list)
    edit_summary: str = ""
    # Formula results the edited workbook didn't store, calculated by
    # Attestory for simple formulas (see evaluate.calculate_missing).
    calculated_results: list[str] = field(default_factory=list)
    # The change list's requests and their results (docs/CHANGE_LIST.md);
    # None when neither workbook has one and none was given.
    change_list: dict | None = None
    # What a lint report covered, measured (sheets, formulas, formulas without a
    # saved result, rules that ran or stopped); None for compare.
    coverage: dict | None = None
    recalculation: dict | None = None

    @property
    def passed(self) -> bool:
        return self.outcome == "PASS"

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "passed": self.passed,
            "headline": self.headline,
            "baseline_sha256": self.baseline_sha256,
            "candidate_sha256": self.candidate_sha256,
            "findings": [
                {key: value for key, value in asdict(item).items() if value is not None}
                for item in self.findings
            ],
            "checks": [asdict(item) for item in self.checks],
            "not_inspected": self.not_inspected,
            "groups": [asdict(item) for item in self.groups],
            "direct_edits": self.direct_edits,
            "knock_on_changes": self.knock_on_changes,
            "edit_summary": self.edit_summary,
            "change_list": self.change_list,
            "calculated_results": self.calculated_results,
            **({"recalculation": self.recalculation} if self.recalculation is not None else {}),
            **({"coverage": self.coverage} if self.coverage is not None else {}),
        }


def cell_state(cell: Cell) -> dict:
    state = {"value": cell.value, "value_type": cell.value_type}
    if cell.formula:
        state["formula"] = cell.formula
    return state


def make_finding(kind: str, location: str, severity: str, **data) -> Finding:
    title, explanation, next_step = describe(kind, location, data)
    return Finding(
        kind=kind,
        location=location,
        severity=severity,
        title=title,
        explanation=explanation,
        next_step=next_step,
        before=data.get("before"),
        after=data.get("after"),
        locations=data.get("locations"),
        subtotal_locations=data.get("subtotal_locations"),
        moved_from=data.get("moved_from"),
        constants=data.get("constants"),
        references=data.get("references"),
        instead_of=data.get("instead_of"),
        range=data.get("range"),
        inserted=data.get("inserted"),
        narrowed_to=data.get("narrowed_to"),
        expected=data.get("expected"),
        calculated=data.get("calculated"),
        sheet=data.get("sheet"),
        request=data.get("request"),
        function=data.get("function"),
        detail=data.get("detail"),
        header=data.get("header"),
        direction=data.get("direction"),
        through_if=data.get("through_if") if kind == "circular_reference" else None,
        iterative=data.get("iterative") if kind == "circular_reference" else None,
        key_type=data.get("key_type") if kind == "lookup_on_unsorted_data" else None,
        causes=data.get("causes") if kind == "error_shown" else None,
    )


def _same_value(first: Cell, second: Cell) -> bool:
    return (first.value_type, first.value) == (second.value_type, second.value)


@dataclass
class _Layout:
    """The original's cells at the addresses they have in the edited workbook."""

    cells: dict[str, Cell]
    moved: dict[str, str] = field(default_factory=dict)  # new location -> old
    findings: list[Finding] = field(default_factory=list)
    # The original's normalized formula, where adjusting it for moved cells
    # or renamed sheets changed it, and the adjusted formula as written.
    original: dict[str, str] = field(default_factory=dict)
    adjusted: dict[str, str] = field(default_factory=dict)
    # For defined names: the original's names, renamed sheets (old -> new)
    # and row/column alignments (upper-case sheet -> SheetAlignment).
    names: dict[str, dict] = field(default_factory=dict)
    renames: dict[str, str] = field(default_factory=dict)
    alignments: dict = field(default_factory=dict)
    # The original's cells at their own addresses (after renamed sheets).
    old_cells: dict[str, Cell] = field(default_factory=dict)


def _rows(snapshot: WorkbookSnapshot) -> list[dict]:
    rows = []
    for location, cell in snapshot.cells.items():
        sheet, _, ref = location.rpartition("!")
        rows.append(
            {
                "sheet_name": sheet,
                "cell_id": ref,
                "is_formula": cell.is_formula,
                "formula": cell.formula or "",
                "norm_formula": cell.normalized_formula or "",
                "val_str": "" if cell.value is None else str(cell.value),
            }
        )
    return rows


def _sheet_contents(snapshot: WorkbookSnapshot) -> dict[str, dict[str, tuple]]:
    contents: dict[str, dict[str, tuple]] = {}
    for location, cell in snapshot.cells.items():
        sheet, _, ref = location.rpartition("!")
        contents.setdefault(sheet, {})[ref] = (
            ("formula",) if cell.is_formula else (cell.value_type, cell.value)
        )
    return contents


def _renamed_sheets(baseline: WorkbookSnapshot, candidate: WorkbookSnapshot) -> dict[str, str]:
    """Old name -> new name for sheets that were renamed.

    A sheet that disappeared is matched with a new sheet when most of their
    cells hold the same values (or are formulas) at the same addresses.
    """
    new_names = {name.upper() for name in candidate.sheets}
    old_names = {name.upper() for name in baseline.sheets}
    gone = [name for name in baseline.sheets if name.upper() not in new_names]
    added = [name for name in candidate.sheets if name.upper() not in old_names]
    if not gone or not added:
        return {}
    old_contents, new_contents = _sheet_contents(baseline), _sheet_contents(candidate)
    pairs = []
    for old_index, old in enumerate(gone):
        before = old_contents.get(old, {})
        for new_index, new in enumerate(added):
            after = new_contents.get(new, {})
            size = max(len(before), len(after))
            if not size:
                continue
            same = sum(after.get(ref) == value for ref, value in before.items())
            if same * 2 > size:
                pairs.append((-same / size, old_index, new_index, old, new))
    renames: dict[str, str] = {}
    for *_, old, new in sorted(pairs):
        if old not in renames and new not in renames.values():
            renames[old] = new
    return {old: renames[old] for old in gone if old in renames}


def _rename(snapshot: WorkbookSnapshot, renames: dict[str, str]) -> WorkbookSnapshot:
    upper = {old.upper(): new for old, new in renames.items()}
    cells = {}
    for location, cell in snapshot.cells.items():
        sheet, _, ref = location.rpartition("!")
        cells[f"{renames.get(sheet, sheet)}!{ref}"] = replace(
            cell, normalized_formula=rename_sheets(cell.normalized_formula, upper)
        )
    return replace(
        snapshot,
        sheets=[renames.get(name, name) for name in snapshot.sheets],
        cells=cells,
    )


def _adjusted(cell: Cell, sheet: str, renames: dict[str, str], alignments) -> str:
    """The original formula as Excel would have adjusted it, in its own case."""
    body = cell.formula.removeprefix("=")
    if renames:
        body = rename_sheets(body, {old.upper(): new for old, new in renames.items()}, upper=False)
    if alignments:
        body = translate_formula(body, sheet, alignments)
    if normalize_formula(f"={body}") == cell.normalized_formula:
        return f"={body}"
    return f"={cell.normalized_formula}"


def _layout(baseline: WorkbookSnapshot, candidate: WorkbookSnapshot) -> _Layout:
    """Account for renamed sheets and inserted and deleted rows and columns.

    Without this, inserting a row above a total moves the total down and its
    old address appears to hold a typed number.
    """
    originals = [cell.normalized_formula for cell in baseline.cells.values()]
    names = dict(baseline.defined_names)
    renames = _renamed_sheets(baseline, candidate)
    findings = [
        make_finding("sheet_renamed", new, INFO, moved_from=old) for old, new in renames.items()
    ]
    if renames:
        baseline = _rename(baseline, renames)
    old_rows, new_rows = _rows(baseline), _rows(candidate)
    alignments = align_snapshots(old_rows, new_rows)
    if not alignments:
        cells = dict(baseline.cells)
        original, adjusted = {}, {}
        for (location, cell), first in zip(cells.items(), originals, strict=True):
            if first and first != cell.normalized_formula:
                original[location] = first
                adjusted[location] = _adjusted(
                    cell, location.rpartition("!")[0], renames, alignments
                )
        return _Layout(
            cells=cells,
            findings=findings,
            original=original,
            adjusted=adjusted,
            names=names,
            renames=renames,
            old_cells=dict(baseline.cells),
        )

    remapped, moved = remap_old_rows(old_rows, alignments)
    cells = {}
    original, adjusted = {}, {}
    for (location, cell), row, first in zip(
        baseline.cells.items(), remapped, originals, strict=True
    ):
        sheet = location.rpartition("!")[0]
        key = f"{sheet}!{row['cell_id']}"
        normalized = row["norm_formula"] or cell.normalized_formula
        cells[key] = replace(cell, normalized_formula=normalized)
        if first and first != normalized:
            original[key] = first
            adjusted[key] = _adjusted(cells[key], sheet, renames, alignments)

    sheet_names = {name.upper(): name for name in candidate.sheets}
    findings.extend(
        make_finding(
            change["change"],
            change["location"],
            INFO,
            count=change["count"],
        )
        for change in structural_changes(alignments, sheet_names)
    )
    values = {}
    for row in new_rows:
        position = split_cell_id(row["cell_id"])
        if position and row["val_str"]:
            values[(row["sheet_name"].upper(), *position)] = row["val_str"]
    for item in ranges_not_extended(new_rows, alignments, values):
        between = item["between"]
        findings.append(
            make_finding(
                "total_misses_inserted" if between else "range_not_extended",
                item["location"],
                BLOCKING if between else REVIEW,
                range=item["range"],
                inserted=item["inserted"],
                after={"formula": item["formula"]},
            )
        )
    return _Layout(
        cells=cells,
        moved=moved,
        findings=findings,
        original=original,
        adjusted=adjusted,
        names=names,
        renames=renames,
        alignments=alignments,
        old_cells=dict(baseline.cells),
    )


def _locations(layout: _Layout, candidate: WorkbookSnapshot) -> list[str]:
    return list(layout.cells) + [
        key for key in candidate.cells if key not in layout.cells
    ]


def _row_contents(cells: dict[str, Cell]) -> dict[str, dict[int, tuple]]:
    """Sheet -> row -> what the row holds: each cell's column, value and
    formula as copied (its position-independent form), so a row reads the
    same wherever it is."""
    rows: dict[str, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for location, cell in cells.items():
        if location.endswith(DELETED_SUFFIX):
            continue
        sheet, _, ref = location.rpartition("!")
        position = split_cell_id(ref)
        if position is None:
            continue
        col, row = position
        form = (
            relative_form(cell.normalized_formula or "", col, row, absolute=True)
            if cell.is_formula else None
        )
        rows[sheet][row].append((col, form, cell.value_type, repr(cell.value)))
    return {sheet: {row: tuple(sorted(line)) for row, line in lines.items()} for sheet, lines in rows.items()}


def reordered_rows(old: dict[str, Cell], new: dict[str, Cell]) -> list[tuple[str, int, int]]:
    """(sheet, first row, last row) for each block of rows that holds the
    same rows before and after in another order, as a sort leaves them.

    The rows that changed are walked in order, keeping a running sum of a
    weight per row content (added for the original, taken away for the edited
    workbook): a block between two equal sums can hold the same rows. Each
    such block is then checked exactly, so weights that happen to add up the
    same never make one. Blocks are as short as they can be, two rows or more,
    each row holding something on both sides."""
    before, after = _row_contents(old), _row_contents(new)
    blocks = []
    weights: dict[tuple, int] = {}

    def weight(line: tuple) -> int:
        if line not in weights:
            weights[line] = ((len(weights) + 1) * 2654435761) & 0xFFFFFFFF
        return weights[line]

    for sheet in sorted(before.keys() & after.keys()):
        was, now = before[sheet], after[sheet]
        changed = [row for row in sorted(was.keys() | now.keys()) if was.get(row, ()) != now.get(row, ())]
        sums = [0]
        for row in changed:
            sums.append((sums[-1] + weight(was.get(row, ())) - weight(now.get(row, ()))) & 0xFFFFFFFF)
        at: dict[int, list[int]] = defaultdict(list)
        for index, total in enumerate(sums):
            at[total].append(index)
        start = 0
        while start < len(changed):
            end = next(
                (
                    end for end in at[sums[start]][bisect_right(at[sums[start]], start):]
                    if end - start >= 2 and _same_rows(changed[start:end], was, now)
                ),
                None,
            )
            if end is None:
                start += 1
                continue
            blocks.append((sheet, changed[start], changed[end - 1]))
            start = end
    return blocks


def _same_rows(rows: list[int], was: dict, now: dict) -> bool:
    """Whether the rows hold the same contents before and after, each row
    holding something on both sides."""
    if not all(was.get(row) and now.get(row) for row in rows):
        return False
    return Counter(was[row] for row in rows) == Counter(now[row] for row in rows)


def _in_blocks(location: str, blocks: list[tuple[str, int, int]]) -> bool:
    sheet, _, ref = location.rpartition("!")
    position = split_cell_id(ref)
    return position is not None and any(
        sheet == on and first <= position[1] <= last for on, first, last in blocks
    )


def _edits(layout: _Layout, candidate: WorkbookSnapshot) -> tuple[list[str], list[str]]:
    """Cells edited directly, and formula cells whose result changed as a result.

    A direct edit is a typed value that changed, a formula that changed, or a
    cell added or removed. A knock-on change is a formula cell whose formula
    is the same but whose result changed. Uses the same comparison as
    :func:`_compare`.
    """
    direct, knock_on = [], []
    for location in _locations(layout, candidate):
        old = layout.cells.get(location, _NO_CELL)
        new = candidate.cells.get(location, _NO_CELL)
        if old.is_formula and new.is_formula:
            expected = old.normalized_formula or old.formula
            actual = new.normalized_formula or new.formula
            if expected != actual:
                direct.append(location)
            elif not _same_value(old, new) and not new.uncalculated:
                knock_on.append(location)
        elif old.is_formula or new.is_formula or not _same_value(old, new):
            direct.append(location)
    return direct, knock_on


def _edit_summary(direct: int, knock_on: int, reordered: int = 0) -> str:
    if reordered:
        moved = f"{_count(reordered, 'row', 'rows')} reordered"
        rest = _edit_summary(direct, knock_on)
        if rest == "No cell contents changed.":
            return f"{moved}; no other cells changed."
        return f"{moved}; {rest[0].lower()}{rest[1:]}"
    if not direct and not knock_on:
        return "No cell contents changed."
    edited = (
        f"{_count(direct, 'cell', 'cells')} edited directly"
        if direct
        else "No cells edited directly"
    )
    if not knock_on:
        return f"{edited}."
    result = "value" if knock_on == 1 else "values"
    return f"{edited}; {knock_on} {result} changed as a result."


def _extended_period(layout: _Layout, candidate: WorkbookSnapshot, location: str) -> str | None:
    """Recognise a one-off final column calculation carried into a longer series."""
    sheet, pos = _position(location)
    if not pos or pos[0] < 3 or location in layout.moved:
        return None
    col, row = pos

    def address(x, y):
        return f"{sheet}!{get_column_letter(x)}{y}"

    def gap(cell):
        return not cell.is_formula and (
            cell.value_type == "empty" or (cell.value_type == "number" and cell.value == 0)
        )

    old, new = layout.cells, candidate.cells
    if not gap(new.get(location, _NO_CELL)):
        return None
    for x in (col - 2, col - 1):
        if not all(gap(grid.get(address(x, row), _NO_CELL)) for grid in (old, new)):
            return None
    # The first later calculation must be new, with the same copy-relative references.
    end = col + 1
    while end <= min(16384, col + 64):
        dest = address(end, row)
        if dest in old:
            return None
        cell = new.get(dest, _NO_CELL)
        if not gap(cell):
            break
        end += 1
    else:
        return None
    if not cell.is_formula:
        return None
    pattern = _form(cell_state(old[location]), location)
    # The calculation must follow its own period. A repeated constant or
    # fixed reference elsewhere is insufficient evidence of a move.
    if not pattern or "C[0]" not in pattern or pattern != _form(cell_state(cell), dest):
        return None
    # Demand an unchanged run of numbered periods followed by newly added columns.
    for y in range(row - 1, max(0, row - 33), -1):
        header = old.get(address(col, y), _NO_CELL)
        if header.is_formula or header.value_type != "number" or not float(header.value).is_integer():
            continue
        # A run of ordinary amounts (100, 101, ...) is not a period header.
        # Accept calendar years or a period count starting at zero or one.
        if not 1900 <= header.value <= 2200:
            start = col - int(header.value) + 1
            if start < 1 or start > col - 1:
                continue
            if start > 1 and old.get(address(start - 1, y), _NO_CELL).value == 0:
                start -= 1
        else:
            start = col - 2
        for x in range(min(start, col - 2), end + 1):
            key = address(x, y)
            period = new.get(key, _NO_CELL)
            if period.is_formula or period.value_type != "number" or period.value != header.value + (x - col):
                break
            if x <= col:
                previous = old.get(key, _NO_CELL)
                if previous.is_formula or not _same_value(previous, period):
                    break
            elif key in old:
                break
        else:
            if end == 16384 or address(end + 1, y) not in new:
                return dest
    return None


def _compare(layout: _Layout, candidate: WorkbookSnapshot) -> list[Finding]:
    findings = list(layout.findings)
    locations = _locations(layout, candidate)
    sheet_formulas: dict = {}
    for location in locations:
        old = layout.cells.get(location, _NO_CELL)
        new = candidate.cells.get(location, _NO_CELL)
        before, after = cell_state(old), cell_state(new)
        where = {"before": before, "after": after, "moved_from": layout.moved.get(location)}
        if old.is_formula:
            if location.endswith(DELETED_SUFFIX):
                # Deleted with its row or column; formulas that used it show
                # #REF! and are reported as new errors.
                findings.append(make_finding("formula_deleted", location, INFO, **where))
                continue
            if not new.is_formula:
                destination = _extended_period(layout, candidate, location)
                if destination:
                    findings.append(
                        make_finding("formula_relocated", location, REVIEW, references=[destination], **where)
                    )
                    continue
                kind = "formula_removed" if new.value_type == "empty" else "formula_replaced"
                moved = _moved_to(layout, location, candidate, sheet_formulas)
                if moved is None:
                    findings.append(make_finding(kind, location, BLOCKING, **where))
                else:
                    # The formula is elsewhere now, adjusted to its place: a
                    # move to look at, not a deletion.
                    findings.append(make_finding(
                        kind, location, REVIEW, detail="moved", references=[moved[0]],
                        header=moved[1], moved_formula=candidate.cells[moved[0]].formula, **where,
                    ))
                continue
            expected = old.normalized_formula or old.formula
            actual = new.normalized_formula or new.formula
            if expected != actual:
                change = _formula_change(layout, location, expected, actual, where, candidate)
                if change is not None:
                    findings.append(change)
                continue
            reordered = _reordered_lookup(layout, location, actual)
            if reordered:
                findings.append(
                    make_finding(
                        "lookup_columns_reordered", location, BLOCKING, range=reordered, **where
                    )
                )
                continue
        elif new.is_formula:
            findings.append(make_finding("formula_added", location, INFO, **where))
            continue
        if (
            not old.is_formula
            and not new.is_formula
            and old.value_type == "number"
            and new.value_type == "text"
            and looks_numeric(new.value)
        ):
            findings.append(make_finding("number_stored_as_text", location, BLOCKING, **where))
            continue
        if not _same_value(old, new) and not new.uncalculated:
            findings.append(make_finding("value_changed", location, INFO, **where))
    findings = _rescaled_inputs(layout, candidate, findings)
    findings = _new_text_numbers(layout, candidate, findings)
    findings.extend(_neighbour_findings(layout, candidate, findings))
    findings.extend(_name_changes(layout, candidate))
    _assign_groups(findings)
    findings.extend(_partially_applied(layout, candidate, findings))
    return findings


# A typed number changed by one of these factors, within half a percent, was
# most likely typed in other units: thousands for units, 25 for 25%.
_SCALES = (("x1000", 1000.0), ("/1000", 0.001), ("x100", 100.0), ("/100", 0.01))
_SCALE_TOLERANCE = 0.005
_MAX_RESCALED = 50  # more than this are looked at as one conversion, for review


def _scale(old: Cell, new: Cell) -> str | None:
    """How a typed number was rescaled: "x1000", "/1000", "x100" (a fraction
    of 1 or less made whole, as 0.25 to 25) or "/100"; None otherwise."""
    if old.is_formula or new.is_formula or old.value_type != "number" or new.value_type != "number":
        return None
    before, after = float(old.value), float(new.value)
    if before == 0 or after == 0:
        return None
    ratio = after / before
    for text, factor in _SCALES:
        if abs(ratio / factor - 1) > _SCALE_TOLERANCE:
            continue
        if factor == 100.0 and abs(before) > 1:
            continue
        if factor == 0.01 and abs(after) > 1:
            continue
        return text
    return None


def _rescaled_inputs(
    layout: _Layout, candidate: WorkbookSnapshot, findings: list[Finding]
) -> list[Finding]:
    """Typed numbers that formulas use, changed by x1000, /1000 (or x100,
    /100 for a rate): blocking, unless the numbers next to them changed by
    the same factor, as when a block is converted on purpose (for a look)."""
    scaled: dict[str, str] = {}
    for finding in findings:
        if finding.kind == "value_changed":
            old = layout.cells.get(finding.location, _NO_CELL)
            new = candidate.cells.get(finding.location, _NO_CELL)
            factor = _scale(old, new)
            if factor is not None:
                scaled[finding.location] = factor
    if not scaled:
        return findings
    many = len(scaled) > _MAX_RESCALED
    out = []
    for finding in findings:
        factor = scaled.get(finding.location) if finding.kind == "value_changed" else None
        if factor is None:
            out.append(finding)
            continue
        sheet, position = _position(finding.location)
        block = many or position is None or any(
            scaled.get(f"{sheet}!{get_column_letter(position[0] + dc)}{position[1] + dr}")
            == factor
            for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if position[0] + dc >= 1 and position[1] + dr >= 1
        )
        if not block and not reached(candidate, candidate, [finding.location], include_unknown=False):
            out.append(finding)  # no formula uses it: not an input
            continue
        out.append(
            make_finding(
                "input_rescaled",
                finding.location,
                REVIEW if block else BLOCKING,
                detail=factor,
                block=block,
                before=finding.before,
                after=finding.after,
                moved_from=finding.moved_from,
            )
        )
    return out


def _identifier(text: str) -> bool:
    """Digits with a leading zero ("00123"): an identifier, not a number."""
    text = text.strip()
    return text.startswith("0") and len(text) > 1 and text[1:2].isdigit()


def _new_text_numbers(
    layout: _Layout, candidate: WorkbookSnapshot, findings: list[Finding]
) -> list[Finding]:
    """Text that reads as a number, typed into an empty cell that formulas
    use, in a column of numbers: SUM and most formulas skip it without an
    error. Blocking, as a number turned into text is (number_stored_as_text)."""
    typed = [
        f.location
        for f in findings
        if f.kind == "value_changed"
        and layout.cells.get(f.location, _NO_CELL).value_type == "empty"
        and not candidate.cells[f.location].is_formula
        and candidate.cells[f.location].value_type == "text"
        and looks_numeric(candidate.cells[f.location].value)
        and not _identifier(str(candidate.cells[f.location].value))
    ]
    if not typed:
        return findings
    # Numbers and numeric texts in each column, as lint's STR002 counts them.
    numbers: dict[tuple[str, int], int] = defaultdict(int)
    texts: dict[tuple[str, int], int] = defaultdict(int)
    for location, cell in candidate.cells.items():
        sheet, position = _position(location)
        if position is None:
            continue
        if cell.value_type == "number":
            numbers[(sheet, position[0])] += 1
        elif (
            not cell.is_formula
            and cell.value_type == "text"
            and looks_numeric(cell.value)
            and not _identifier(str(cell.value))
        ):
            texts[(sheet, position[0])] += 1
    flagged = set()
    for location in typed:
        sheet, position = _position(location)
        column = (sheet, position[0]) if position else None
        if (
            column is not None
            and numbers[column] >= 3
            and numbers[column] >= 2 * texts[column]
            and reached(candidate, candidate, [location], include_unknown=False)
        ):
            flagged.add(location)
    return [
        make_finding(
            "number_stored_as_text",
            f.location,
            BLOCKING,
            before=f.before,
            after=f.after,
            moved_from=f.moved_from,
        )
        if f.kind == "value_changed" and f.location in flagged
        else f
        for f in findings
    ]


_GROUPED_KINDS = {"formula_changed", "formula_added", "reference_repointed", "sign_flipped"}


def _position(location: str) -> tuple[str, tuple[int, int] | None]:
    sheet, _, ref = location.rpartition("!")
    return sheet, split_cell_id(ref)


def _form(state: dict | None, location: str) -> str | None:
    """A cell state's formula in position-independent form, at ``location``."""
    normalized = normalize_formula((state or {}).get("formula"))
    _, position = _position(location)
    if not normalized or position is None:
        return None
    return relative_form(normalized, *position, absolute=True)


def _signature(finding: Finding) -> tuple | None:
    if finding.kind not in _GROUPED_KINDS or finding.severity == BLOCKING:
        return None
    sheet, position = _position(finding.location)
    after = _form(finding.after, finding.location)
    if position is None or after is None:
        return None
    before = _form(finding.before, finding.moved_from or finding.location)
    return (finding.kind, sheet, before, after)


def _components(cells: set, bridges: set) -> list[set]:
    """Side-by-side runs of ``cells``; ``bridges`` join runs without joining them."""
    seen: set = set()
    components = []
    for start in sorted(cells, key=lambda at: (at[1], at[0])):
        if start in seen:
            continue
        seen.add(start)
        stack, members = [start], set()
        while stack:
            col, row = stack.pop()
            if (col, row) in cells:
                members.add((col, row))
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                near = (col + step[0], row + step[1])
                if near not in seen and (near in cells or near in bridges):
                    seen.add(near)
                    stack.append(near)
        components.append(members)
    return components


def _ranges_text(positions) -> str:
    """'C2:D21', or several rectangles: 'C2:C6, C8:C21'."""
    runs: dict[int, list[tuple[int, int]]] = {}
    for col in sorted({col for col, _ in positions}):
        rows = sorted(row for c, row in positions if c == col)
        start = previous = rows[0]
        for row in rows[1:] + [None]:
            if row is not None and row == previous + 1:
                previous = row
                continue
            runs.setdefault(col, []).append((start, previous))
            if row is not None:
                start = previous = row
    rectangles = []  # [first col, last col, first row, last row]
    for col in sorted(runs):
        for span in runs[col]:
            match = next(
                (r for r in rectangles if r[1] == col - 1 and (r[2], r[3]) == span), None
            )
            if match:
                match[1] = col
            else:
                rectangles.append([col, col, *span])
    parts = []
    for first, last, top, bottom in sorted(rectangles, key=lambda r: (r[2], r[0])):
        start, end = f"{get_column_letter(first)}{top}", f"{get_column_letter(last)}{bottom}"
        parts.append(start if start == end else f"{start}:{end}")
    return ", ".join(parts)


def _assign_groups(findings: list[Finding]) -> None:
    """Set ``group`` on findings that changed the same way, side by side."""
    by_signature: dict[tuple, dict[tuple[int, int], Finding]] = {}
    blocking: dict[str, set] = {}
    for finding in findings:
        sheet, position = _position(finding.location)
        if position is None:
            continue
        if finding.severity == BLOCKING:
            blocking.setdefault(sheet, set()).add(position)
            continue
        signature = _signature(finding)
        if signature is not None:
            by_signature.setdefault(signature, {})[position] = finding
    order = {id(finding): index for index, finding in enumerate(findings)}
    groups = []
    for signature, cells in by_signature.items():
        for members in _components(set(cells), blocking.get(signature[1], set())):
            if len(members) > 1:
                group = sorted((cells[at] for at in members), key=lambda f: order[id(f)])
                groups.append((order[id(group[0])], group))
    for number, (_, group) in enumerate(sorted(groups, key=lambda item: item[0]), start=1):
        for finding in group:
            finding.group = f"g{number}"


def _range_change(old: str | None, new: str | None) -> str | None:
    """'range extended L to M' when a formula's only change moves a range's end."""
    if not old or not new:
        return None
    old_tokens, _ = formula_tokens(old)
    new_tokens, _ = formula_tokens(new)
    if old_tokens is None or new_tokens is None or len(old_tokens) != len(new_tokens):
        return None
    changed = [
        (a, b)
        for a, b in zip(old_tokens, new_tokens, strict=True)
        if (a.type, a.subtype, a.value) != (b.type, b.subtype, b.value)
    ]
    if len(changed) != 1 or changed[0][0].subtype != "RANGE" or changed[0][1].subtype != "RANGE":
        return None
    a, b = (split_operand(token.value) for token in changed[0])
    if a is None or b is None or a[0] != b[0]:
        return None
    first, second = range_box(parse_reference(a[1])), range_box(parse_reference(b[1]))
    if first is None or second is None or first[:2] != second[:2]:
        return None
    if first[3] == second[3] and second[2] > first[2]:
        return f"range extended {get_column_letter(first[2])} to {get_column_letter(second[2])}"
    if first[2] == second[2] and second[3] > first[3]:
        return f"range extended {first[3]} to {second[3]}"
    return None


def _group_members(findings: list[Finding], kinds=_GROUPED_KINDS) -> dict[str, list[Finding]]:
    """Each group's findings, top-left first (row, then column)."""
    members: dict[str, list[Finding]] = {}
    for finding in findings:
        if finding.group and finding.kind in kinds:
            members.setdefault(finding.group, []).append(finding)
    for group in members.values():
        group.sort(key=lambda f: (_position(f.location)[1][1], _position(f.location)[1][0]))
    return members


def groups_of(findings: list[Finding]) -> list[FindingGroup]:
    """The groups that ``findings`` were assigned to, in order."""
    members = _group_members(findings)
    groups = []
    for group_id, group in members.items():
        first = group[0]
        sheet, _ = _position(first.location)
        positions = [_position(f.location)[1] for f in group]
        location = f"{sheet}!{_ranges_text(positions)}"
        before = normalize_formula((first.before or {}).get("formula"))
        after = normalize_formula((first.after or {}).get("formula"))
        change = _range_change(before, after) if first.kind == "formula_changed" else None
        title, explanation, next_step = describe(
            "same_change",
            location,
            {
                "kind": first.kind,
                "count": len(group),
                "change": change,
                "example": first.location,
                "before": first.before,
                "after": first.after,
            },
        )
        groups.append(
            FindingGroup(
                id=group_id,
                kind=first.kind,
                severity=first.severity,
                location=location,
                count=len(group),
                locations=[f.location for f in group],
                change=change,
                title=title,
                explanation=explanation,
                next_step=next_step,
            )
        )
    return groups


def _follows(cells: dict, at: tuple[int, int], pattern: str | None) -> bool:
    cell = cells.get(at)
    return cell is not None and relative_form(cell.normalized_formula, *at, absolute=True) == pattern


def _partially_applied(
    layout: _Layout, candidate: WorkbookSnapshot, findings: list[Finding]
) -> list[Finding]:
    """Blocks of formulas where only some cells got a change the rest share.

    A roll-forward applied to rows 2 to 11 of a block that ran to row 21
    leaves rows 12 to 21 on last month's formula, with nothing else to show
    it. The block is the original's cells next to the changed ones that had
    the same formula pattern; those still on it didn't get the change.
    """
    original = formula_grid(layout.cells)
    current = formula_grid(candidate.cells)
    added = []
    for group in _group_members(findings, {"formula_changed"}).values():
        first = group[0]
        sheet, _ = _position(first.location)
        pattern = _form(first.before, first.moved_from or first.location)
        changed = {_position(f.location)[1] for f in group}
        grid, now = original.get(sheet, {}), current.get(sheet, {})
        block, stack = set(changed), list(changed)
        while stack:
            col, row = stack.pop()
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                near = (col + step[0], row + step[1])
                if near not in block and _follows(grid, near, pattern):
                    block.add(near)
                    stack.append(near)
        unchanged = sorted(
            (at for at in block - changed if _follows(now, at, pattern)),
            key=lambda at: (at[1], at[0]),
        )
        if not unchanged:
            continue
        added.append(
            make_finding(
                "partially_applied",
                f"{sheet}!{_ranges_text(unchanged)}",
                REVIEW,
                before=first.before,
                after=first.after,
                range=_ranges_text(changed),
                count=len(changed),
                unchanged=len(unchanged),
                example=first.location,
            )
        )
    return added


# Each axis is (step back, step ahead) as (column, row) offsets: along the
# row (left, right), then along the column (up, down).
_AXES = (((-1, 0), (1, 0)), ((0, -1), (0, 1)))


def formula_grid(cells: dict[str, Cell]) -> dict[str, dict[tuple[int, int], Cell]]:
    """Formula cells by sheet and (column, row)."""
    grid: dict[str, dict[tuple[int, int], Cell]] = {}
    for location, cell in cells.items():
        sheet, _, ref = location.rpartition("!")
        position = split_cell_id(ref)
        if cell.normalized_formula and position:
            grid.setdefault(sheet, {})[position] = cell
    return grid


@text_cache
def _boxes(formula: str) -> tuple:
    """(sheet or None, range box, box with a lone cell as a one-cell range)
    for each reference in the formula, worked out once per formula text."""
    out = []
    for operand in range_operands(formula):
        split = split_operand(operand)
        if split is None:
            continue
        parsed = parse_reference(split[1])
        out.append((split[0], range_box(parsed), range_box(parsed * 2 if parsed and len(parsed) == 1 else parsed)))
    return tuple(out)


def _inside(box, position: tuple[int, int]) -> bool:
    return bool(box) and box[0] <= position[0] <= box[2] and box[1] <= position[1] <= box[3]


def _covers(formula: str, sheet: str, position: tuple[int, int]) -> bool:
    """Whether a range in the formula includes the cell at ``position``."""
    return any(
        on in (None, sheet.upper()) and _inside(box, position) for on, box, _ in _boxes(formula)
    )


def _reads(formula: str, sheet: str, position: tuple[int, int]) -> bool:
    """Whether the formula reads the cell at ``position``, alone or in a range."""
    return any(
        on in (None, sheet.upper()) and _inside(box, position) for on, _, box in _boxes(formula)
    )


_LONE_SUM = re.compile(r"SUM\(([^(),]+)\)")


def _adds_up_line_before(formula: str, sheet: str, position: tuple[int, int], back: tuple[int, int]) -> bool:
    """Whether the formula is a SUM of one range of two or more cells on the
    cell's own line (its column for ``back`` up, its row for ``back`` left),
    wholly before it: =SUM(D2:D5) in D11, a subtotal of the rows above. Not a
    formula that only uses such a sum (=M28-SUM(M14:M21))."""
    if not _LONE_SUM.fullmatch(_plain_spelling(formula).upper()):
        return False
    axis = 0 if back[0] else 1
    other = 1 - axis
    for on, box, _ in _boxes(formula):
        if on not in (None, sheet.upper()) or not box:
            continue
        first, last = box[:2], box[2:]
        if (
            first[other] == last[other] == position[other]
            and first[axis] < last[axis] < position[axis]
        ):
            return True
    return False


def _neighbour_patterns(
    grid, sheet: str, position: tuple[int, int], formula: str, forms: dict | None = None
) -> list:
    """(pattern, neighbour positions) for each axis whose neighbours agree.

    Along each axis the neighbours are up to two formula cells on each side,
    stopping at the first cell that isn't a formula, so separate blocks
    aren't compared. They agree when the two before, the two after, or the
    nearest before and after share a position-independent form, and no other
    pairing gives a different one. An axis is skipped where the cell starts
    the block (the first cell of a series uses the base input, not the cell
    before it), where its own range includes the cell before it (a total or
    subtotal), where it adds up a range of the line before it and the cells
    after it don't carry on the pattern before it (a subtotal under its block,
    as =SUM(D2:D5) below a column of =B*C: not a row formula gone wrong), or
    where it reads every neighbour that sets the pattern (a variance or total
    of them, as =C5-B5 beside two totals).
    """
    col, row = position
    found = []
    for back, ahead in _AXES:
        def line(step):
            cells = []
            for distance in (1, 2):
                at = (col + step[0] * distance, row + step[1] * distance)
                if at not in grid:
                    break
                cells.append((at, form_at(grid, at, forms)))
            return cells

        before, after = line(back), line(ahead)
        if not before or _covers(formula, sheet, before[0][0]):
            continue
        if _adds_up_line_before(formula, sheet, position, back) and not (
            after and after[0][1] == before[0][1]
        ):
            continue
        patterns: dict[str, list] = {}
        for pair in (before[:2], after[:2], before[:1] + after[:1]):
            if len(pair) == 2 and pair[0][1] == pair[1][1]:
                patterns.setdefault(pair[0][1], []).extend(at for at, _ in pair)
        if len(patterns) == 1:
            ((pattern, positions),) = patterns.items()
            positions = sorted(set(positions), key=lambda at: (at[1], at[0]))
            if len(positions) > 1 and all(_reads(formula, sheet, at) for at in positions):
                continue
            found.append((pattern, positions))
    return found


def form_at(grid, at: tuple[int, int], forms: dict | None) -> str:
    """The position-independent form of the formula at ``at``, cached in ``forms``."""
    if forms is not None and at in forms:
        return forms[at]
    form = relative_form(grid[at].normalized_formula, *at, absolute=True)
    if forms is not None:
        forms[at] = form
    return form


def _plain_spelling(norm_formula: str) -> str:
    """``+(A1*2)`` -> ``A1*2``: drop leading + signs and parentheses that
    wrap the whole formula, outside text and quoted sheet names."""
    text = norm_formula or ""
    while True:
        if text.startswith("+"):
            text = text[1:]
            continue
        if text.startswith("(") and _closing(text) == len(text) - 1:
            text = text[1:-1]
            continue
        return text


def _closing(text: str) -> int:
    """Where the parenthesis that opens ``text`` closes, or -1."""
    depth, quote = 0, None
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def same_pattern_inputs(expected: str, actual: str, sheet: str, cells) -> bool:
    """Compare translated formulas at this cell, without changing fill semantics."""
    def spelling(token):
        if token.type == "OPERAND" and token.subtype == "RANGE":
            part = split_operand(token.value)
            if part and part[0] in (None, sheet.upper()) and parse_reference(part[1]):
                return ("local", part[1].replace("$", "").upper())
        return token.type, token.subtype, token.value

    left, wrapped = formula_tokens(expected)
    right, other_wrapped = formula_tokens(actual)
    if not left or not right or wrapped != other_wrapped:
        return False
    if list(map(spelling, left)) == list(map(spelling, right)):
        return True
    return not wrapped and same_addition(left, right, sheet, cells)


def inconsistency(
    grid, sheet: str, position: tuple[int, int], cell: Cell, forms: dict | None = None
):
    """The first axis pattern the cell doesn't follow, if it follows none.

    ``forms`` caches each position's form across calls on the same grid.
    """
    found = _neighbour_patterns(grid, sheet, position, cell.normalized_formula, forms)
    own = (
        form_at(grid, position, forms)
        if grid.get(position) is cell
        else relative_form(cell.normalized_formula, *position, absolute=True)
    )
    # Patterns come from the neighbours as written; the cell follows one even
    # when spelled differently (=+A1 or =(A1) where the neighbours have =A1).
    if not found or any(_plain_spelling(pattern) == _plain_spelling(own) for pattern, _ in found):
        return None
    return found[0]


def cells_text(positions: list[tuple[int, int]]) -> str:
    """'F3:G3' for a contiguous line of cells, else 'G3, I3'."""
    ids = [f"{get_column_letter(col)}{row}" for col, row in positions]
    cols = {col for col, _ in positions}
    rows = {row for _, row in positions}
    if len(positions) > 1 and (
        (len(rows) == 1 and max(cols) - min(cols) == len(positions) - 1)
        or (len(cols) == 1 and max(rows) - min(rows) == len(positions) - 1)
    ):
        return f"{ids[0]}:{ids[-1]}"
    return ", ".join(ids)


def _neighbour_findings(
    layout: _Layout, candidate: WorkbookSnapshot, findings: list[Finding]
) -> list[Finding]:
    """New and changed formulas that break the pattern of their neighbours.

    A DCF given a new column whose revenue cell reads =G3*(1+0.08) where
    every cell to its left reads =F3*(1+Inputs!$B$3) passes every other
    check: the cell is new. Only formulas added or changed by the edit are
    checked, and a cell that already broke its neighbours' pattern in the
    original isn't reported again.
    """
    grid = formula_grid(candidate.cells)
    original = formula_grid(layout.cells)
    added = []
    for finding in findings:
        if finding.kind not in {"formula_added", "formula_changed"}:
            continue
        sheet, _, ref = finding.location.rpartition("!")
        position = split_cell_id(ref)
        cell = candidate.cells[finding.location]
        if position is None or not cell.normalized_formula:
            continue
        mismatch = inconsistency(grid.get(sheet, {}), sheet, position, cell)
        if mismatch is None:
            continue
        old = layout.cells.get(finding.location)
        if old is not None and old.normalized_formula and inconsistency(
            original.get(sheet, {}), sheet, position, old
        ):
            continue  # Already out of line in the original.
        _, neighbours = mismatch
        nearest = min(
            neighbours, key=lambda at: abs(at[0] - position[0]) + abs(at[1] - position[1])
        )
        source = candidate.cells[f"{sheet}!{get_column_letter(nearest[0])}{nearest[1]}"]
        expected = translate(source.formula, f"{get_column_letter(nearest[0])}{nearest[1]}", ref)
        if expected is None:
            continue
        if same_pattern_inputs(normalize_formula(expected), cell.normalized_formula, sheet, candidate.cells):
            continue
        dropped, numbers = replaced_references(
            normalize_formula(expected), cell.normalized_formula
        )
        added.append(
            make_finding(
                "inconsistent_with_neighbours",
                finding.location,
                BLOCKING if dropped else REVIEW,
                before=finding.before,
                after=finding.after,
                moved_from=finding.moved_from,
                expected=expected,
                range=cells_text(neighbours),
                references=as_written(dropped, expected) if dropped else None,
                constants=numbers or None,
            )
        )
    return added


def _name_target(info: dict, key: str = "") -> tuple:
    boxes = name_boxes(info)
    if boxes is not None:
        # Sheet names are the same in any case, as Excel treats them; the
        # boxes are canonical, so the same cells give the same boxes.
        folded = canonical_boxes([(sheet.upper(), *rest) for sheet, *rest in boxes])
        return ("cells", tuple(area_text(box) for box in folded))
    return (info.get("status"), _definition(info.get("refers_to"), key))


def _definition(text: str | None, key: str) -> str | None:
    """A name's definition as written, compared without case and, for a name
    that belongs to a sheet, without that sheet's own prefix: other spreadsheet
    apps rewrite ``$AJ$1`` as ``$aj$1`` and ``RollLiquids`` as
    ``RHO_DRIFT!RollLiquids`` when they save."""
    if not text:
        return text
    normalized = normalize_formula("=" + text) or text.upper()
    sheet, bang, _ = key.rpartition("!")
    if bang:
        quoted = sheet.replace("'", "''")
        for prefix in (f"{sheet}!", f"'{quoted}'!"):
            normalized = normalized.removeprefix(prefix.upper())
    return normalized


def _moved_box(box: Box, layout: _Layout) -> Box | None:
    """Where an area of the original is in the edited workbook, moved, grown
    or shrunk as Excel moves a name's range when lines are inserted or
    deleted; None if all its cells were deleted."""
    sheet, c1, r1, c2, r2 = box
    sheet = layout.renames.get(sheet, sheet)
    alignment = layout.alignments.get(sheet.upper())
    if alignment is None:
        return sheet, c1, r1, c2, r2
    cols = alignment.cols.map_span(c1, c2)
    rows = alignment.rows.map_span(r1, r2)
    if cols is None or rows is None:
        return None
    return sheet, cols[0], rows[0], cols[1], rows[1]


def _name_text(info: dict) -> str:
    if info.get("status") == "single":
        return place(info["location"])
    if info.get("status") == "range":
        boxes = name_boxes(info) or []
        sheets = {box[0] for box in boxes}
        if len(sheets) == 1:
            first = f"{get_column_letter(min(b[1] for b in boxes))}{min(b[2] for b in boxes)}"
            last = f"{get_column_letter(max(b[3] for b in boxes))}{max(b[4] for b in boxes)}"
            return f"cells {first}:{last} on the {sheets.pop()} sheet"
        return ", ".join(sorted(info["areas"]))
    return str(info.get("refers_to", ""))


def _name_uses(name: str, candidate: WorkbookSnapshot) -> int:
    """Formulas whose text refers to the name (workbook or sheet scope)."""
    target = name.rpartition("!")[2].upper()
    uses = 0
    for cell in candidate.cells.values():
        if not cell.normalized_formula:
            continue
        tokens, _ = formula_tokens(cell.normalized_formula)
        for token in tokens or []:
            if token.type == "OPERAND" and token.subtype == "RANGE":
                split = split_operand(token.value)
                if split is not None and split[1].upper() == target:
                    uses += 1
                    break
    return uses


def _name_changes(layout: _Layout, candidate: WorkbookSnapshot) -> list[Finding]:
    """Defined names pointed at different cells, deleted or added.

    Formulas that use a name keep their text when the name is pointed
    elsewhere or deleted, so nothing else in the comparison shows the change.
    Names are compared after accounting for moved cells and renamed sheets,
    as Excel adjusts them: a name that follows its cells there is unchanged.
    """
    current = {key.upper(): key for key in candidate.defined_names}
    matched: set[str] = set()
    findings = []
    for key, old in layout.names.items():
        sheet, bang, name = key.rpartition("!")
        renamed = f"{layout.renames.get(sheet, sheet)}!{name}" if bang else key
        new_key = current.get(renamed.upper())
        if new_key is None:
            uses = _name_uses(renamed, candidate)
            findings.append(
                make_finding(
                    "name_removed",
                    renamed,
                    BLOCKING if uses else INFO,
                    before={"refers_to": _name_text(old)},
                    count=uses,
                )
            )
            continue
        matched.add(new_key)
        new = candidate.defined_names[new_key]
        expected = old
        boxes = name_boxes(old)
        if boxes is not None:
            moved = [_moved_box(box, layout) for box in boxes]
            if None in moved:
                continue  # Deleted cells: formulas using it show #REF!.
            expected = describe_boxes(moved)  # type: ignore[arg-type]
        if _name_target(expected, new_key) == _name_target(new, new_key):
            continue
        findings.append(
            make_finding(
                "name_redirected",
                new_key,
                BLOCKING,
                before={"refers_to": _name_text(expected)},
                after={"refers_to": _name_text(new)},
                count=_name_uses(new_key, candidate),
            )
        )
    for key, new in candidate.defined_names.items():
        if key not in matched:
            findings.append(
                make_finding("name_added", key, INFO, after={"refers_to": _name_text(new)})
            )
    return findings


def as_written(references: list[str], formula: str | None) -> list[str]:
    """Upper-case references as the original formula writes them, where it does."""
    tokens, _ = formula_tokens(formula.removeprefix("=")) if formula else (None, False)
    written = {
        token.value.upper(): token.value
        for token in tokens or []
        if token.type == "OPERAND" and token.subtype == "RANGE"
    }
    return [written.get(reference, reference) for reference in references]


def _positive_integer(text: str) -> int | None:
    return int(text) if text.isdigit() and int(text) > 0 else None


def _reordered_lookup(layout: _Layout, location: str, formula: str) -> str | None:
    """The table, as written, of a lookup in the formula that reads columns
    by position (VLOOKUP's key and returned columns, INDEX's column) where
    the columns inside the table were reordered: the formula is what Excel
    keeps after such a move (the range covers the same cells), but the
    columns at those positions now hold other data. None if there is none.

    VLOOKUP(B1,Rates!$A$2:$B$7,2) after Rates' two columns trade places
    looks up the rates and returns the thresholds.
    """
    if not layout.alignments:
        return None
    own = location.rpartition("!")[0].upper()
    for name, arguments in function_calls(formula) or []:
        if name == "VLOOKUP" and len(arguments) >= 3:
            table, index = arguments[1], _positive_integer(arguments[2])
            offsets = None if index is None else {0, index - 1}
        elif name == "INDEX" and len(arguments) >= 3 and arguments[2]:
            table, index = arguments[0], _positive_integer(arguments[2])
            offsets = None if index is None else {index - 1}
        else:
            continue
        split = split_operand(table)
        if split is None:
            continue
        alignment = layout.alignments.get(split[0] or own)
        box = range_box(parse_reference(split[1]))
        if alignment is None or box is None or alignment.cols.is_identity:
            continue
        came_from = {new: old for old, new in alignment.cols.mapping.items()}
        olds = [came_from.get(col) for col in range(box[0], box[2] + 1)]
        if None in olds or olds == sorted(olds):
            continue  # inserted or deleted columns, or none moved past another
        first = min(olds)
        positions = range(len(olds)) if offsets is None else sorted(offsets)
        if any(p < len(olds) and olds[p] != first + p for p in positions):
            return table
    return None


def _formula_change(
    layout: _Layout,
    location: str,
    expected: str,
    actual: str,
    where: dict,
    candidate: WorkbookSnapshot,
) -> Finding | None:
    if actual == layout.original.get(location):
        # The formula text is exactly what it was, but the cells it referred
        # to moved: whatever edited the file moved cells without adjusting
        # formulas, so it now calculates from different cells. Unless the
        # cells it reads are still the lines it read (the move was worked out
        # wrongly), or it is a new line's formula next to the one that moved.
        labelled = _same_labelled_cells(layout, location, candidate)
        if labelled == "same" or _new_line_formula(layout, location, candidate):
            return None
        uncertain = {"detail": "uncertain"} if labelled == "labels" else {}
        return make_finding(
            "references_not_updated",
            location,
            REVIEW if uncertain else BLOCKING,
            expected=layout.adjusted[location],
            **uncertain,
            **where,
        )
    hidden = hidden_errors(expected, actual)
    if hidden:
        return make_finding(
            "error_hidden",
            location,
            BLOCKING,
            constants=[fallback for _, fallback in hidden],
            hidden=hidden,
            **where,
        )
    lookups = approximate_lookups(expected, actual)
    if lookups:
        return make_finding("lookup_made_approximate", location, BLOCKING, lookups=lookups, **where)
    constants = added_constants(expected, actual)
    if constants:
        return make_finding("constant_added", location, BLOCKING, constants=constants, **where)
    limits = added_limits(expected, actual)
    if limits:
        return make_finding(
            "limit_added",
            location,
            BLOCKING,
            constants=[number for _, number in limits],
            limits=limits,
            **where,
        )
    dropped, numbers = replaced_references(expected, actual)
    if dropped:
        return make_finding(
            "reference_replaced",
            location,
            BLOCKING,
            references=as_written(dropped, where["before"].get("formula")),
            constants=numbers,
            **where,
        )
    narrowed = narrowed_ranges(expected, actual)
    if narrowed:
        (old_range, new_range), *_ = narrowed
        return make_finding(
            "range_narrowed",
            location,
            BLOCKING,
            range=old_range,
            narrowed_to=new_range,
            **where,
        )
    keys = retyped_lookup_keys(expected, actual)
    label = _row_label(candidate.cells, location) if keys else None
    if label is not None:
        # The row is labelled with what it looked up; now it looks up something else.
        for function, old_key, new_key in keys:
            if old_key.casefold() == label.casefold() != new_key.casefold():
                return make_finding(
                    "lookup_key_changed",
                    location,
                    BLOCKING,
                    function=function,
                    constants=[new_key],
                    header=label,
                    **where,
                )
    swapped = _swapped_terms_finding(layout, candidate, location, expected, actual, where)
    if swapped is not None:
        return swapped
    return make_finding("formula_changed", location, REVIEW, **where)


_MAX_SWAP_CELLS = 10_000  # larger ranges aren't looked into
_LABEL_LENGTH = 40
# Labels compared to tell lines apart (never shown) may be longer.
_COMPARED_LABEL_LENGTH = 200


def _operand_cells(operand: str, own_sheet: str, sheets: dict[str, str]) -> list[str] | None:
    """The cells a reference covers, as "Sheet!A1"; None for names, whole
    rows or columns, other workbooks and ranges too large to look into."""
    split = split_operand(operand)
    if split is None:
        return None
    sheet = sheets.get(split[0]) if split[0] is not None else own_sheet
    parsed = parse_reference(split[1])
    if sheet is None or parsed is None or parsed[0][0] != "cell":
        return None
    box = range_box(parsed) if len(parsed) == 2 else range_box(parsed * 2)
    if box is None or (box[2] - box[0] + 1) * (box[3] - box[1] + 1) > _MAX_SWAP_CELLS:
        return None
    return [
        f"{sheet}!{get_column_letter(col)}{row}"
        for row in range(box[1], box[3] + 1)
        for col in range(box[0], box[2] + 1)
    ]


def _filled(cell: Cell | None) -> bool:
    return cell is not None and cell.value_type != "empty"


def _row_label(cells: dict[str, Cell], location: str, limit: int = _LABEL_LENGTH) -> str | None:
    """The text a cell is labelled with: the first filled cell to its left,
    when that is short text (``Tax rate`` for the rate in B3), of at most
    ``limit`` characters."""
    sheet, position = _position(location)
    if position is None:
        return None
    col, row = position
    for left in range(col - 1, 0, -1):
        cell = cells.get(f"{sheet}!{get_column_letter(left)}{row}")
        if not _filled(cell):
            continue
        text = str(cell.value).strip() if cell.value_type == "text" else ""
        return text if text and len(text) <= limit else None
    return None


def _same_contents(old: Cell | None, new: Cell | None) -> bool:
    """Whether two cells hold the same formula, or the same typed value."""
    if old is None or new is None or old.is_formula != new.is_formula:
        return False
    if old.is_formula:
        return old.normalized_formula == new.normalized_formula
    return _same_value(old, new)


def _same_labelled_cells(layout: _Layout, location: str, candidate: WorkbookSnapshot) -> str | None:
    """For a formula whose text is unchanged though the cells it read
    seem to have moved: whether each cell it reads, where the move changes
    it, still has the row label it had at the same address. "same" when they
    also hold what they held (the formula still reads the same lines, and
    the move was worked out wrongly, as when two tables side by side got a
    line at different rows), "labels" when only the labels match, None when
    that can't be told or a label differs. Only rows count: columns that
    moved, names, and references to other workbooks give None.

    Labels only tell lines apart when the cell read and the cell Excel would
    have moved the reference to have different labels now: among loans all
    labelled Active, or Totals every few rows, they say nothing, whatever the
    cells hold, so that gives None too (unless Excel would have written
    #REF!, which leaves no second cell)."""
    sheet = location.rpartition("!")[0]
    sheets = {name.upper(): name for name in candidate.sheets}
    verdict, changed = "same", False
    for operand in range_operands(layout.original.get(location, "")):
        moved = translate_formula(operand, sheet, layout.alignments)
        if moved == operand:
            continue
        changed = True
        split = split_operand(operand)
        alignment = None if split is None else layout.alignments.get((split[0] or sheet).upper())
        if alignment is None or not alignment.cols.is_identity:
            return None
        cells = _operand_cells(operand, sheet, sheets)
        if not cells:
            return None
        for cell in cells:
            then = _row_label(layout.old_cells, cell, _COMPARED_LABEL_LENGTH)
            now = _row_label(candidate.cells, cell, _COMPARED_LABEL_LENGTH)
            if then is None or now is None or then.casefold() != now.casefold():
                return None
            target = alignment.map_cell(*split_cell_id(cell.rpartition("!")[2]))
            if target is not None:
                there = _row_label(candidate.cells, f"{cell.rpartition('!')[0]}!{get_column_letter(target[0])}{target[1]}",
                                   _COMPARED_LABEL_LENGTH)
                if there is not None and there.casefold() == now.casefold():
                    return None
            if not _same_contents(layout.old_cells.get(cell), candidate.cells.get(cell)):
                verdict = "labels"
    return verdict if changed else None


def _new_line_formula(layout: _Layout, location: str, candidate: WorkbookSnapshot) -> bool:
    """Whether a formula whose text is unchanged, though the cells it read
    moved, is the formula of a newly inserted line rather than a stale one:
    the cell next to it, on a row the alignment counts as inserted, holds the
    formula Excel would have written here, and this one follows the pattern
    of the formulas just above and below it. A cost line inserted with its
    assumption label: the new label reads as the old one did."""
    sheet, position = _position(location)
    alignment = layout.alignments.get(sheet.upper())
    old = layout.cells.get(location)
    new = candidate.cells.get(location)
    if alignment is None or position is None or old is None or new is None:
        return False
    col, row = position
    letter = get_column_letter(col)
    beside = [
        (r, cell) for r in (row - 1, row + 1)
        if (cell := candidate.cells.get(f"{sheet}!{letter}{r}")) is not None and cell.is_formula
    ]
    if not any(
        cell.normalized_formula == old.normalized_formula and _new_line(alignment.rows, r)
        for r, cell in beside
    ):
        return False
    form = relative_form(new.normalized_formula or "", col, row)
    if any(relative_form(cell.normalized_formula or "", col, r) != form for r, cell in beside):
        return False
    # A formula with a label of its own must read cells with that label:
    # Amortization reading the row that now holds Integration is stale.
    label = _row_label(candidate.cells, location, _COMPARED_LABEL_LENGTH)
    if label is not None:
        sheets = {name.upper(): name for name in candidate.sheets}
        for operand in range_operands(new.normalized_formula or ""):
            for cell in _operand_cells(operand, sheet, sheets) or [None]:
                read = None if cell is None else _row_label(candidate.cells, cell, _COMPARED_LABEL_LENGTH)
                if read is None or read.casefold() != label.casefold():
                    return False
    return True


def _new_line(axis, index: int) -> bool:
    """Whether no line of the original went to this one: inserted, or added
    after the original's last line."""
    if index in axis.inserted:
        return True
    if not axis.mapping:
        return index > axis.old_count
    last_new = axis.mapping[axis.last_old]
    return index > last_new and index - last_new + axis.last_old > axis.old_count


def _sheet_formulas(candidate: WorkbookSnapshot, sheet: str, by: str, cache: dict) -> dict:
    """The edited workbook's formulas on one sheet, worked out once per sheet:
    by their form as copied and row (``by="row"``), or form and row label,
    folded (``by="label"``), each to a list of locations."""
    if (by, sheet) not in cache:
        found: dict[tuple, list[str]] = defaultdict(list)
        for location, cell in candidate.cells.items():
            if not cell.is_formula or location.rpartition("!")[0] != sheet:
                continue
            position = split_cell_id(location.rpartition("!")[2])
            if position is None:
                continue
            form = relative_form(cell.normalized_formula or "", *position, absolute=True)
            if by == "row":
                found[form, position[1]].append(location)
            else:
                label = _row_label(candidate.cells, location)
                if label is not None:
                    found[form, label.casefold()].append(location)
        cache[by, sheet] = found
    return cache[by, sheet]


def _zero_or_empty(cell: Cell | None) -> bool:
    return cell is None or not cell.is_formula and (
        cell.value_type == "empty" or cell.value_type == "number" and cell.value == 0
    )


def _moved_to(
    layout: _Layout, location: str, candidate: WorkbookSnapshot, cache: dict
) -> tuple[str, str | None] | None:
    """Where a formula that was replaced or deleted went, when it moved: the
    cell and the label they share, or None.

    - The same label and the same formula, as copied, elsewhere on the sheet,
      where the label isn't on the old row any more: a block rebuilt lower.
    - The same formula, as copied, further along the same row in a column
      added since the original, with the old cell and the cells between now
      0 or empty like the one before it: a sale moved to a new last year.

    Only a cell that doesn't hold that formula in the original counts, and
    only one: with several, the move can't be told."""
    old, new = layout.cells.get(location), candidate.cells.get(location)
    sheet, position = _position(location)
    if old is None or position is None or not old.normalized_formula:
        return None
    col, row = position
    form = relative_form(old.normalized_formula, col, row, absolute=True)

    def copies(by: str, key, keep=lambda at: True) -> list[str]:
        return [
            at for at in _sheet_formulas(candidate, sheet, by, cache).get((form, key), ())
            if at != location and keep(at)
            and not _same_contents(layout.cells.get(at), candidate.cells[at])
        ]

    label = _row_label(layout.cells, location)
    now = _row_label(candidate.cells, location)
    if label is not None and (now is None or now.casefold() != label.casefold()):
        found = copies("label", label.casefold())
        if len(found) == 1:
            return found[0], label
    if col == 1 or not _zero_or_empty(new) or not _zero_or_empty(
        candidate.cells.get(f"{sheet}!{get_column_letter(col - 1)}{row}")
    ):
        return None
    alignment = layout.alignments.get(sheet.upper())
    if ("last column", sheet) not in cache:
        cache["last column", sheet] = max(
            (p[0] for at in layout.old_cells if at.rpartition("!")[0] == sheet
             and (p := split_cell_id(at.rpartition("!")[2])) is not None),
            default=0,
        )
    last = cache["last column", sheet]
    added = set(alignment.cols.inserted) if alignment is not None else set()

    def further(at: str) -> bool:
        c = split_cell_id(at.rpartition("!")[2])[0]
        return c > col and (c > last or c in added) and all(
            _zero_or_empty(candidate.cells.get(f"{sheet}!{get_column_letter(between)}{row}"))
            for between in range(col + 1, c)
        )

    found = copies("row", row, further)
    return (found[0], None) if len(found) == 1 else None


def _swapped_terms_finding(
    layout: _Layout,
    candidate: WorkbookSnapshot,
    location: str,
    expected: str,
    actual: str,
    where: dict,
) -> Finding | None:
    """A formula edited only by pointing references at other cells or by
    flipping signs. A reference that now reads only empty cells, where it read
    a value, fails; pointing it at other filled cells or flipping a sign is
    for a look, as fixing a wrong reference or sign looks the same."""
    terms = swapped_terms(expected, actual)
    if terms is None:
        return None
    swaps, flips = terms
    sheets = {sheet.upper(): sheet for sheet in candidate.sheets}
    own_sheet = location.rpartition("!")[0]
    empty: list[tuple[str, str, list[str]]] = []
    repointed: list[tuple[str, str, list[str], list[str]]] = []
    for old_ref, new_ref in dict.fromkeys(swaps):
        old_cells = _operand_cells(old_ref, own_sheet, sheets)
        new_cells = _operand_cells(new_ref, own_sheet, sheets)
        if old_cells is None or new_cells is None:
            return None
        if not set(old_cells).isdisjoint(new_cells):
            continue  # only its $ signs changed, or a range grew, shrank or shifted
        if any(_filled(layout.cells.get(c)) for c in old_cells) and not any(
            _filled(candidate.cells.get(c)) for c in new_cells
        ):
            empty.append((old_ref, new_ref, old_cells))
        else:
            repointed.append((old_ref, new_ref, old_cells, new_cells))
    before_formula = where["before"].get("formula")
    after_formula = where["after"].get("formula")
    if empty:
        values = []
        for _, _, old_cells in empty:
            filled = [layout.cells[c] for c in old_cells if _filled(layout.cells.get(c))]
            values.append(cell_state(filled[0]) if len(old_cells) == 1 else None)
        return make_finding(
            "reads_empty_cells",
            location,
            BLOCKING,
            references=as_written([new for _, new, _ in empty], after_formula),
            instead_of=as_written([old for old, _, _ in empty], before_formula),
            previous_values=values,
            **where,
        )
    if repointed:
        return make_finding(
            "reference_repointed",
            location,
            REVIEW,
            references=as_written([new for _, new, _, _ in repointed], after_formula),
            instead_of=as_written([old for old, _, _, _ in repointed], before_formula),
            labels=[
                _row_label(candidate.cells, new_cells[0]) if len(new_cells) == 1 else None
                for _, _, _, new_cells in repointed
            ],
            previous_labels=[
                _row_label(layout.cells, old_cells[0]) if len(old_cells) == 1 else None
                for _, _, old_cells, _ in repointed
            ],
            **where,
        )
    if flips:
        return make_finding(
            "sign_flipped",
            location,
            REVIEW,
            references=as_written([term for term, _ in flips], after_formula),
            detail=flips[0][1],
            **where,
        )
    return None


_FORMULA_INPUT_KINDS = {
    "references_not_updated",
    "lookup_columns_reordered",
    "constant_added",
    "limit_added",
    "reference_replaced",
    "range_narrowed",
    "reads_empty_cells",
    "lookup_key_changed",
}


def _alters_inputs(finding: Finding) -> bool:
    return finding.severity == BLOCKING and (
        finding.kind in _FORMULA_INPUT_KINDS
        or finding.kind in {"name_redirected", "name_removed", "inconsistent_with_neighbours"}
    )


def compare(baseline: WorkbookSnapshot, candidate: WorkbookSnapshot) -> list[Finding]:
    """Cell-by-cell changes from ``baseline`` to ``candidate``.

    Accounts for inserted and deleted rows and columns. This is the part of
    :func:`audit` that the history-keeping engine uses; it applies its own
    error, rule and outcome logic around it.
    """
    baseline, _ = calculate_missing(baseline)
    candidate, _ = calculate_missing(candidate)
    return _compare(_layout(baseline, candidate), candidate)


def _errors(layout: _Layout | None, candidate: WorkbookSnapshot) -> list[Finding]:
    findings = []
    for location, cell in candidate.cells.items():
        if cell.value_type != "error":
            continue
        old = layout.cells.get(location) if layout else None
        # A cell that already showed an error isn't a new one, even if the
        # error changed (as #VALUE! to #NAME? in an app without an add-in).
        existing = old is not None and old.value_type == "error"
        findings.append(
            make_finding(
                "existing_error" if existing else "new_error",
                location,
                INFO if existing else BLOCKING,
                before=cell_state(old) if old else None,
                after=cell_state(cell),
            )
        )
    return findings


def _missing_sheets(
    layout: _Layout | None, baseline: WorkbookSnapshot | None, candidate: WorkbookSnapshot
) -> list[Finding]:
    """Formulas that refer to a worksheet the workbook doesn't have.

    One finding per formula and missing sheet. It is ``existing_missing_sheet``
    when the original's formula at that place already referred to that
    sheet and the original didn't have it either.
    """
    present = {name.lower() for name in candidate.sheets}
    # The original's sheets, by their name in the original (lower case), and
    # the new name of each that was renamed.
    original = {name.lower() for name in baseline.sheets} if baseline is not None else set()
    renamed = {old.lower(): new for old, new in (layout.renames if layout else {}).items()}
    findings = []
    for location, cell in candidate.cells.items():
        if not cell.formula:
            continue
        missing = [name for name in sheet_references(cell.formula) if name.lower() not in present]
        if not missing:
            continue
        old = layout.cells.get(location) if layout else None
        # Normalized formulas have no "=" and use the edited sheet names.
        old_formula = f"={old.normalized_formula}" if old and old.normalized_formula else None
        old_sheets = {name.lower() for name in sheet_references(old_formula)}
        for name in missing:
            key = name.lower()
            existing = key in old_sheets and key not in original
            findings.append(
                make_finding(
                    "existing_missing_sheet" if existing else "missing_sheet",
                    location,
                    INFO if existing else BLOCKING,
                    after=cell_state(cell),
                    sheet=name,
                    renamed_to=renamed.get(key),
                    deleted=key in original and key not in renamed,
                )
            )
    return findings


def _double_counts(layout: _Layout | None, candidate: WorkbookSnapshot) -> list[Finding]:
    """Totals that add up a subtotal and the cells it already adds up.

    ``subtotal_counted_twice`` (blocking) for each total and subtotal the
    edit brought together; ``existing_subtotal_counted_twice`` when the
    original's formula at that place already counted the same subtotal twice.
    ``cell_counted_twice`` (blocking) for a sum that only adds and that the
    edit made add some cells twice (lint's ERR002 warning, caused by the edit);
    one the original already had is left to lint.
    """
    formulas = {location: cell.formula for location, cell in candidate.cells.items() if cell.formula}
    current = double_counted(formulas, candidate.cells)
    original = (
        {
            location: f"={cell.normalized_formula}"
            for location, cell in layout.cells.items()
            if cell.is_formula and cell.normalized_formula
        }
        if layout
        else {}
    )
    earlier = double_counted(original, layout.cells) if layout and current else {}
    findings = []
    for location, pairs in current.items():
        before = {pair[1] for pair in earlier.get(location, [])}
        new = [pair for pair in pairs if pair[1] not in before]
        old = [pair for pair in pairs if pair[1] in before]
        for kind, severity, items in (
            ("subtotal_counted_twice", BLOCKING, new),
            ("existing_subtotal_counted_twice", INFO, old),
        ):
            if not items:
                continue
            data = double_count_data(items, formulas)
            if severity == BLOCKING and data.get("detail") == "single_input":
                severity = REVIEW
            findings.append(
                make_finding(
                    kind,
                    location,
                    severity,
                    after=cell_state(candidate.cells[location]),
                    range=items[0][0],
                    **data,
                )
            )
    twice_now = added_twice(formulas, set(current))
    if not twice_now:
        return findings
    twice_before = added_twice(original, set(double_counted(original, layout.cells))) if layout else {}
    sheets = {name.upper(): name for name in candidate.sheets}
    for location, (subtotal, twice) in twice_now.items():
        if not any(holds_a_number(candidate.cells, sheets.get(sheet), box) for sheet, box, _ in twice):
            continue
        before = {text for _, _, text in twice_before.get(location, (None, []))[1]}
        if all(text in before for _, _, text in twice):
            continue  # the original already added these cells twice
        findings.append(
            make_finding(
                "cell_counted_twice",
                location,
                BLOCKING,
                after=cell_state(candidate.cells[location]),
                subtotal_locations=[subtotal] if subtotal else None,
                references=[text for _, _, text in twice],
            )
        )
    return findings


# attestory.core.lint rules the audit runs too: those its own checks don't
# already cover (errors, subtotals and neighbour patterns are checked above).
# Not STR002, off by default: an edit that turns a number into text is the
# audit's own number_stored_as_text check.
AUDIT_LINT_RULES = ("ERR001", "ERR005")
_ALREADY_THERE = " The original workbook already had this."


def _lint_findings(
    layout: _Layout | None, candidate: WorkbookSnapshot, reported: list[Finding]
) -> list[Finding]:
    """Lint findings on the edited workbook, as part of the audit.

    A finding the original (as aligned with the edit) didn't have keeps its
    severity; one it had, no worse, becomes information, so mistakes made
    before the edit never fail it (see _already_there). Without an original, every finding is new, as for
    subtotals counted twice. Cells the audit already reported as numbers
    replaced by text aren't listed again.
    """
    from attestory.core.lint import lint

    as_text = {f.location for f in reported if f.kind == "number_stored_as_text"}
    found = []
    for finding in lint(candidate, select=list(AUDIT_LINT_RULES)).findings:
        if finding.kind == "numbers_stored_as_text" and as_text & set(finding.locations or []):
            kept = [location for location in finding.locations if location not in as_text]
            if not kept:
                continue
            code, finding = finding.code, make_finding(
                "numbers_stored_as_text", kept[0], finding.severity,
                after=cell_state(candidate.cells[kept[0]]), locations=kept,
            )
            finding.code = code
        found.append(finding)
    if layout is None or not found:
        return found
    aligned = {
        location: replace(cell, formula=f"={cell.normalized_formula}")
        if cell.is_formula and cell.normalized_formula
        else cell
        for location, cell in layout.cells.items()
        if not location.endswith(DELETED_SUFFIX)
    }
    earlier: dict[tuple[str, str], list[Finding]] = {}
    for f in lint(replace(candidate, cells=aligned), select=list(AUDIT_LINT_RULES)).findings:
        for location in f.locations or [f.location]:
            earlier.setdefault((f.code, location), []).append(f)
    for finding in found:
        if _already_there(finding, earlier):
            finding.severity = INFO
            finding.explanation += _ALREADY_THERE
    return found


_RANK = {INFO: 0, REVIEW: 1, BLOCKING: 2}


def _already_there(finding: Finding, earlier: dict) -> bool:
    """Whether the original (as aligned with the edit) had this finding: the
    same rule at each of its places, at the same severity or higher, showing
    nothing it didn't (see Evidence). A finding that became more severe, is in
    a new place (a copy of the formula the edit added) or shows something new
    (keys further out of order, ranges further apart) is the edit's.

    A cell can have several findings of one rule (two tables looked up, two
    offsets): each is compared with each of the original's there, and one of
    them must cover it."""
    evidence = getattr(finding, "evidence", None)

    def covers(before: Finding) -> bool:
        return _RANK[finding.severity] <= _RANK[before.severity] and (
            evidence is None or evidence.within(getattr(before, "evidence", None))
        )

    return all(
        any(covers(before) for before in earlier.get((finding.code, location), []))
        for location in finding.locations or [finding.location]
    )


def missing_sheets(
    baseline: WorkbookSnapshot | None, candidate: WorkbookSnapshot
) -> list[Finding]:
    """Formulas in ``candidate`` that refer to a worksheet it doesn't have.

    ``missing_sheet`` findings are blocking; ``existing_missing_sheet`` ones
    were already in ``baseline``. Used by :func:`audit` and the engine.
    """
    layout = _layout(baseline, candidate) if baseline is not None else None
    return _missing_sheets(layout, baseline, candidate)


def _applies(entry: dict, artifact: str | None) -> bool:
    target = entry.get("file")
    if target is None or artifact is None:
        return True
    target = str(target).replace("\\", "/").removeprefix("./")
    artifact = artifact.replace("\\", "/")
    return target == artifact or (
        "/" not in target and artifact.rsplit("/", 1)[-1] == target
    )


def _rules(
    rules: dict, candidate: WorkbookSnapshot, artifact: str | None
) -> tuple[list[Check], list[Finding]]:
    checks: list[Check] = []
    findings: list[Finding] = []

    def result(label: str, location: str, status: str, reason: str = "") -> None:
        checks.append(Check(id="rule", label=label, status=status, detail=reason))
        if status == "failed":
            findings.append(
                make_finding(
                    "rule_failed", location, BLOCKING, rule_label=label, reason=reason
                )
            )
        elif status == "incomplete":
            findings.append(
                make_finding(
                    "rule_not_checked",
                    location,
                    BLOCKING,
                    rule_label=label,
                    reason=reason,
                )
            )

    def locate(reference: object) -> tuple[str | None, Cell | None, str | None]:
        if not isinstance(reference, str) or not reference.strip():
            return None, None, "The rule has no cell or name."
        location, problem = resolve(
            reference, candidate.sheets, candidate.defined_names
        )
        if problem:
            return None, None, problem
        return location, candidate.cells.get(location, _NO_CELL), None

    for entry in rules.get("must_be_formula") or []:
        entry = entry if isinstance(entry, dict) else {"location": entry}
        if not _applies(entry, artifact):
            continue
        reference = entry.get("location")
        label = f"{reference} must stay a formula"
        location, cell, problem = locate(reference)
        if problem:
            result(label, str(reference), "incomplete", problem)
        elif not cell.is_formula:
            result(label, location, "failed", "the cell no longer contains a formula.")
        else:
            result(label, location, "passed")

    for entry in rules.get("assertions") or rules.get("numeric_assertions") or []:
        if not isinstance(entry, dict):
            result(
                "Assertion", "rules", "incomplete", "Each assertion must be a mapping."
            )
            continue
        if not _applies(entry, artifact):
            continue
        reference = entry.get("location")
        label = entry.get("description") or f"{reference} must meet its limits"
        location, cell, problem = locate(reference)
        if problem:
            result(label, str(reference), "incomplete", problem)
            continue
        if cell.uncalculated:
            result(
                label, location, "incomplete", "the formula has no calculated result."
            )
            continue
        if cell.is_formula and location in candidate.external_references:
            result(
                label, location, "incomplete", "the value comes from another workbook."
            )
            continue
        if cell.value_type != "number":
            result(
                label,
                location,
                "failed",
                f"the cell holds {cell.value_type if cell.value_type != 'empty' else 'nothing'}, "
                "not a number.",
            )
            continue
        value = float(cell.value)
        problems = []
        if "min_value" in entry and value < float(entry["min_value"]):
            problems.append(f"{value:,} is below the minimum {entry['min_value']:,}")
        if "max_value" in entry and value > float(entry["max_value"]):
            problems.append(f"{value:,} is above the maximum {entry['max_value']:,}")
        if "equals" in entry:
            tolerance = float(entry.get("tolerance", 0))
            if not math.isclose(
                value,
                float(entry["equals"]),
                rel_tol=1e-12,
                abs_tol=max(tolerance, 1e-9),
            ):
                problems.append(f"{value:,} doesn't equal {entry['equals']:,}")
        result(label, location, "failed" if problems else "passed", "; ".join(problems))

    if rules.get("cross_file_checks"):
        checks.append(
            Check(
                id="cross_file_checks",
                label="Cross-file checks",
                status="incomplete",
                detail="Checks across several files aren't run when auditing one workbook.",
            )
        )
        findings.append(
            make_finding(
                "rule_not_checked",
                "rules",
                BLOCKING,
                rule_label="Cross-file checks",
                reason="checks across several files aren't run when auditing one workbook.",
            )
        )
    return checks, findings


def audit(
    baseline: WorkbookSnapshot | None,
    candidate: WorkbookSnapshot,
    rules: dict | None = None,
    *,
    artifact: str | None = None,
    change_list: dict | None = None,
) -> AuditReport:
    """Audit ``candidate`` against ``baseline`` (the workbook before the edit).

    ``rules`` is the parsed rules mapping (as in .attestory/rules.yaml).
    ``artifact`` is the workbook's name or path, used to apply rules that
    have a ``file`` key. ``change_list`` is a change list given outside the
    workbook (the YAML form in docs/CHANGE_LIST.md); without it, the
    workbook's own change list sheet is read.
    """
    findings: list[Finding] = []
    checks: list[Check] = []
    requests = _RequestState.read(baseline, candidate, change_list)
    # Files saved by scripts carry no formula results; fill in the ones that
    # can be calculated, in both workbooks so they compare like for like.
    if baseline is not None:
        baseline, _ = calculate_missing(baseline)
    candidate, calculated = calculate_missing(candidate)

    if baseline is None:
        checks.append(
            Check(
                "baseline",
                "Original available for comparison",
                "incomplete",
                detail="No original workbook was provided.",
            )
        )
        checks.append(
            Check(
                "formulas_kept",
                "No formulas replaced or deleted",
                "incomplete",
                detail="Needs the original workbook.",
            )
        )
        findings.append(make_finding("no_baseline", "workbook", BLOCKING))
        layout = None
        sorted_blocks = []
    else:
        checks.append(Check("baseline", "Original available for comparison", "passed"))
        layout = _layout(baseline, candidate)
        # Rows a sort reordered hold what they held, each row unchanged: one
        # finding for the block, not each moved cell as an edit.
        sorted_blocks = reordered_rows(layout.cells, candidate.cells)
        comparison = [
            f for f in _compare(layout, candidate)
            if not requests.on_list(f.location) and not _in_blocks(f.location, sorted_blocks)
        ] + [
            make_finding("rows_reordered", f"{sheet}!{first}:{last}", INFO)
            for sheet, first, last in sorted_blocks
        ]
        broken = [
            f for f in comparison
            if f.kind in {"formula_replaced", "formula_removed"} and f.severity == BLOCKING
        ]
        checks.append(
            Check(
                "formulas_kept",
                "No formulas replaced or deleted",
                "failed" if broken else "passed",
                detail=f"{_count(len(broken), 'formula was', 'formulas were')} replaced or deleted."
                if broken
                else "",
            )
        )
        retyped = [f for f in comparison if f.kind == "number_stored_as_text"]
        checks.append(
            Check(
                "numbers_kept",
                "No numbers turned into text",
                "failed" if retyped else "passed",
                detail=(
                    f"{len(retyped)} {'number was' if len(retyped) == 1 else 'numbers were'}"
                    " replaced by text."
                    if retyped
                    else ""
                ),
            )
        )
        rescaled = [
            f for f in comparison if f.kind == "input_rescaled" and f.severity == BLOCKING
        ]
        checks.append(
            Check(
                "units_kept",
                "Typed numbers keep their units",
                "failed" if rescaled else "passed",
                detail=(
                    f"{_count(len(rescaled), 'typed number was', 'typed numbers were')} "
                    "scaled by 1,000 or 100."
                    if rescaled
                    else ""
                ),
            )
        )
        altered = [f for f in comparison if _alters_inputs(f)]
        checks.append(
            Check(
                "formula_inputs_kept",
                "Formulas still use the cells they did",
                "failed" if altered else "passed",
                detail=(
                    f"{_count(len(altered), 'change makes', 'changes make')} formulas "
                    "calculate from different cells or typed values."
                    if altered
                    else ""
                ),
            )
        )
        missed = [f for f in comparison if f.kind == "total_misses_inserted"]
        checks.append(
            Check(
                "totals_include_new_lines",
                "Totals include the lines inserted into them",
                "failed" if missed else "passed",
                detail=(
                    f"{_count(len(missed), 'total leaves', 'totals leave')} out lines "
                    "inserted between its range and itself."
                    if missed
                    else ""
                ),
            )
        )
        masked = [f for f in comparison if f.kind in {"error_hidden", "lookup_made_approximate"}]
        checks.append(
            Check(
                "errors_and_lookups_kept",
                "Errors aren't hidden and lookups stay exact",
                "failed" if masked else "passed",
                detail=(
                    f"{_count(len(masked), 'formula hides', 'formulas hide')} errors or "
                    "match lookups approximately."
                    if masked
                    else ""
                ),
            )
        )
        findings.extend(comparison)
        all_edits = _edits(layout, candidate)
        # An uncalculated formula the edit can't reach gives the result it
        # gave before, so it can't hold a new error.
        reachable = reached(baseline, candidate, all_edits[0] + all_edits[1])
        direct, knock_on = (
            [
                location for location in edits
                if not requests.on_list(location) and not _in_blocks(location, sorted_blocks)
            ]
            for edits in all_edits
        )
        request_outcome = requests.evaluate(candidate, direct)
        _mark_requested(comparison, request_outcome[2])
        groups = groups_of(comparison)
    if baseline is None:
        groups = []
        reachable = None
        direct, knock_on = [], []
        request_outcome = requests.evaluate(candidate, None)

    errors = _errors(layout, candidate)
    findings.extend(errors)
    new_errors = [f for f in errors if f.kind == "new_error"]
    uncalculated, untouched = [], []
    for key, cell in candidate.cells.items():
        if cell.uncalculated:
            if reachable is None or key in reachable:
                uncalculated.append(key)
            else:
                untouched.append(key)
    if new_errors:
        status, detail = (
            "failed",
            f"{_count(len(new_errors), 'new error', 'new errors')}.",
        )
    elif uncalculated:
        status, detail = (
            "incomplete",
            f"{_count(len(uncalculated), 'formula has', 'formulas have')} no result.",
        )
    else:
        status, detail = "passed", ""
    checks.append(Check("no_new_errors", "No new Excel errors", status, detail=detail))
    dangling = _missing_sheets(layout, baseline, candidate)
    findings.extend(dangling)
    broken_references = {f.location for f in dangling if f.kind == "missing_sheet"}
    checks.append(
        Check(
            "sheets_exist",
            "Formulas refer to sheets that exist",
            "failed" if broken_references else "passed",
            detail=(
                f"{_count(len(broken_references), 'formula refers', 'formulas refer')} "
                "to a sheet that doesn't exist."
                if broken_references
                else ""
            ),
        )
    )
    doubled = _double_counts(layout, candidate)
    findings.extend(doubled)
    counted_twice = [f for f in doubled if f.kind == "subtotal_counted_twice" and f.severity == BLOCKING]
    cells_twice = [f for f in doubled if f.kind == "cell_counted_twice"]
    parts = []
    if counted_twice:
        parts.append(
            f"{_count(len(counted_twice), 'total adds', 'totals add')} up a subtotal "
            "and the cells it already adds up."
        )
    if cells_twice:
        parts.append(f"{_count(len(cells_twice), 'sum adds', 'sums add')} some cells twice.")
    checks.append(
        Check(
            "totals_count_once",
            "Totals don't count subtotals twice",
            "failed" if parts else "passed",
            detail=" ".join(parts),
        )
    )
    mistakes = _lint_findings(layout, candidate, findings)
    findings.extend(mistakes)
    new_mistakes = [f for f in mistakes if f.severity == BLOCKING]
    checks.append(
        Check(
            "no_new_formula_mistakes",
            "No new formula mistakes (ranges that don't line up, lookups on unsorted data)",
            "failed" if new_mistakes else "passed",
            detail=(
                f"{_count(len(new_mistakes), 'formula has', 'formulas have')} a mistake the "
                "original didn't."
                if new_mistakes
                else ""
            ),
        )
    )
    stale = stale_results(candidate)
    checks.append(
        Check(
            "results_current",
            "Check for stale results in supported simple formulas",
            "failed" if stale else "passed",
            detail=(
                f"{_count(len(stale), 'formula has', 'formulas have')} an out-of-date "
                "saved result."
                if stale
                else ""
            ),
        )
    )
    for item in stale:
        findings.append(
            make_finding(
                "result_out_of_date",
                item["location"],
                BLOCKING,
                after={"formula": item["formula"], "value": item["saved"], "value_type": "number"},
                calculated=item["calculated"],
            )
        )
    if uncalculated:
        findings.append(
            make_finding(
                "not_calculated",
                uncalculated[0],
                BLOCKING,
                count=len(uncalculated),
                locations=uncalculated,
            )
        )
    if untouched:
        findings.append(
            make_finding(
                "not_calculated_untouched",
                untouched[0],
                INFO,
                count=len(untouched),
                locations=untouched,
            )
        )

    rule_checks, rule_findings = _rules(rules or {}, candidate, artifact)
    checks.extend(rule_checks)
    findings.extend(rule_findings)

    request_checks, request_findings, change_list_report = request_outcome
    checks.extend(request_checks)
    findings.extend(request_findings)

    required = [check for check in checks if check.required]
    if any(check.status == "failed" for check in required):
        outcome = "FAIL"
    elif any(check.status == "incomplete" for check in required):
        outcome = "INCOMPLETE"
    else:
        outcome = "PASS"

    not_inspected = list(candidate.uninspected)
    if any(cell.formula for cell in candidate.cells.values()):
        not_inspected.append(CALCULATION_LIMIT)
    if candidate.external_references:
        count = len(candidate.external_references)
        not_inspected.append(
            "values that come from other workbooks "
            f"({_count(count, 'reference', 'references')})"
        )
    not_inspected.append(
        "whether formulas are financially correct; only the checks listed ran"
    )

    return AuditReport(
        outcome=outcome,
        headline=_headline(outcome, checks, findings),
        baseline_sha256=baseline.sha256 if baseline else None,
        candidate_sha256=candidate.sha256,
        findings=sorted(
            findings, key=lambda f: {BLOCKING: 0, REVIEW: 1, INFO: 2}[f.severity]
        ),
        checks=checks,
        not_inspected=not_inspected,
        groups=groups,
        direct_edits=direct,
        knock_on_changes=knock_on,
        edit_summary=(
            _edit_summary(len(direct), len(knock_on), sum(last - first + 1 for _, first, last in sorted_blocks))
            if baseline else ""
        ),
        change_list=change_list_report,
        calculated_results=calculated,
    )


@dataclass
class _RequestState:
    """The change lists of both workbooks (docs/CHANGE_LIST.md)."""

    current: changelist.ChangeList | None
    previous: changelist.ChangeList | None
    source: str  # workbook or provided
    error: str | None
    sheets: set[str]  # upper case: the change list sheets, never compared

    @classmethod
    def read(
        cls,
        baseline: WorkbookSnapshot | None,
        candidate: WorkbookSnapshot,
        provided: dict | None,
    ) -> _RequestState:
        sheets = {
            sheet.upper()
            for snapshot in (baseline, candidate)
            if snapshot is not None
            for sheet, _ in changelist.marked_sheets(snapshot)
        }
        previous = None
        if baseline is not None:
            try:
                previous = changelist.read_change_list(baseline)
            except changelist.ChangeListError:
                previous = None
        if provided is not None:
            # A list given outside the workbook is all new requests; raises
            # ChangeListError for the caller to report.
            current = changelist.change_list_from_mapping(provided)
            return cls(current, None, "provided", None, sheets)
        try:
            current, error = changelist.read_change_list(candidate), None
        except changelist.ChangeListError as exc:
            current, error = None, str(exc)
        return cls(current, previous, "workbook", error, sheets)

    def on_list(self, location: str) -> bool:
        sheet, bang, _ = location.rpartition("!")
        return bool(bang) and sheet.upper() in self.sheets

    def evaluate(
        self, candidate: WorkbookSnapshot, direct: list[str] | None
    ) -> tuple[list[Check], list[Finding], dict | None]:
        if self.error is not None:
            finding = make_finding(
                "change_list_unreadable", "change list", REVIEW, reason=self.error
            )
            report = {"source": self.source, "status": "unreadable", "reason": self.error}
            return [], [finding], report
        if self.current is None:
            if self.previous is None:
                return [], [], None
            count = len(self.previous.requests)
            finding = make_finding(
                "change_list_removed",
                self.previous.sheet or "change list",
                REVIEW,
                count=count,
            )
            report = {
                "source": self.source,
                "status": "removed",
                "sheet": self.previous.sheet,
                "reason": finding.explanation,
            }
            return [], [finding], report
        if direct is None:
            report = {
                "source": self.source,
                "status": "found",
                "sheet": self.current.sheet,
                "reason": "No original was provided, so the requests weren't checked.",
                "requests": [],
                "unrequested": [],
                "summary": "",
            }
            return [], [], report

        results = changelist.evaluate(self.current, self.previous, candidate, direct)
        entries, unrequested = results["requests"], results["unrequested"]
        findings = []
        for entry in entries:
            if entry["result"] == "done_wrong":
                failed = next(c for c in entry["checks"] if c["result"] == "failed")
                findings.append(
                    make_finding(
                        "request_done_wrong",
                        failed["cell"],
                        BLOCKING,
                        request=entry["id"],
                        request_text=entry["request"],
                        reason=failed["detail"],
                    )
                )
            elif entry["result"] == "not_done":
                findings.append(
                    make_finding(
                        "request_not_done",
                        ", ".join(entry["covers"]) or "change list",
                        REVIEW,
                        request=entry["id"],
                        request_text=entry["request"],
                        note=entry["note"],
                    )
                )
        if unrequested:
            findings.append(
                make_finding(
                    "edit_not_requested",
                    unrequested[0],
                    REVIEW,
                    count=len(unrequested),
                    locations=unrequested,
                )
            )
        checks = []
        current = [entry for entry in entries if entry["current"]]
        if current:
            wrong = sum(entry["result"] == "done_wrong" for entry in current)
            checks.append(
                Check(
                    "requests",
                    "Requested changes done as asked",
                    "failed" if wrong else "passed",
                    detail=(
                        f"{_count(wrong, 'request was', 'requests were')} done wrong."
                        if wrong
                        else ""
                    ),
                )
            )
        report = {
            "source": self.source,
            "status": "found",
            "sheet": self.current.sheet,
            "reason": "",
            "requests": entries,
            "unrequested": unrequested,
            "summary": changelist.summary(entries, unrequested),
        }
        return checks, findings, report


def _mark_requested(comparison: list[Finding], change_list: dict | None) -> None:
    """Formula changes a request asked for, and whose checks pass, are information.

    A group of identical changes is marked only when every cell in it was
    asked for, so a group never mixes severities.
    """
    if not change_list or change_list.get("status") != "found":
        return
    requested = {
        location: entry["id"]
        for entry in change_list.get("requests", [])
        if entry.get("result") == "done"
        for location in entry["edited"]
    }
    candidates: dict[object, list[Finding]] = {}
    for finding in comparison:
        if finding.kind == "formula_changed" and finding.severity == REVIEW:
            candidates.setdefault(finding.group or id(finding), []).append(finding)
    for members in candidates.values():
        if not all(f.location in requested for f in members):
            continue
        for finding in members:
            request = requested[finding.location]
            finding.severity = INFO
            finding.request = request
            finding.explanation += (
                f" Request {request} in the change list asked for this change, and "
                "its check passes."
            )


_REQUEST_KINDS = {
    "request_done_wrong",
    "request_not_done",
    "edit_not_requested",
    "change_list_removed",
    "change_list_unreadable",
}


_INCOMPLETE_REASONS = {
    "baseline": "the original workbook wasn't provided, so changes couldn't be compared",
    "no_new_errors": (
        "some formulas have no calculated results; open and save the file in Excel, "
        "then check again"
    ),
    "rule": "a rule couldn't be checked",
    "cross_file_checks": "checks across several files can't run on one workbook",
}


def _headline(outcome: str, checks: list[Check], findings: list[Finding]) -> str:
    if outcome == "FAIL":
        problems = sum(
            f.severity == BLOCKING
            and f.kind not in {"not_calculated", "rule_not_checked", "no_baseline"}
            for f in findings
        )
        if problems == 1:
            return "1 problem found. Review it before sharing this workbook."
        return f"{problems} problems found. Review them before sharing this workbook."
    if outcome == "INCOMPLETE":
        reasons = []
        for check in checks:
            reason = _INCOMPLETE_REASONS.get(check.id)
            if (
                reason
                and check.required
                and check.status == "incomplete"
                and reason not in reasons
            ):
                reasons.append(reason)
        return "Not fully checked: " + "; ".join(reasons) + "."
    reviews = [f for f in findings if f.severity == REVIEW]
    # A group of identical changes counts once.
    items = len({f.group or id(f) for f in reviews})
    if any(f.kind in _REQUEST_KINDS for f in reviews):
        return (
            f"No finding reached the failure threshold; {_count(items, 'item needs', 'items need')} a look "
            "before you share this workbook; warnings or advisories may still appear."
        )
    if items:
        cells = f" in {len(reviews)} cells" if len(reviews) != items else ""
        if items == 1:
            return (
                f"No finding reached the failure threshold; 1 formula change{cells} needs a look "
                "before you share this workbook; warnings or advisories may still appear."
            )
        return (
            f"No finding reached the failure threshold; {items} formula changes{cells} need a look "
            "before you share this workbook; warnings or advisories may still appear."
        )
    return "No finding reached the failure threshold; warnings or advisories may still appear."
