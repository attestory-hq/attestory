"""Transformations that keep what a workbook means, and where its cells go.

Each takes a model and a seeded random generator and returns the changed
model with a function mapping each cell's location to its new one, or None
when it doesn't apply (it would change what the workbook means, or there is
nothing to change). The expected property for all of them: every cell is
flagged with the same (rule, kind, severity) after as before, at its new
place; and compare(before, after) fails on nothing.
"""

from __future__ import annotations

import random
from collections.abc import Callable

from openpyxl.utils.cell import coordinate_from_string

from . import formulas as F
from .model import Model
from .snippets import SLOT_HEIGHT

Mapping = Callable[[str], str]
same: Mapping = lambda location: location


def _rewrite_formulas(model: Model, rewrite, rng: random.Random):
    changed = model.copy()
    touched = False
    for sheet, ref, formula in list(model.formulas()):
        new = rewrite(formula, rng)
        if new is not None and new != formula:
            changed.sheets[sheet][ref] = new
            touched = True
    return (changed, same) if touched else None


def formula_rewrite(rewrite):
    def apply(model: Model, rng: random.Random):
        return _rewrite_formulas(model, rewrite, rng)

    apply.__doc__ = rewrite.__doc__
    return apply


# ------------------------------------------------------------------ workbook


def add_sheet(model: Model, rng: random.Random):
    """A worksheet nothing refers to, anywhere in the order."""
    changed = Model(**{**model.__dict__, "sheets": {}})
    names = list(model.sheets)
    at = rng.randint(0, len(names))
    extra = {"A1": "Owner", "B1": "Finance", "A2": "Checked", "B2": True, "A3": 42}
    for name in [*names[:at], "Notes", *names[at:]]:
        changed.sheets[name] = extra if name == "Notes" else dict(model.sheets[name])
    return changed.copy(), same


def rename_sheet(model: Model, rng: random.Random):
    """A sheet renamed and every reference to it updated, as Excel does. Not
    when text in a formula names the sheet (INDIRECT): text isn't updated."""
    old = rng.choice(list(model.sheets))
    new = rng.choice(["Q4 Plan", "Inputs", "Data 2027", "Rates & Fees"])
    if new in model.sheets or any(F.text_mentions(f, old) for _, _, f in model.formulas()):
        return None
    changed = Model(**{**model.copy().__dict__, "sheets": {}})
    for name, cells in model.sheets.items():
        changed.sheets[new if name == old else name] = {
            ref: F.rename_sheet(v, old, new) if isinstance(v, str) and v.startswith("=") else v
            for ref, v in cells.items()
        }

    def moved(location: str) -> str:
        sheet, _, ref = location.rpartition("!")
        return f"{new}!{ref}" if sheet == old else location

    changed.results = {moved(k): v for k, v in model.results.items()}
    changed.errors = {moved(k) for k in model.errors}
    changed.bold = {moved(k) for k in model.bold}
    return changed, moved


def reorder_sheets(model: Model, rng: random.Random):
    names = list(model.sheets)
    order = names[:]
    while len(order) > 1 and order == names:
        rng.shuffle(order)
    if order == names:
        return None
    changed = model.copy()
    changed.sheets = {name: model.sheets[name] for name in order}
    return changed.copy(), same


def formatting(model: Model, rng: random.Random):
    """Bold with a fill on some cells: no number formats, which can make a
    number a date."""
    cells = [f"{sheet}!{ref}" for sheet, refs in model.sheets.items() for ref in refs]
    if not cells:
        return None
    changed = model.copy()
    changed.bold = set(rng.sample(cells, max(1, len(cells) // 3)))
    return changed, same


def metadata(model: Model, rng: random.Random):
    changed = model.copy()
    changed.properties = {
        "creator": rng.choice(["Analyst", "Finance team"]), "title": "Plan",
        "subject": "Budget", "keywords": "metamorphic", "description": "A note",
    }
    return changed, same


def insert_rows(model: Model, rng: random.Random):
    """Blank rows inserted between blocks of cells (above a slot's band, not
    inside it), with every reference to the rows below moved, as Excel does.
    Not when text in a formula names the sheet (INDIRECT): text isn't moved."""
    sheet = rng.choice(list(model.sheets))
    if any(F.text_mentions(f, sheet) for _, _, f in model.formulas()):
        return None
    at = 1 + SLOT_HEIGHT * rng.randint(0, 2)
    count = rng.randint(1, 3)

    def moved(location: str) -> str:
        name, _, ref = location.rpartition("!")
        if name != sheet:
            return location
        column, row = coordinate_from_string(ref)
        return f"{name}!{column}{row + count}" if row >= at else location

    changed = model.copy()
    for name, cells in model.sheets.items():
        new = {}
        for ref, value in cells.items():
            if isinstance(value, str) and value.startswith("="):
                value = F.shift_rows(value, name, sheet, at, count)
            new[moved(f"{name}!{ref}").rpartition("!")[2]] = value
        changed.sheets[name] = new
    changed.results = {moved(k): v for k, v in model.results.items()}
    changed.errors = {moved(k) for k in model.errors}
    changed.bold = {moved(k) for k in model.bold}
    return changed, moved


TRANSFORMS = {
    # Formula invariance
    "function_case": formula_rewrite(F.function_case),
    "whitespace": formula_rewrite(F.whitespace),
    "wrap_whole": formula_rewrite(F.wrap_whole),
    "wrap_call": formula_rewrite(F.wrap_call),
    "wrap_range_argument": formula_rewrite(F.wrap_range_argument),
    "swap_terms": formula_rewrite(F.swap_terms),
    # Workbook invariance
    "add_sheet": add_sheet,
    "rename_sheet": rename_sheet,
    "reorder_sheets": reorder_sheets,
    "formatting": formatting,
    "metadata": metadata,
    "insert_rows": insert_rows,
}
