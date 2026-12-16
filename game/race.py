"""The race: one realistic sheet with mistakes planted in it.

The player looks for the mistakes against the clock; then the page shows
what Attestory found. Everything the page says is calculated here:

- The clean sheet is a Q3 sales report whose every formula is right.
- Each planted mistake swaps one formula for a wrong one. The cell is a
  mistake because its value changes (game/evaluate.py, then LibreOffice and
  Excel through scripts/verify_game_pool.py), never because anyone says so.
- Cells whose formula is fine but whose value is off because they use a
  mistake are "affected": the page tells the player to look further back.
- scripts/build_race.py runs both lint engines on the sheet and requires
  that they report exactly the planted cells, and nothing on the clean sheet.
"""

from __future__ import annotations

import random

from openpyxl.utils import get_column_letter

from game.evaluate import Sheet

REGIONS = {
    "North": ("Avery", "Jordan", "Priya", "Mateo"),
    "South": ("Chen", "Fatima", "Lucas", "Nora"),
    "East": ("Kofi", "Sofia", "Hiro"),
    "West": ("Elena", "Sam", "Amara", "Theo"),
}
MONTHS = ("Jul", "Aug", "Sep")
LOOKUP = "Priya"


def layout() -> tuple[dict[str, object], dict[str, int]]:
    """The clean sheet, and the row of each region's subtotal."""
    rng = random.Random(2026)
    cells: dict[str, object] = {"A1": "Region", "B1": "Rep", "F1": "Q3"}
    for col, month in enumerate(MONTHS, 3):
        cells[f"{get_column_letter(col)}1"] = month
    row, subtotals = 2, {}
    for region, reps in REGIONS.items():
        first = row
        for rep in reps:
            cells.update({f"A{row}": region, f"B{row}": rep, f"F{row}": f"=SUM(C{row}:E{row})"})
            for col in "CDE":
                cells[f"{col}{row}"] = rng.randrange(90, 480) * 10
            row += 1
        cells[f"A{row}"] = f"{region} total"
        for col in "CDEF":
            cells[f"{col}{row}"] = f"=SUM({col}{first}:{col}{row - 1})"
        subtotals[region] = row
        row += 1
    last = row - 1
    cells[f"A{row}"] = "Grand total"
    for col in "CDEF":
        cells[f"{col}{row}"] = "=" + "+".join(f"{col}{r}" for r in subtotals.values())
    grand = row
    # A summary by region, and one rep's quarter.
    cells.update({"H1": "Region", "I1": "Q3", "J1": "Share %"})
    for offset, region in enumerate(REGIONS, 2):
        cells.update({
            f"H{offset}": region,
            f"I{offset}": f"=SUMIFS($F$2:$F${last},$A$2:$A${last},H{offset})",
            f"J{offset}": f"=ROUND(I{offset}/$I$6*100,1)",
        })
    cells.update({"H6": "Total", "I6": "=SUM(I2:I5)", "J6": "=SUM(J2:J5)"})
    cells.update({
        "H8": "Rep", "I8": "Q3", "H9": LOOKUP,
        "I9": f"=INDEX($F$2:$F${last},MATCH(H9,$B$2:$B${last},0))",
    })
    return cells, {"last": last, "grand": grand, **subtotals}


def mistakes() -> dict[str, dict[str, str]]:
    """Each planted cell: its wrong formula, and what went wrong in plain words."""
    _, rows = layout()
    last, grand, south = rows["last"], rows["grand"], rows["South"]
    return {
        f"F{grand}": {
            "formula": f"=SUM(F2:F{last})",
            "what": "The grand total adds up the whole column, so it counts every rep twice: "
                    "once on their own row and again in their region’s total.",
        },
        "I4": {
            "formula": f"=SUMIFS($F$3:$F${last + 1},$A$2:$A${last},H4)",
            "what": "The amounts start one row below the regions (F3 against A2), "
                    "so each East rep is matched with the amount on the next row.",
        },
        f"E{south}": {
            "formula": f"=SUM(E{south - 4}:E{south - 1},E{south - 2})",
            "what": f"The South total for September adds E{south - 2} a second time.",
        },
    }


def sheets() -> tuple[dict[str, object], dict[str, object]]:
    clean, _ = layout()
    planted = dict(clean)
    for ref, mistake in mistakes().items():
        planted[ref] = mistake["formula"]
    return clean, planted


def values(cells: dict[str, object]) -> dict[str, object]:
    sheet = Sheet(cells)
    return {ref: sheet.value(ref) for ref in cells}


def race() -> dict:
    """The sheet as the page shows it, with the answer and what it affects."""
    clean, planted = sheets()
    right, shown = values(clean), values(planted)
    found = mistakes()
    for ref, mistake in found.items():
        assert shown[ref] != right[ref], f"{ref} isn't a mistake: its value doesn't change"
        mistake.update(value=shown[ref], correct=right[ref], clean=clean[ref])
    affected = sorted(ref for ref in planted if shown[ref] != right[ref] and ref not in found)
    return {
        "cells": {ref: {"value": shown[ref], **({"formula": v} if isinstance(v, str) and v.startswith("=") else {})}
                  for ref, v in planted.items()},
        "mistakes": found,
        "affected": affected,
    }
