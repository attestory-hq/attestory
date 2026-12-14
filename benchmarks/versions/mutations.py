"""Controlled mutations: from a base workbook, a baseline and a candidate with
known ground truth.

Each mutation finds its own sites in any workbook (generated, from the
labelled corpus, or a real one run privately), so nothing is tied to one
layout. It returns None when the workbook has no site for it.

Ground truth (``truth``):
- "regression": the candidate computes something wrong that the baseline
  didn't. A sound check should fail it.
- "warning": a latent issue, not a wrong result (an approximate lookup range
  that now includes its heading). A sound check should flag it, not fail it.
- "legitimate": a control. The candidate is a correct edit; it should pass.
- "unverifiable": the candidate saves no formula results, so nothing can be
  confirmed; the right answer is INCOMPLETE.

``documented`` is what Attestory's documentation says compare does with it,
kept apart from the ground truth: a regression the docs say is only a review
finding still counts as missed.
"""

from __future__ import annotations

import io
import itertools
import random
import re
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import column_index_from_string, get_column_letter

from . import refs, stable

_COLUMN_RANGE = re.compile(r"(\$?)([A-Z]{1,3})(\$?)([0-9]+):(\$?)([A-Z]{1,3})(\$?)([0-9]+)")


@dataclass
class Pair:
    baseline: bytes
    candidate: bytes
    affected: set[str]  # "Sheet!B3": cells the mutation is about
    recalculate_candidate: bool = True
    note: str = ""
    # (baseline cell, candidate cell) of formulas whose result the mutation
    # should change. When given, the pair is a regression only if, once both
    # sides are recalculated, at least one of them did change: a script that
    # moves cells nothing reads, or swaps equal values, breaks nothing.
    check: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Mutation:
    name: str
    category: str
    truth: str  # regression, warning, legitimate, unverifiable
    documented: str  # fail, review, pass, incomplete, unknown
    description: str
    apply: object = field(repr=False)


# ------------------------------------------------------------------ helpers


class Book:
    """A workbook loaded twice: formulas, and saved values (data_only)."""

    def __init__(self, data: bytes):
        self.data = data
        self.wb = openpyxl.load_workbook(io.BytesIO(data))
        self.values = openpyxl.load_workbook(io.BytesIO(data), data_only=True)

    def formulas(self):
        for ws in self.wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if cell.data_type == "f" and isinstance(cell.value, str):
                        yield ws, cell

    def value(self, ws, coordinate):
        return self.values[ws.title][coordinate].value

    def save(self) -> bytes:
        return stable.save(self.wb)


def _loc(ws, cell) -> str:
    return f"{ws.title}!{cell.coordinate}"


def _pick(rng: random.Random, items):
    items = list(items)
    return rng.choice(items) if items else None


def _sum_ranges(formula: str):
    """(match, start row, end row, column) of SUM(...) column ranges."""
    for m in re.finditer(r"SUM\((\$?[A-Z]{1,3}\$?[0-9]+:\$?[A-Z]{1,3}\$?[0-9]+)\)", formula):
        r = _COLUMN_RANGE.fullmatch(m.group(1))
        if r and r.group(2) == r.group(6):
            yield m, int(r.group(4)), int(r.group(8)), r.group(2)


def _approximate_lookups(book: Book):
    """(ws, cell, table sheet, first row, last row, first column, last column)
    of approximate VLOOKUPs (no 4th argument, or TRUE/1)."""
    for ws, cell in book.formulas():
        m = re.search(r"VLOOKUP\(([^,]+),((?:'[^']+'|[A-Za-z0-9_]+)!)?(\$?[A-Z]{1,3}\$?[0-9]+:\$?[A-Z]{1,3}\$?[0-9]+),([^,)]+)(?:,(TRUE|1))?\)", cell.value)
        if not m:
            continue
        sheet = refs.split_sheet(m.group(2) + "X1")[0] if m.group(2) else ws.title
        r = _COLUMN_RANGE.fullmatch(m.group(3))
        if r and sheet in book.wb.sheetnames:
            yield ws, cell, m, sheet, int(r.group(4)), int(r.group(8)), r.group(2), r.group(6)


def _adjusted(book: Book, change) -> None:
    """Rewrite every formula, and every defined name, with ``change(formula,
    own sheet)``, as Excel updates both."""
    for ws, cell in list(book.formulas()):
        cell.value = change(cell.value, ws.title)
    for name in book.wb.defined_names.values():
        if name.attr_text:
            name.attr_text = change("=" + name.attr_text, "")[1:]
    for ws in book.wb.worksheets:
        for name in ws.defined_names.values():
            if name.attr_text:
                name.attr_text = change("=" + name.attr_text, ws.title)


