"""End-to-end regressions for common scripted-edit mistakes.

Each test commits a baseline and a mutated workbook and checks the outcome
and the finding a reviewer would act on.
"""

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import openpyxl

from attestory.engine import commit_file, init_workspace

NAMESPACE = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _forecast(path: Path) -> None:
    workbook = openpyxl.Workbook()
    revenue = workbook.active
    revenue.title = "Revenue"
    revenue["A2"], revenue["B2"] = "North", 200000
    revenue["A3"], revenue["B3"] = "South", 212000
    revenue["A4"], revenue["B4"] = "Total", "=SUM(B2:B3)"
    summary = workbook.create_sheet("Summary")
    summary["A1"], summary["B1"] = "Consolidated", "='Revenue'!B4"
    workbook.save(path)


def _cache(path: Path, sheet_xml: str, cell: str, value: int) -> None:
    """Write a cached result, as Excel does when it saves a workbook."""
    temp = path.with_suffix(".tmp.xlsx")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == sheet_xml:
                root = ET.fromstring(contents)
                element = root.find(f".//{NAMESPACE}c[@r='{cell}']")
                cached = element.find(f"{NAMESPACE}v")
                if cached is None:
                    cached = ET.SubElement(element, f"{NAMESPACE}v")
                cached.text = str(value)
                contents = ET.tostring(root, encoding="utf-8")
            target.writestr(item, contents)
    temp.replace(path)


def _save_values_only(path: Path) -> None:
    """The scripted mistake: load with data_only=True, then save."""
    openpyxl.load_workbook(path, data_only=True).save(path)


def _kinds(record: dict) -> dict[str, set[str]]:
    kinds: dict[str, set[str]] = {}
    for finding in record["findings"]:
        kinds.setdefault(finding["kind"], set()).add(finding["location"])
    return kinds


def test_values_only_save_of_an_excel_workbook_fails_as_hardcodes(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    _cache(workbook, "xl/worksheets/sheet1.xml", "B4", 412000)
    _cache(workbook, "xl/worksheets/sheet2.xml", "B1", 412000)
    commit_file(tmp_path, workbook)

    _save_values_only(workbook)
    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    assert _kinds(record)["hardcode_override"] == {"Revenue!B4", "Summary!B1"}


def test_values_only_save_without_cached_results_fails_as_removed_formulas(tmp_path: Path):
    # openpyxl writes no cached results, so a values-only save blanks formulas.
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)

    _save_values_only(workbook)
    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    kinds = _kinds(record)
    removed = kinds.get("missing_formula_cell", set()) | kinds.get("formula_to_blank", set())
    assert removed == {"Revenue!B4", "Summary!B1"}


def test_renaming_a_sheet_fails_on_its_formulas(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)

    book = openpyxl.load_workbook(workbook)
    book["Revenue"].title = "Revenue_v2"
    book.save(workbook)
    record = commit_file(tmp_path, workbook)["record"]

    assert record["audit_status"] == "FAIL"
    assert "Revenue!B4" in _kinds(record)["missing_formula_cell"]
