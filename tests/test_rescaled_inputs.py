"""Typed numbers changed by x1000, /1000, or x100 and /100 for a rate.

A number typed in other units (1,250 for 1,250,000, or 25 for 25%) scales
every result that depends on it, and looks like any other change of value.
It fails (input_rescaled, check units_kept) when formulas use the cell;
the numbers next to it changing by the same factor mean a block converted
on purpose, for a look; a number no formula uses isn't an input.
"""

import openpyxl
import pytest
from test_js_parity import _save

from attestory.core import audit_files
from attestory.core.audit import _scale
from attestory.core.workbook import Cell

MODEL = {
    "A1": "Revenue", "B1": 1_250_000, "C1": 900_000, "D1": "=B1+C1",
    "A2": "Tax rate", "B2": 0.25,
    "A4": "Net", "B4": "=D1*(1-B2)",
    "F9": 5000,  # used by no formula
}


def _book(cells: dict) -> bytes:
    book = openpyxl.Workbook()
    book.active.title = "P"
    for ref, value in cells.items():
        book.active[ref] = value
    return _save(book)


def _rescaled(report):
    return [(f.location, f.severity, f.detail) for f in report.findings if f.kind == "input_rescaled"]


def _number(value) -> Cell:
    return Cell(None, None, None, value, "number")


@pytest.mark.parametrize(
    ("before", "after", "factor"),
    [
        (1_250_000, 1250, "/1000"),
        (1_234_567, 1235, "/1000"),  # rounded to thousands
        (5, 5000, "x1000"),
        (0.25, 25, "x100"),
        (25, 0.25, "/100"),
        (-40, -40_000, "x1000"),
        (1_250_000, 1_300_000, None),
        (250, 25_000, None),  # x100, but not a rate
        (0.25, 0.0025, "/100"),  # 0.25 typed into a cell formatted as a percentage
        (2.5, 0.025, "/100"),
        (0, 0, None),
        (12, -12_000, None),
    ],
)
def test_scale(before, after, factor):
    assert _scale(_number(before), _number(after)) == factor


def test_revenue_typed_in_thousands_fails():
    report = audit_files(_book(MODEL), _book({**MODEL, "B1": 1250}))

    assert report.outcome == "FAIL"
    assert _rescaled(report) == [("P!B1", "blocking", "/1000")]
    [finding] = [f for f in report.findings if f.kind == "input_rescaled"]
    assert finding.title == "Typed number in other units"
    assert finding.explanation.startswith(
        "Cell B1 on the P sheet changed from 1,250,000 to 1,250, a thousandth of what it was, "
        "and formulas use it."
    )
    [check] = [c for c in report.checks if c.id == "units_kept"]
    assert check.status == "failed"
    assert not [f for f in report.findings if f.kind == "value_changed" and f.location == "P!B1"]


def test_a_rate_typed_as_a_whole_number_fails():
    report = audit_files(_book(MODEL), _book({**MODEL, "B2": 25}))

    assert _rescaled(report) == [("P!B2", "blocking", "x100")]
    [finding] = [f for f in report.findings if f.kind == "input_rescaled"]
    assert finding.title == "Rate typed in other units"


def test_a_block_converted_together_is_for_a_look():
    report = audit_files(_book(MODEL), _book({**MODEL, "B1": 1250, "C1": 900}))

    assert report.outcome == "PASS"
    assert _rescaled(report) == [("P!B1", "review", "/1000"), ("P!C1", "review", "/1000")]
    [check] = [c for c in report.checks if c.id == "units_kept"]
    assert check.status == "passed"


def test_a_number_no_formula_uses_is_an_ordinary_change():
    report = audit_files(_book(MODEL), _book({**MODEL, "F9": 5}))

    assert report.outcome == "PASS"
    assert _rescaled(report) == []
    assert [f.kind for f in report.findings if f.location == "P!F9"] == ["value_changed"]


def test_other_changes_of_value_are_ordinary():
    report = audit_files(_book(MODEL), _book({**MODEL, "B1": 1_300_000, "B2": 0.3}))

    assert report.outcome == "PASS"
    assert _rescaled(report) == []