_BOX = re.compile(r"\$?([A-Z]{1,3})\$?([0-9]+)(?::\$?([A-Z]{1,3})\$?([0-9]+))?")


def _boxes(book: Book):
    """(formula's sheet, formula cell, referenced sheet, (c1, r1, c2, r2)) of
    every cell or range a formula reads (whole columns and rows left out)."""
    for ws, cell in book.formulas():
        for _, sheet, ref in refs.ranges(cell.value):
            m = _BOX.fullmatch(ref.replace("$", "")) or _BOX.fullmatch(ref)
            if not m:
                continue
            c1, r1 = column_index_from_string(m.group(1)), int(m.group(2))
            c2, r2 = (column_index_from_string(m.group(3)), int(m.group(4))) if m.group(3) else (c1, r1)
            yield ws, cell, sheet or ws.title, (c1, r1, c2, r2)


def _moved_row(ws, cell, sheet, at, count) -> str:
    """A formula cell's address after rows moved on ``sheet`` from ``at``."""
    row = cell.row + count if ws.title == sheet and cell.row >= at else cell.row
    return f"{ws.title}!{cell.column_letter}{row}"


# ------------------------------------------------------------------ regressions


def formula_to_constant(base: bytes, rng):
    book = Book(base)
    site = _pick(rng, ((ws, c) for ws, c in book.formulas() if isinstance(book.value(ws, c.coordinate), (int, float))))
    if not site:
        return None
    ws, cell = site
    cell.value = book.value(ws, cell.coordinate)
    return Pair(base, book.save(), {_loc(ws, cell)})


def formula_to_blank(base: bytes, rng):
    book = Book(base)
    site = _pick(rng, book.formulas())
    if not site:
        return None
    ws, cell = site
    cell.value = None
    return Pair(base, book.save(), {_loc(ws, cell)})


def formula_to_text(base: bytes, rng):
    book = Book(base)
    site = _pick(rng, book.formulas())
    if not site:
        return None
    ws, cell = site
    text = cell.value
    cell.value = text
    cell.data_type = "s"
    return Pair(base, book.save(), {_loc(ws, cell)})


def range_narrowed(base: bytes, rng):
    book = Book(base)
    sites = [(ws, c, m, s, e) for ws, c in book.formulas() for m, s, e, _ in _sum_ranges(c.value) if e - s >= 2]
    site = _pick(rng, sites)
    if not site:
        return None
    ws, cell, m, _start, end = site
    old = m.group(1)
    cell.value = cell.value.replace(old, re.sub(r"([0-9]+)$", str(end - 1), old), 1)
    return Pair(base, book.save(), {_loc(ws, cell)})


def range_extended_incorrectly(base: bytes, rng):
    """A SUM's range extended down over a blank row to an unrelated typed
    number below the block."""
    book = Book(base)
    sites = []
    for ws, cell in book.formulas():
        for m, start, end, col in _sum_ranges(cell.value):
            for extra in range(2, 5):
                row = end + extra
                target = ws[f"{col}{row}"]
                own = cell.column_letter == col and start <= cell.row <= row
                if ws[f"{col}{end + 1}"].value is None and isinstance(target.value, (int, float)) and not own:
                    sites.append((ws, cell, m, row))
                    break
    site = _pick(rng, sites)
    if not site:
        return None
    ws, cell, m, row = site
    old = m.group(1)
    cell.value = cell.value.replace(old, re.sub(r"([0-9]+)$", str(row), old), 1)
    return Pair(base, book.save(), {_loc(ws, cell)})


def _sumifs_sites(book):
    for ws, cell in book.formulas():
        m = re.search(r"SUMIFS\(((?:(?:'[^']+'|[A-Za-z0-9_]+)!)?\$?[A-Z]{1,3}\$?([0-9]+):\$?[A-Z]{1,3}\$?([0-9]+))", cell.value)
        if m:
            yield ws, cell, m


def _shift_range_text(text: str, by: int) -> str:
    return re.sub(r"(\$?[A-Z]{1,3}\$?)([0-9]+)", lambda r: r.group(1) + str(int(r.group(2)) + by), text)


def sumifs_misaligned(base: bytes, rng):
    book = Book(base)
    site = _pick(rng, _sumifs_sites(book))
    if not site:
        return None
    ws, cell, m = site
    cell.value = cell.value.replace(m.group(1), _shift_range_text(m.group(1), 1), 1)
    return Pair(base, book.save(), {_loc(ws, cell)})


