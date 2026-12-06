"""End-to-end regressions for common scripted-edit mistakes.

Each test compares a workbook with an edited copy and checks the outcome and
the finding a reviewer would act on.
"""

import shutil
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import openpyxl

from attestory import compare_workbooks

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


def _kinds(report: dict) -> dict[str, set[str]]:
    kinds: dict[str, set[str]] = {}
    for finding in report["findings"]:
        kinds.setdefault(finding["kind"], set()).add(finding["location"])
    return kinds


def _copy(tmp_path: Path) -> tuple[Path, Path]:
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    shutil.copyfile(before, after)
    return before, after


def test_values_only_save_of_an_excel_workbook_fails_as_hardcodes(tmp_path: Path):
    workbook = tmp_path / "before.xlsx"
    _forecast(workbook)
    _cache(workbook, "xl/worksheets/sheet1.xml", "B4", 412000)
    _cache(workbook, "xl/worksheets/sheet2.xml", "B1", 412000)
    before, after = _copy(tmp_path)

    _save_values_only(after)
    report = compare_workbooks(before, after)

    assert report["outcome"] == "FAIL"
    assert _kinds(report)["formula_replaced"] == {"Revenue!B4", "Summary!B1"}


def test_values_only_save_without_cached_results_fails_as_removed_formulas(tmp_path: Path):
    # openpyxl writes no cached results, so a values-only save blanks formulas.
    _forecast(tmp_path / "before.xlsx")
    before, after = _copy(tmp_path)

    _save_values_only(after)
    report = compare_workbooks(before, after)

    assert report["outcome"] == "FAIL"
    assert _kinds(report)["formula_removed"] == {"Revenue!B4", "Summary!B1"}


def test_renaming_a_sheet_with_openpyxl_fails_on_formulas_left_on_the_old_name(
    tmp_path: Path,
):
    # openpyxl renames the sheet but leaves =Revenue!B4 on the Summary sheet.
    # The rename itself is one finding, not every cell removed and re-added.
    _forecast(tmp_path / "before.xlsx")
    before, after = _copy(tmp_path)

    book = openpyxl.load_workbook(after)
    book["Revenue"].title = "Revenue_v2"
    book.save(after)
    report = compare_workbooks(before, after)

    assert report["outcome"] == "FAIL"
    kinds = _kinds(report)
    assert kinds["references_not_updated"] == {"Summary!B1"}
    assert kinds["sheet_renamed"] == {"Revenue_v2"}
    assert "formula_removed" not in kinds
