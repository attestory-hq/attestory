"""Excel extraction correctness: #67, #69, #70, #71, #73, #80."""

import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
from openpyxl.worksheet.table import Table
from pptx import Presentation

from attestory.engine import commit_file, init_workspace
from attestory.parsers.excel import formula_text, has_external_reference


def _forecast(path: Path, total: object = "=SUM(B2:B3)") -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 200000
    sheet["B3"] = 212000
    sheet["B4"] = total
    workbook.save(path)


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
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    _set_dimension(workbook, "A1")
    first = commit_file(tmp_path, workbook)
    assert first["record"]["stats"]["populated_cells"] == 3

    _forecast(workbook, total=412000)
    _set_dimension(workbook, "A1")
    second = commit_file(tmp_path, workbook)
    assert second["record"]["audit_status"] == "FAIL"
    assert [item["location"] for item in second["diff"]["hardcode_overrides"]] == [
        "Revenue!B4"
    ]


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
    init_workspace(tmp_path)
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

    record = commit_file(tmp_path, workbook)["record"]
    external = {
        item["location"] for item in record["stats"]["unresolved_external_references"]
    }
    assert external == {"Sales!D2", "name:Rate"}


# --- #70: array and data-table formulas ------------------------------------


def test_formula_text_handles_array_and_data_table_formulas():
    assert formula_text("=SUM(A1:A2)") == "=SUM(A1:A2)"
    assert formula_text("text") is None
    assert formula_text(42) is None
    assert formula_text(ArrayFormula("E1:E2", "=B2:B3*2")) == "=B2:B3*2"
    assert formula_text(DataTableFormula("C3:D4", r1="A1", r2="A2")) == "=TABLE(A1,A2)"


def _array_workbook(path: Path, anchor: object) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Calc"
    sheet["B2"] = 1
    sheet["B3"] = 2
    sheet["E1"] = anchor
    book.save(path)


def test_replacing_an_array_formula_with_a_number_fails(tmp_path: Path):
    init_workspace(tmp_path)
    (tmp_path / ".attestory" / "rules.yaml").write_text(
        "must_be_formula:\n  - Calc!E1\n", encoding="utf-8"
    )
    workbook = tmp_path / "Array.xlsx"
    _array_workbook(workbook, ArrayFormula("E1:E2", "=B2:B3*2"))
    first = commit_file(tmp_path, workbook)["record"]
    assert first["rule_violations"] == []

    _array_workbook(workbook, 2)
    second = commit_file(tmp_path, workbook)
    assert second["record"]["audit_status"] == "FAIL"
    assert [item["location"] for item in second["diff"]["hardcode_overrides"]] == [
        "Calc!E1"
    ]


def test_array_to_ordinary_formula_is_a_formula_change(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Array.xlsx"
    _array_workbook(workbook, ArrayFormula("E1:E1", "=B2*2"))
    commit_file(tmp_path, workbook)

    _array_workbook(workbook, "=B2*2")
    second = commit_file(tmp_path, workbook)
    assert [item["location"] for item in second["diff"]["formula_changes"]] == [
        "Calc!E1"
    ]


# --- #71: chartsheets --------------------------------------------------------


def test_workbook_with_a_chartsheet_is_audited(tmp_path: Path):
    init_workspace(tmp_path)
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

    record = commit_file(tmp_path, workbook)["record"]
    assert record["stats"]["sheets"] == 1
    assert record["stats"]["populated_cells"] == 3


# --- #73: recalculation failure keeps structural failures --------------------


def test_failed_recalculation_keeps_must_be_formula_failures(
    tmp_path: Path, monkeypatch
):
    init_workspace(tmp_path)
    (tmp_path / ".attestory" / "rules.yaml").write_text(
        "must_be_formula:\n  - Revenue!B4\n", encoding="utf-8"
    )
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook, total=412000)
    monkeypatch.setattr("attestory.parsers.excel.shutil.which", lambda _: "soffice")

    def failing_soffice(command, **_kwargs):
        if "--version" in command:
            return SimpleNamespace(returncode=0, stdout="LibreOffice 24.8", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr("attestory.parsers.excel.subprocess.run", failing_soffice)
    record = commit_file(tmp_path, workbook, recalculate=True)["record"]
    assert record["audit_status"] == "FAIL"
    assert [item["rule"] for item in record["rule_violations"]] == ["must_be_formula"]
    assert any(
        item["rule"] == "recalculation" for item in record["incomplete_findings"]
    )


# --- #80: workspace paths with an apostrophe ---------------------------------


def test_workspace_path_with_an_apostrophe(tmp_path: Path):
    root = tmp_path / "O'Neil Forecasts"
    root.mkdir()
    init_workspace(root)
    workbook = root / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(root, workbook)

    _forecast(workbook, total=412000)
    second = commit_file(root, workbook)
    assert second["record"]["audit_status"] == "FAIL"
    assert len(second["diff"]["hardcode_overrides"]) == 1

    deck = root / "Deck.pptx"
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[6])
    presentation.save(deck)
    commit_file(root, deck)
    commit_file(root, deck)