def _swap_rows(ws, a: int, b: int, first_col: str, last_col: str) -> None:
    for col in range(column_index_from_string(first_col.replace("$", "")), column_index_from_string(last_col.replace("$", "")) + 1):
        x, y = ws.cell(a, col), ws.cell(b, col)
        x.value, y.value = y.value, x.value


def lookup_order_changed(base: bytes, rng):
    """Two rows of an approximate lookup's table swapped: keys out of order."""
    book = Book(base)
    site = _pick(rng, (s for s in _approximate_lookups(book) if s[5] - s[4] >= 2))
    if not site:
        return None
    ws, cell, _, sheet, first, last, c1, c2 = site
    row = rng.randint(first + 1, last - 1)
    _swap_rows(book.wb[sheet], row, row + 1, c1, c2)
    return Pair(base, book.save(), {_loc(ws, cell)})


def _include_heading(book: Book, rng):
    sites = [
        s for s in _approximate_lookups(book)
        if s[4] > 1 and isinstance(book.wb[s[3]][f"{s[6].replace('$', '')}{s[4] - 1}"].value, str)
    ]
    site = _pick(rng, sites)
    if not site:
        return None
    ws, cell, m, _, first, _, _, _ = site
    old = m.group(3)
    new = re.sub(r"^(\$?[A-Z]{1,3}\$?)([0-9]+)", lambda r: r.group(1) + str(first - 1), old)
    cell.value = cell.value.replace(old, new, 1)
    return ws, cell


def lookup_heading_included(base: bytes, rng):
    book = Book(base)
    site = _include_heading(book, rng)
    if not site:
        return None
    ws, cell = site
    return Pair(base, book.save(), {_loc(ws, cell)})


def warning_escalated(base: bytes, rng):
    """Baseline: a lookup range including its heading (a warning). Candidate:
    the same, with the keys below it out of order too, at the same cell."""
    book = Book(base)
    site = _include_heading(book, rng)
    if not site:
        return None
    ws, cell = site
    baseline = book.save()
    later = Book(baseline)
    found = [s for s in _approximate_lookups(later) if s[0].title == ws.title and s[1].coordinate == cell.coordinate]
    if not found or found[0][5] - found[0][4] < 3:
        return None
    _, _, _, sheet, first, last, c1, c2 = found[0]
    row = rng.randint(first + 2, last - 1)  # below the heading row
    _swap_rows(later.wb[sheet], row, row + 1, c1, c2)
    return Pair(baseline, later.save(), {_loc(ws, cell)})


def reference_made_relative(base: bytes, rng):
    """An absolute input reference ($B$2) turned into a relative one that
    moved a few columns (as if the $ were lost in a copy), where the cell it
    now reads holds another value: only then does a result change."""
    book = Book(base)
    sites = []
    for ws, cell in book.formulas():
        for m in re.finditer(r"((?:'[^']+'|[A-Za-z0-9_]+)!)?\$([A-Z]{1,3})\$([0-9]+)", cell.value):
            sheet = refs.split_sheet(m.group(1) + "A1")[0] if m.group(1) else ws.title
            if sheet not in book.wb.sheetnames:
                continue
            for shift in (1, 2, 3):
                moved = get_column_letter(column_index_from_string(m.group(2)) + shift)
                if book.values[sheet][f"{moved}{m.group(3)}"].value != book.values[sheet][f"{m.group(2)}{m.group(3)}"].value:
                    sites.append((ws, cell, m, moved))
                    break
    site = _pick(rng, sites)
    if not site:
        return None
    ws, cell, m, moved = site
    cell.value = cell.value.replace(m.group(0), f"{m.group(1) or ''}{moved}{m.group(3)}", 1)
    return Pair(base, book.save(), {_loc(ws, cell)}, check=[(_loc(ws, cell), _loc(ws, cell))])


def subtotal_counted_twice(base: bytes, rng):
    """A total of subtotals (=B10+B11) rewritten as a SUM over the lines and
    the subtotals."""
    book = Book(base)
    sites = []
    for ws, cell in book.formulas():
        m = re.fullmatch(r"=\$?([A-Z]{1,3})\$?([0-9]+)\+\$?([A-Z]{1,3})\$?([0-9]+)", cell.value)
        if not m or m.group(1) != m.group(3):
            continue
        parts = [ws[f"{m.group(1)}{m.group(2)}"].value, ws[f"{m.group(3)}{m.group(4)}"].value]
        starts = [s for p in parts if isinstance(p, str) for _, s, _, _ in _sum_ranges(p)]
        if len(starts) == 2:
            sites.append((ws, cell, m.group(1), min(starts), max(int(m.group(2)), int(m.group(4)))))
    site = _pick(rng, sites)
    if not site:
        return None
    ws, cell, col, first, last = site
    cell.value = f"=SUM({col}{first}:{col}{last})"
    return Pair(base, book.save(), {_loc(ws, cell)})


