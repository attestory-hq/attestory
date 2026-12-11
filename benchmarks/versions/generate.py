"""Realistic synthetic base workbooks, from a seed.

A small planning model: Inputs (assumptions), Data (transaction lines), Rates
(an approximate-lookup bracket table under a heading), Model (lines using the
inputs through absolute references, SUMIFS by region, subtotals and a total,
a bracket lookup, an exact INDEX/MATCH) and Summary (cross-sheet references).
Sizes, names and values vary with the seed; every value is invented.
"""

from __future__ import annotations

import random

import openpyxl
from openpyxl.utils import get_column_letter

from . import stable

REGIONS = ["North", "South", "East", "West", "Central"]
PRODUCTS = ["Basic", "Plus", "Pro", "Max"]


def model(seed: int) -> bytes:
    rng = random.Random(seed)
    book = openpyxl.Workbook()
    book.remove(book.active)

    inputs = book.create_sheet("Inputs")
    inputs["A1"], inputs["B1"] = "Assumption", "Value"
    inputs["A2"], inputs["B2"] = "Growth", round(rng.uniform(0.01, 0.09), 3)
    inputs["A3"], inputs["B3"] = "Tax rate", round(rng.uniform(0.15, 0.3), 2)
    inputs["A4"], inputs["B4"] = "Commission base", rng.choice([500, 750, 1000])

    data = book.create_sheet("Data")
    regions = REGIONS[: rng.randint(3, 5)]
    lines = rng.randint(12, 24)
    data["A1"], data["B1"], data["C1"] = "Region", "Product", "Amount"
    for row in range(2, lines + 2):
        data[f"A{row}"] = rng.choice(regions)
        data[f"B{row}"] = rng.choice(PRODUCTS)
        data[f"C{row}"] = rng.randrange(100, 5000, 10)
    last = lines + 1

    rates = book.create_sheet("Rates")
    rates["A1"], rates["B1"] = "Threshold", "Rate"  # heading kept out of the lookup range
    threshold = 0
    for row in range(2, 8):
        rates[f"A{row}"] = threshold
        rates[f"B{row}"] = round(0.01 * (row - 1) + rng.uniform(0, 0.005), 4)
        threshold += rng.choice([1000, 2500, 5000])

    m = book.create_sheet("Model")
    months = rng.randint(4, 8)
    m["A1"] = "Line"
    for col in range(2, months + 2):
        m.cell(1, col, f"M{col - 1}")
    m["A2"] = "Base"
    m.cell(2, 2, rng.randrange(1000, 9000, 50))
    for col in range(3, months + 2):  # each month grows from the one before
        prev = get_column_letter(col - 1)
        m.cell(2, col, f"={prev}2*(1+Inputs!$B$2)")
    m["A3"] = "Tax"
    for col in range(2, months + 2):
        c = get_column_letter(col)
        m.cell(3, col, f"={c}2*Inputs!$B$3")
    m["A4"] = "Net"
    for col in range(2, months + 2):
        c = get_column_letter(col)
        m.cell(4, col, f"={c}2-{c}3")

    # Sales by region: SUMIFS over Data, a subtotal per block, a total.
    top = 7
    m.cell(top - 1, 1, "Region")
    m.cell(top - 1, 2, "Sales")
    rows = []
    for index, region in enumerate(regions):
        row = top + index
        m.cell(row, 1, region)
        m.cell(row, 2, f'=SUMIFS(Data!$C$2:$C${last},Data!$A$2:$A${last},A{row})')
        rows.append(row)
    split = rows[len(rows) // 2]
    sub1, sub2 = rows[-1] + 1, rows[-1] + 2
    m.cell(sub1, 1, "First half")
    m.cell(sub1, 2, f"=SUM(B{rows[0]}:B{split - 1})")
    m.cell(sub2, 1, "Second half")
    m.cell(sub2, 2, f"=SUM(B{split}:B{rows[-1]})")
    total = sub2 + 1
    m.cell(total, 1, "Total")
    m.cell(total, 2, f"=B{sub1}+B{sub2}")
    m.cell(total + 1, 1, "Grand check")
    m.cell(total + 1, 2, f"=SUM(B{rows[0]}:B{rows[-1]})")

    # Costs: a total above its lines, a blank row, then an unrelated number
    # (headcount) below: a range extended too far would take it in.
    m.cell(top - 1, 4, "Costs")
    m.cell(top - 1, 5, f"=SUM(E{top}:E{top + 3})")
    for offset, label in enumerate(["Rent", "Staff", "Travel", "Software"]):
        m.cell(top + offset, 4, label)
        m.cell(top + offset, 5, rng.randrange(200, 4000, 25))
    m.cell(top + 5, 4, "Headcount")
    m.cell(top + 5, 5, rng.randint(8, 60))

    # Commission rate by bracket (approximate VLOOKUP below the heading) and
    # an exact lookup of one region's sales.
    look = total + 3
    m.cell(look, 1, "Commission rate")
    m.cell(look, 2, f"=VLOOKUP(B{total},Rates!$A$2:$B$7,2)")
    m.cell(look + 1, 1, "Commission")
    m.cell(look + 1, 2, f"=B{total}*B{look}+Inputs!$B$4")
    m.cell(look + 2, 1, regions[0] + " sales")
    m.cell(look + 2, 2, f'=INDEX(B{rows[0]}:B{rows[-1]},MATCH("{regions[0]}",A{rows[0]}:A{rows[-1]},0))')

    summary = book.create_sheet("Summary")
    summary["A1"], summary["B1"] = "Total sales", f"=Model!B{total}"
    summary["A2"], summary["B2"] = "Commission", f"=Model!B{look + 1}"
    summary["A3"], summary["B3"] = "Net, last month", f"=Model!{get_column_letter(months + 1)}4"

    return stable.save(book)
