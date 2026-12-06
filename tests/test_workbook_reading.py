"""Reading real-world workbooks correctly: #67, #69, #70, #71, #80."""

import re
import zipfile
from pathlib import Path

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
from openpyxl.worksheet.table import Table

from attestory import compare_workbooks
from attestory.core import read_workbook
from attestory.core.formulas import formula_text, has_external_reference


def _forecast(path: Path, total: object = "=SUM(B2:B3)") -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 200000
    sheet["B3"] = 212000
    sheet["B4"] = total
    workbook.save(path)


def _kinds(report: dict) -> list[tuple[str, str]]:
    return [(f["kind"], f["location"]) for f in report["findings"] if f["severity"] == "blocking"]


def _set_dimension(path: Path, ref: str) -> None:
    """Rewrite every worksheet's <dimension> tag, as some producers do."""
    temporary = path.with_suffix(".tmp.xlsx")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(
        temporary, "w", zipfile.ZIP_DEFLATED
    ) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename.startswith("xl/worksheets/sheet"):
                contents = re.sub(
                    rb'<dimension ref="[^"]*"/>',
                    f'<dimension ref="{ref}"/>'.encode(),
                    contents,
                )
            target.writestr(item, contents)
    temporary.replace(path)


# --- #67: wrong <dimension> tag -------------------------------------------


def test_wrong_dimension_tag_does_not_hide_cells(tmp_path: Path):
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    _forecast(before)
    _set_dimension(before, "A1")
    assert len(read_workbook(before).cells) == 3

    _forecast(after, total=412000)
    _set_dimension(after, "A1")
    report = compare_workbooks(before, after)
    assert report["outcome"] == "FAIL"
    assert _kinds(report) == [("formula_replaced", "Revenue!B4")]


# --- #69: structured references are not external ---------------------------


@pytest.mark.parametrize(
    "formula",
    [
        "=SUM(T1[Amt])",
        "=SUM(Table1[[#This Row],[Amt]])",
        "=[@Amt]*2",
        "=SUM(Sales[[#Totals],[Q1]:[Q4]])",
        '=INDIRECT("[Book.xlsx]Sheet1!A1")',
        "='Q4 Plan'!A1+Sheet2!B2",
    ],
)
def test_internal_formulas_are_not_external(formula: str):
    assert has_external_reference(formula) is False


@pytest.mark.parametrize(
    "formula",
    [
        "=[1]Sheet1!A1",
        "='[1]Q4 Plan'!B4",
        "='[Budget.xlsx]Revenue'!B4",
        "=SUM('C:\\Models\\[Budget.xlsx]Revenue'!B2:B3)",
        "=[1]!Rate*2",
    ],
)
def test_external_formulas_are_detected(formula: str):
    assert has_external_reference(formula) is True


def test_workbook_with_an_excel_table_has_no_external_findings(tmp_path: Path):
    workbook = tmp_path / "Sales.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Item", "Amt"])
    sheet.append(["a", 1])
    sheet.append(["b", 2])
    sheet.add_table(Table(displayName="T1", ref="A1:B3"))
    sheet["D1"] = "=SUM(T1[Amt])"
    sheet["D2"] = "='[Budget.xlsx]Revenue'!B4"
    book.defined_names["Rate"] = DefinedName("Rate", attr_text="[1]Inputs!$B$2")
    book.save(workbook)

    snapshot = read_workbook(workbook)
    assert set(snapshot.external_references) == {"Sales!D2", "name:Rate"}


# --- #70: array and data-table formulas ------------------------------------


def test_formula_text_handles_array_and_data_table_formulas():
    assert formula_text("=SUM(A1:A2)", "f") == "=SUM(A1:A2)"
    assert formula_text("=D13/D2-1", "s") is None
    assert formula_text("text", "s") is None
    assert formula_text(42, "n") is None
    assert formula_text(ArrayFormula("E1:E2", "=B2:B3*2"), "f") == "=B2:B3*2"
    assert formula_text(DataTableFormula("C3:D4", r1="A1", r2="A2"), "f") == "=TABLE(A1,A2)"


def _array_workbook(path: Path, anchor: object) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Calc"
    sheet["B2"] = 1
    sheet["B3"] = 2
    sheet["E1"] = anchor
    book.save(path)


def test_replacing_an_array_formula_with_a_number_fails(tmp_path: Path):
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    _array_workbook(before, ArrayFormula("E1:E2", "=B2:B3*2"))
    _array_workbook(after, 2)
    rules = {"must_be_formula": ["Calc!E1"]}
    assert compare_workbooks(before, before, rules=rules)["outcome"] != "FAIL"

    report = compare_workbooks(before, after, rules=rules)
    assert report["outcome"] == "FAIL"
    assert ("formula_replaced", "Calc!E1") in _kinds(report)
    assert ("rule_failed", "Calc!E1") in _kinds(report)


def test_array_to_ordinary_formula_is_a_formula_change(tmp_path: Path):
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    _array_workbook(before, ArrayFormula("E1:E1", "=B2*2"))
    _array_workbook(after, "=B2*2")
    report = compare_workbooks(before, after)
    assert [f["location"] for f in report["findings"] if f["kind"] == "formula_changed"] == [
        "Calc!E1"
    ]


# --- #71: chartsheets --------------------------------------------------------


def test_workbook_with_a_chartsheet_is_compared(tmp_path: Path):
    workbook = tmp_path / "Charted.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet["A1"] = 1
    sheet["A2"] = 2
    sheet["A3"] = "=SUM(A1:A2)"
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=1, min_row=1, max_row=2))
    book.create_chartsheet("Chart").add_chart(chart)
    book.save(workbook)

    snapshot = read_workbook(workbook)
    assert snapshot.sheets == ["Data"]
    assert len(snapshot.cells) == 3
    assert compare_workbooks(workbook, workbook)["outcome"] == "PASS"


# --- #80: paths with an apostrophe -------------------------------------------


def test_path_with_an_apostrophe(tmp_path: Path):
    root = tmp_path / "O'Neil Forecasts"
    root.mkdir()
    before, after = root / "Q4 Forecast.xlsx", root / "Q4 Forecast (edited).xlsx"
    _forecast(before)
    _forecast(after, total=412000)
    report = compare_workbooks(before, after)
    assert report["outcome"] == "FAIL"
    assert _kinds(report) == [("formula_replaced", "Revenue!B4")]