def _cross_sheet_sites(book):
    for ws, cell in book.formulas():
        for item, sheet, _ in refs.ranges(cell.value):
            if sheet and sheet != ws.title and sheet in book.wb.sheetnames:
                yield ws, cell, item.value, sheet


def cross_sheet_reference_broken(base: bytes, rng):
    book = Book(base)
    site = _pick(rng, _cross_sheet_sites(book))
    if not site:
        return None
    ws, cell, operand, sheet = site
    cell.value = cell.value.replace(operand, operand.replace(refs.quote(sheet) + "!", refs.quote(sheet + " (old)") + "!", 1), 1)
    return Pair(base, book.save(), {_loc(ws, cell)})


def worksheet_deleted(base: bytes, rng):
    book = Book(base)
    used = {sheet for _, _, _, sheet in _cross_sheet_sites(book)}
    sheet = _pick(rng, sorted(used))
    if not sheet:
        return None
    affected = {_loc(ws, c) for ws, c in book.formulas() if ws.title != sheet and refs.refers_to(c.value, ws.title, sheet)}
    gone = book.wb[sheet]
    affected |= {f"{sheet}!{c.coordinate}" for row in gone.iter_rows() for c in row if c.value is not None}
    book.wb.remove(gone)
    return Pair(base, book.save(), affected)


def _row_with_formulas_below(book, rng):
    """A sheet with formulas, and a row in its formula area (for the
    controls: Excel moves references, so any row will do)."""
    sheets = [ws for ws in book.wb.worksheets if any(c.data_type == "f" for row in ws.iter_rows() for c in row)]
    ws = _pick(rng, sheets)
    if not ws:
        return None, None
    rows = sorted({c.row for row in ws.iter_rows() for c in row if c.data_type == "f"})
    return ws, rng.randint(2, max(2, rows[-1]))


def _reads_rows_from(book, sheet: str, at: int):
    """Formulas reading cells of ``sheet`` at row ``at`` or below: a script
    that moves those rows without moving references breaks them."""
    return {(ws.title, cell.coordinate): (ws, cell) for ws, cell, target, box in _boxes(book) if target == sheet and box[3] >= at}


def _script_row_site(book, rng):
    options = []
    for ws in book.wb.worksheets:
        last = max((box[3] for _, _, target, box in _boxes(book) if target == ws.title), default=0)
        options += [(ws, at) for at in range(2, last + 1)]
    return _pick(rng, options)


def rows_inserted_by_script(base: bytes, rng):
    """Rows inserted as a script does (openpyxl insert_rows): cells move,
    references don't. Only where some formula reads the rows that move."""
    book = Book(base)
    site = _script_row_site(book, rng)
    if not site:
        return None
    ws, at = site
    count = rng.randint(1, 2)
    broken = list(_reads_rows_from(book, ws.title, at).values())
    check = [(_loc(w, c), _moved_row(w, c, ws.title, at, count)) for w, c in broken]
    ws.insert_rows(at, count)
    return Pair(base, book.save(), {new for _, new in check}, note=f"{ws.title} row {at}", check=check)


def rows_deleted_by_script(base: bytes, rng):
    """A row deleted as a script does: cells below move up, references don't."""
    book = Book(base)
    site = _script_row_site(book, rng)
    if not site:
        return None
    ws, at = site
    broken = [(w, c) for w, c in _reads_rows_from(book, ws.title, at).values() if not (w.title == ws.title and c.row == at)]
    check = [(_loc(w, c), _moved_row(w, c, ws.title, at + 1, -1)) for w, c in broken]
    affected = {new for _, new in check} | {f"{ws.title}!{c.coordinate}" for c in ws[at] if c.value is not None}
    ws.delete_rows(at, 1)
    return Pair(base, book.save(), affected, note=f"{ws.title} row {at}", check=check)


