"""A formula saved as text must fail as formula_replaced.

formula_text() took any string starting with "=" for a formula, so a cell
holding the text "=D13/D2-1" read like the formula it replaced. Only a cell
stored as a formula (openpyxl data_type "f"), an ArrayFormula or a
DataTableFormula holds one.
"""

import io

import openpyxl
import pytest
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
from test_core_layout import _set_cache

from attestory.core import audit_files, read_workbook
from attestory.core.formulas import formula_text


@pytest.mark.parametrize(
    ("raw", "data_type", "expected"),
    [
        ("=D13/D2-1", "f", "=D13/D2-1"),
        ("=D13/D2-1", "s", None),
        ("=D13/D2-1", "inlineStr", None),
        ("=D13/D2-1", None, None),
        ("Revenue", "s", None),
        (42, "n", None),
        (ArrayFormula("E1:E2", "=B2:B3*2"), "f", "=B2:B3*2"),
        (DataTableFormula("C3:D4", r1="A1", r2="A2"), "f", "=TABLE(A1,A2)"),
    ],
)
def test_only_cells_stored_as_formulas_hold_formulas(raw, data_type, expected):
    assert formula_text(raw, data_type) == expected


def _book(*, as_text: bool) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Growth"
    sheet["D2"] = 100
    sheet["D13"] = 120
    sheet["E1"] = "=D13/D2-1"
    if as_text:
        sheet["E1"].data_type = "s"
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    return data if as_text else _set_cache(data, 1, "E1", 0.2)


def test_formula_saved_as_text_is_read_as_text():
    cell = read_workbook(_book(as_text=True)).cells["Growth!E1"]
    assert (cell.formula, cell.value_type, cell.value) == (None, "text", "=D13/D2-1")


def test_formula_saved_as_text_fails():
    report = audit_files(_book(as_text=False), _book(as_text=True))

    assert report.outcome == "FAIL"
    [finding] = report.findings
    assert (finding.kind, finding.location, finding.severity) == (
        "formula_replaced",
        "Growth!E1",
        "blocking",
    )
    assert finding.title == "Formula turned into text"
    checks = {check.id: check.status for check in report.checks}
    assert checks["formulas_kept"] == "failed"