def sheet_renamed_by_script(base: bytes, rng):
    book = Book(base)
    used = sorted({sheet for _, _, _, sheet in _cross_sheet_sites(book)})
    sheet = _pick(rng, used)
    if not sheet:
        return None
    affected = {_loc(ws, c) for ws, c in book.formulas() if ws.title != sheet and refs.refers_to(c.value, ws.title, sheet)}
    book.wb[sheet].title = sheet + " v2"
    return Pair(base, book.save(), affected)


def _two_columns(book, rng):
    """A sheet whose formulas or others' read two of its columns."""
    options = []
    for ws in book.wb.worksheets:
        cols = sorted({c.column for row in ws.iter_rows() for c in row if c.value is not None})
        if len(cols) >= 2 and any(refs.refers_to(c.value, w.title, ws.title) for w, c in book.formulas()):
            options.append((ws, cols))
    choice = _pick(rng, options)
    if not choice:
        return None
    ws, cols = choice
    a = rng.choice(cols[:-1])
    return ws, a, cols[cols.index(a) + 1]


def _swap_cells(ws, a: int, b: int) -> None:
    for row in range(1, ws.max_row + 1):
        x, y = ws.cell(row, a), ws.cell(row, b)
        x.value, y.value = y.value, x.value


def columns_reordered_by_script(base: bytes, rng):
    """Two neighbouring columns swapped as a script does: values move,
    references don't. Only where some formula reads one of them."""
    book = Book(base)
    options = []
    for ws in book.wb.worksheets:
        read = {c for _, _, target, box in _boxes(book) if target == ws.title for c in range(box[0], box[2] + 1)}
        cols = sorted({c.column for row in ws.iter_rows() for c in row if c.value is not None})
        options += [(ws, a, b) for a, b in itertools.pairwise(cols) if b == a + 1 and {a, b} & read]
    site = _pick(rng, options)
    if not site:
        return None
    ws, a, b = site
    broken = {
        (w.title, c.coordinate): (w, c) for w, c, target, box in _boxes(book)
        if target == ws.title and (box[0] <= a <= box[2] or box[0] <= b <= box[2])
    }

    def moved(w, c):
        if w.title != ws.title or c.column not in (a, b):
            return f"{w.title}!{c.coordinate}"
        return f"{w.title}!{get_column_letter(b if c.column == a else a)}{c.row}"

    check = [(_loc(w, c), moved(w, c)) for w, c in broken.values()]
    _swap_cells(ws, a, b)
    return Pair(base, book.save(), {new for _, new in check}, check=check)


def circular_reference_added(base: bytes, rng):
    """A SUM's range extended to include its own cell."""
    book = Book(base)
    sites = [
        (ws, c, m) for ws, c in book.formulas() for m, s, e, col in _sum_ranges(c.value)
        if col == c.column_letter and c.row > e
    ]
    site = _pick(rng, sites)
    if not site:
        return None
    ws, cell, m = site
    old = m.group(1)
    cell.value = cell.value.replace(old, re.sub(r"([0-9]+)$", str(cell.row), old), 1)
    return Pair(base, book.save(), {_loc(ws, cell)})


def several_mistakes_in_one_formula(base: bytes, rng):
    """A SUMIFS with its sum range shifted a row, and a typed number added."""
    book = Book(base)
    site = _pick(rng, _sumifs_sites(book))
    if not site:
        return None
    ws, cell, m = site
    cell.value = cell.value.replace(m.group(1), _shift_range_text(m.group(1), 1), 1) + "+250"
    return Pair(base, book.save(), {_loc(ws, cell)})


def results_not_saved(base: bytes, rng):
    """A formula wrapped in ROUND (a harmless change), saved by a script with
    no formula results."""
    book = Book(base)
    site = _pick(rng, book.formulas())
    if not site:
        return None
    ws, cell = site
    cell.value = f"=ROUND({cell.value[1:]},6)"
    return Pair(base, book.save(), {_loc(ws, cell)}, recalculate_candidate=False)


# ------------------------------------------------------------------ controls


def _input_cell(book, rng):
    """A typed number some formula reads."""
    read = set()
    for ws, cell in book.formulas():
        for _, sheet, ref in refs.ranges(cell.value):
            read.add(((sheet or ws.title), ref.replace("$", "").split(":")[0]))
    options = [
        (ws, ws[ref]) for sheet, ref in sorted(read) if sheet in book.wb.sheetnames
        for ws in [book.wb[sheet]] if re.fullmatch(r"[A-Z]{1,3}[0-9]+", ref)
        and isinstance(ws[ref].value, (int, float)) and not isinstance(ws[ref].value, bool)
    ]
    return _pick(rng, options)


def existing_error_kept(base: bytes, rng):
    """Baseline already shows #DIV/0! in a cell; the edit changes an input
    elsewhere. The error isn't new."""
    book = Book(base)
    ws = book.wb.worksheets[0]
    spot = f"{get_column_letter(ws.max_column + 2)}1"
    ws[spot] = "=1/0"
    baseline = book.save()
    later = Book(baseline)
    choice = _input_cell(later, rng)
    if not choice:
        return None
    _, cell = choice
    cell.value = cell.value * 1.05 if cell.value else 1
    return Pair(baseline, later.save(), set())


def input_changed(base: bytes, rng):
    book = Book(base)
    choice = _input_cell(book, rng)
    if not choice:
        return None
    _, cell = choice
    cell.value = round(cell.value * rng.choice([0.9, 1.1, 1.25]), 6) if cell.value else 1
    return Pair(base, book.save(), set())


def cosmetic(base: bytes, rng):
    book = Book(base)
    for ws in book.wb.worksheets:
        for row in ws.iter_rows(max_row=2):
            for cell in row:
                cell.font = Font(bold=True)
                cell.fill = PatternFill("solid", fgColor="DDEBF7")
        ws.column_dimensions["A"].width = rng.choice([16, 20, 24])
    return Pair(base, book.save(), set())


def rows_inserted_by_excel(base: bytes, rng):
    """Blank rows inserted with every reference moved, as Excel does."""
    book = Book(base)
    ws, at = _row_with_formulas_below(book, rng)
    if not ws:
        return None
    count = rng.randint(1, 2)
    ws.insert_rows(at, count)
    _adjusted(book, lambda f, own: refs.shift_rows(f, own, ws.title, at, count))
    return Pair(base, book.save(), set(), note=f"{ws.title} row {at}")


def blank_row_deleted_by_excel(base: bytes, rng):
    book = Book(base)
    options = [
        (ws, row) for ws in book.wb.worksheets for row in range(2, ws.max_row)
        if all(c.value is None for c in ws[row])
    ]
    choice = _pick(rng, options)
    if not choice:
        return None
    ws, row = choice
    ws.delete_rows(row, 1)
    _adjusted(book, lambda f, own: refs.shift_rows(f, own, ws.title, row + 1, -1))
    return Pair(base, book.save(), set(), note=f"{ws.title} row {row}")


def sheet_renamed_by_excel(base: bytes, rng):
    book = Book(base)
    sheet = _pick(rng, [ws.title for ws in book.wb.worksheets])
    new = sheet + " 2027"
    book.wb[sheet].title = new
    _adjusted(book, lambda f, own: refs.rename_sheet(f, sheet, new))
    return Pair(base, book.save(), set())


def _positional_reads(book: Book):
    """(lookup cell, its table's sheet, first and last column, column
    offsets read or None for all) of each VLOOKUP (key and returned column)
    and INDEX with a column number in the book's formulas."""
    pattern = re.compile(
        r"(VLOOKUP|INDEX)\(([^,()]*),\s*([^,()]+),\s*([^,()]+)", re.IGNORECASE
    )
    for ws, cell in book.formulas():
        for m in pattern.finditer(cell.value):
            name = m.group(1).upper()
            table, third = (m.group(3), m.group(4)) if name == "VLOOKUP" else (m.group(2), None)
            if name == "INDEX":
                rest = cell.value[m.end():]
                column = re.match(r"\s*,\s*([0-9]+)\s*\)", rest)
                if not column:
                    continue
                offsets = {int(column.group(1)) - 1}
            else:
                index = third.strip()
                offsets = {0, int(index) - 1} if index.isdigit() and int(index) > 0 else None
            sheet, ref = refs.split_sheet(table.strip())
            box = _BOX.fullmatch(ref.replace("$", ""))
            if not box or not box.group(3):
                continue
            c1, c2 = column_index_from_string(box.group(1)), column_index_from_string(box.group(3))
            yield _loc(ws, cell), sheet or ws.title, c1, c2, offsets


def _lookups_broken(book: Book, ws, a: int, b: int) -> set[str]:
    """Lookups whose key or returned column another column takes the place
    of when Excel swaps columns ``a`` and ``b`` on ``ws``. Excel keeps a range
    that holds both where it was, so its formula doesn't change, but the
    column at the position it reads does: a regression, not a reorder."""
    broken = set()
    for location, sheet, c1, c2, offsets in _positional_reads(book):
        if sheet.lower() != ws.title.lower():
            continue
        def swap(col: int) -> int:
            return b if col == a else a if col == b else col

        # Excel's range afterwards covers the columns' new places, first to
        # last (refs.swap_columns); swapping again says where each came from.
        moved = [swap(c) for c in range(c1, c2 + 1)]
        olds = [swap(col) for col in range(min(moved), max(moved) + 1)]
        positions = range(len(olds)) if offsets is None else offsets
        if any(p < len(olds) and olds[p] != c1 + p for p in positions):
            broken.add(location)
    return broken


def _column_swaps(book: Book):
    """(sheet, a, b) for each two neighbouring filled columns of a sheet
    whose formulas or others' read it, in the order _two_columns picks from."""
    for ws in book.wb.worksheets:
        cols = sorted({c.column for row in ws.iter_rows() for c in row if c.value is not None})
        if len(cols) >= 2 and any(refs.refers_to(c.value, w.title, ws.title) for w, c in book.formulas()):
            for a, b in itertools.pairwise(cols):
                yield ws, a, b


def columns_reordered_by_excel(base: bytes, rng):
    """Two columns swapped as Excel moves them. Not two that a lookup reads
    by position (lookup_columns_reordered_by_excel is that regression):
    where the usual pick would be, another pair is taken."""
    book = Book(base)
    choice = _two_columns(book, rng)
    if not choice:
        return None
    if _lookups_broken(book, *choice):
        choice = _pick(rng, [s for s in _column_swaps(book) if not _lookups_broken(book, *s)])
        if not choice:
            return None
    ws, a, b = choice
    _swap_cells(ws, a, b)
    _adjusted(book, lambda f, own: refs.swap_columns(f, own, ws.title, a, b))
    return Pair(base, book.save(), set())


def lookup_columns_reordered_by_excel(base: bytes, rng):
    """Two columns inside a lookup's table swapped as Excel moves them: the
    range keeps its extent and the formula its text, but the key or the
    returned column is now another one."""
    book = Book(base)
    options = [(s, broken) for s in _column_swaps(book) if (broken := _lookups_broken(book, *s))]
    choice = _pick(rng, options)
    if not choice:
        return None
    (ws, a, b), broken = choice
    _swap_cells(ws, a, b)
    _adjusted(book, lambda f, own: refs.swap_columns(f, own, ws.title, a, b))
    return Pair(base, book.save(), broken)


def formula_corrected(base: bytes, rng):
    """Baseline: a SUMIFS with its sum range a row off. Candidate: fixed."""
    book = Book(base)
    site = _pick(rng, _sumifs_sites(book))
    if not site:
        return None
    ws, cell, m = site
    good = cell.value
    cell.value = cell.value.replace(m.group(1), _shift_range_text(m.group(1), 1), 1)
    baseline = book.save()
    fixed = Book(baseline)
    fixed.wb[ws.title][cell.coordinate].value = good
    return Pair(baseline, fixed.save(), set())


def model_updated(base: bytes, rng):
    """A new line inserted inside a summed block, as Excel does: references
    move and the ranges around it grow; the new line gets a typed amount."""
    book = Book(base)
    # Excel grows a range only when rows go in strictly inside it: a row
    # inserted at a range's first row moves the range instead. So the new
    # line goes inside the chosen range, at no SUM range's first row.
    firsts = {(ws.title, col, s) for ws, c in book.formulas() for _, s, _, col in _sum_ranges(c.value)}
    sites = [
        (ws, row, col) for ws, c in book.formulas() for _, s, e, col in _sum_ranges(c.value)
        for row in range(s + 1, e + 1) if (ws.title, col, row) not in firsts
    ]
    site = _pick(rng, sites)
    if not site:
        return None
    ws, at, col = site
    ws.insert_rows(at, 1)
    _adjusted(book, lambda f, own: refs.shift_rows(f, own, ws.title, at, 1))
    # Excel grows a range when rows are inserted inside it: its end moved
    # with the rows above; nothing else to do. The new line:
    ws[f"{col}{at}"] = rng.randrange(100, 900, 10)
    ws[f"A{at}"] = ws[f"A{at}"].value or "New line"
    return Pair(base, book.save(), set(), note=f"{ws.title} row {at}")


MUTATIONS = [
    Mutation("formula_to_constant", "Formula replaced by a constant", "regression", "fail", "A formula replaced by its own saved result.", formula_to_constant),
    Mutation("formula_to_blank", "Formula replaced by a blank", "regression", "fail", "A formula cleared.", formula_to_blank),
    Mutation("formula_to_text", "Formula replaced by text", "regression", "fail", "A formula saved as text that reads like it.", formula_to_text),
    Mutation("range_narrowed", "Formula range narrowed", "regression", "fail", "A SUM range ending one row earlier.", range_narrowed),
    Mutation("range_extended_incorrectly", "Formula range extended incorrectly", "regression", "review", "A SUM range extended over a blank row to an unrelated number.", range_extended_incorrectly),
    Mutation("sumifs_misaligned", "Misaligned SUMIFS ranges", "regression", "fail", "A SUMIFS sum range shifted one row.", sumifs_misaligned),
    Mutation("lookup_order_changed", "Changed lookup ordering", "regression", "fail", "Two rows of an approximate lookup's table swapped.", lookup_order_changed),
    Mutation("lookup_heading_included", "Approximate lookup header inclusion", "warning", "review", "An approximate lookup range extended up to include its heading.", lookup_heading_included),
    Mutation("warning_escalated", "Warning escalated to error at the same location", "regression", "fail", "A lookup with its heading in range whose keys then go out of order.", warning_escalated),
    Mutation("reference_made_relative", "Incorrect absolute or relative references", "regression", "unknown", "An absolute input reference turned into a relative one that moved.", reference_made_relative),
    Mutation("subtotal_counted_twice", "Subtotal double counting", "regression", "fail", "A total of subtotals rewritten as a SUM over lines and subtotals.", subtotal_counted_twice),
    Mutation("cross_sheet_reference_broken", "Broken cross-sheet references", "regression", "fail", "A reference pointed at a sheet that doesn't exist.", cross_sheet_reference_broken),
    Mutation("worksheet_deleted", "Deleted worksheets", "regression", "fail", "A sheet other sheets' formulas use, deleted.", worksheet_deleted),
    Mutation("rows_inserted_by_script", "Inserted and deleted rows", "regression", "fail", "Rows inserted without moving references (a script's insert_rows).", rows_inserted_by_script),
    Mutation("rows_deleted_by_script", "Inserted and deleted rows", "regression", "fail", "A row deleted without moving references.", rows_deleted_by_script),
    Mutation("sheet_renamed_by_script", "Renamed worksheets", "regression", "fail", "A sheet renamed without updating references.", sheet_renamed_by_script),
    Mutation("columns_reordered_by_script", "Reordered columns", "regression", "unknown", "Two columns swapped without moving references.", columns_reordered_by_script),
    Mutation("lookup_columns_reordered_by_excel", "Reordered columns", "regression", "fail", "Two columns inside a lookup's table swapped by Excel: the key or returned column changes.", lookup_columns_reordered_by_excel),
    Mutation("circular_reference_added", "Newly introduced circular references", "regression", "unknown", "A SUM range extended to include its own cell.", circular_reference_added),
    Mutation("several_mistakes_in_one_formula", "Multiple violations within a single formula", "regression", "fail", "A SUMIFS shifted a row with a typed number added.", several_mistakes_in_one_formula),
    Mutation("results_not_saved", "Missing calculated results", "unverifiable", "incomplete", "A formula changed and the file saved without results.", results_not_saved),
    Mutation("existing_error_kept", "Existing errors preserved through unrelated edits", "legitimate", "pass", "An error already shown, an unrelated input changed.", existing_error_kept),
    Mutation("input_changed", "Control: input changed", "legitimate", "pass", "A typed input changed.", input_changed),
    Mutation("cosmetic", "Control: cosmetic edit", "legitimate", "pass", "Bold, fills and a column width.", cosmetic),
    Mutation("rows_inserted_by_excel", "Control: structural change", "legitimate", "pass", "Rows inserted with references moved, as Excel does.", rows_inserted_by_excel),
    Mutation("blank_row_deleted_by_excel", "Control: structural change", "legitimate", "pass", "A blank row deleted with references moved.", blank_row_deleted_by_excel),
    Mutation("sheet_renamed_by_excel", "Control: structural change", "legitimate", "pass", "A sheet renamed with references updated.", sheet_renamed_by_excel),
    Mutation("columns_reordered_by_excel", "Control: structural change", "legitimate", "pass", "Two columns swapped with references following them.", columns_reordered_by_excel),
    Mutation("formula_corrected", "Control: corrected formula", "legitimate", "pass", "A misaligned SUMIFS fixed.", formula_corrected),
    Mutation("model_updated", "Control: intentional model update", "legitimate", "pass", "A new line inside a summed block, ranges grown as Excel does.", model_updated),
]
BY_NAME = {m.name: m for m in MUTATIONS}
