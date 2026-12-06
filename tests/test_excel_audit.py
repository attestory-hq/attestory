"""Excel edits checked end to end with compare: what each one reports."""

import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import openpyxl
import yaml
from openpyxl.workbook.defined_name import DefinedName
from typer.testing import CliRunner

from attestory import compare_workbooks, verify_excel_edit
from attestory.cli import app
from attestory.core.formulas import normalize_formula

runner = CliRunner()


def _build_labeled_workbook(path: Path, variant: str) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Revenue"
    ws["B2"] = 200000
    ws["B3"] = 212000
    if variant == "row_inserted":
        ws.insert_rows(3)
        ws["B5"] = "=SUM(B2:B3)"
        wb.defined_names.add(DefinedName("ForecastTotal", attr_text="Revenue!$B$5"))
    elif variant == "hardcoded":
        ws["B4"] = 412000
        wb.defined_names.add(DefinedName("ForecastTotal", attr_text="Revenue!$B$4"))
    elif variant == "uncached":
        ws["B4"] = "=ROUND(SUM(B2:B3),0)"  # ROUND isn't calculated by Attestory (#75)
        wb.defined_names.add(DefinedName("ForecastTotal", attr_text="Revenue!$B$4"))
    elif variant == "external":
        ws["B4"] = "='[Budget.xlsx]Revenue'!B4"
        wb.defined_names.add(DefinedName("ForecastTotal", attr_text="Revenue!$B$4"))
    else:
        ws["B4"] = "=SUM(B2:B3)"
        wb.defined_names.add(DefinedName("ForecastTotal", attr_text="Revenue!$B$4"))
    wb.save(path)


def _build_sample_workbook(
    path: Path, overwrite_total_with_hardcode: bool = False
) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Revenue"
    ws["A1"] = "Segment"
    ws["B1"] = "ARR"
    ws["A2"] = "Enterprise"
    ws["B2"] = 250000
    ws["A3"] = "Mid-Market"
    ws["B3"] = 162000
    ws["A4"] = "Total"

    if overwrite_total_with_hardcode:
        ws["B4"] = 428000
    else:
        ws["B4"] = "=SUM(B2:B3)"

    wb.save(path)


def _build_formula_workbook(path: Path, formula: str) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = formula
    sheet["B4"].number_format = "0.00"
    workbook.save(path)


def _remove_stored_cell(path: Path, cell_id: str) -> None:
    temp_path = path.with_suffix(".tmp.xlsx")
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with (
        zipfile.ZipFile(path) as source,
        zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(contents)
                for row in root.findall(f".//{namespace}row"):
                    for cell in row.findall(f"{namespace}c"):
                        if cell.attrib.get("r") == cell_id:
                            row.remove(cell)
                contents = ET.tostring(root, encoding="utf-8")
            target.writestr(item, contents)
    temp_path.replace(path)


def _set_cached_formula_value(path: Path, value: int) -> None:
    temp_path = path.with_suffix(".tmp.xlsx")
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with (
        zipfile.ZipFile(path) as source,
        zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(contents)
                cell = root.find(f".//{namespace}c[@r='B4']")
                cached_value = cell.find(f"{namespace}v")
                if cached_value is None:
                    cached_value = ET.SubElement(cell, f"{namespace}v")
                cached_value.text = str(value)
                contents = ET.tostring(root, encoding="utf-8")
            target.writestr(item, contents)
    temp_path.replace(path)


def _findings(report: dict, kind: str) -> list[dict]:
    return [finding for finding in report["findings"] if finding["kind"] == kind]


def _pair(tmp_path: Path, build, before_args: dict, after_args: dict) -> tuple[Path, Path]:
    before, after = tmp_path / "before.xlsx", tmp_path / "after.xlsx"
    build(before, **before_args)
    build(after, **after_args)
    return before, after


def test_hardcoded_formula_override_detected(tmp_path: Path):
    before, after = _pair(
        tmp_path, _build_sample_workbook, {}, {"overwrite_total_with_hardcode": True}
    )
    report = compare_workbooks(before, after)

    assert report["outcome"] == "FAIL"
    [override] = _findings(report, "formula_replaced")
    assert override["location"] == "Revenue!B4"
    assert override["before"]["formula"] == "=SUM(B2:B3)"
    assert override["after"] == {"value": 428000, "value_type": "number"}


def test_formula_normalization_preserves_literals_and_intersections():
    assert normalize_formula('=IF(A1="A B",SUM(B2:B3),0)') != normalize_formula(
        '=IF(A1="AB",SUM(B2:B3),0)'
    )
    assert normalize_formula("=SUM(B2:B3)") == normalize_formula(
        "=sum( B2:B3 )"
    )
    assert normalize_formula("=A1:B2 C3:D4") != normalize_formula("=A1:B2+C3:D4")


def test_formula_reference_change_is_reported_as_formula_edit(tmp_path: Path):
    before, after = _pair(
        tmp_path, _build_formula_workbook, {"formula": "=SUM(B2:B3)"}, {"formula": "=SUM(B2:B2)"}
    )
    report = compare_workbooks(before, after)

    [change] = [f for f in report["findings"] if f["location"] == "Revenue!B4"]
    assert change["before"]["formula"] == "=SUM(B2:B3)"
    assert change["after"]["formula"] == "=SUM(B2:B2)"
    # The edit API lists it with both results.
    result = verify_excel_edit(before.read_bytes(), after.read_bytes())
    assert result.diff["formula_changes"] == [
        {
            "location": "Revenue!B4",
            "old_formula": "=SUM(B2:B3)",
            "new_formula": "=SUM(B2:B2)",
            "old_val": "412",
            "new_val": "250",
        }
    ]


def test_formula_cleared_to_blank_is_reported_and_fails(tmp_path: Path):
    before = tmp_path / "before.xlsx"
    _build_formula_workbook(before, "=SUM(B2:B3)")
    edited = openpyxl.load_workbook(before)
    edited.active["B4"] = None  # keeps its number format, so the cell stays stored
    after = tmp_path / "after.xlsx"
    edited.save(after)

    result = runner.invoke(app, ["compare", str(before), str(after), "--json"])
    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert payload["outcome"] == "FAIL"
    assert [f["location"] for f in payload["findings"] if f["kind"] == "formula_removed"] == [
        "Revenue!B4"
    ]

    api = verify_excel_edit(before.read_bytes(), after.read_bytes())
    assert api.status == "FAIL"
    assert api.diff["formula_to_blanks"] == [
        {"location": "Revenue!B4", "formula": "=SUM(B2:B3)", "old_val": "412"}
    ]
    assert api.diff["missing_formula_cells"] == []
    assert "Formula deleted" in api.receipt_html


def test_missing_formula_cell_is_reported_separately(tmp_path: Path):
    before = tmp_path / "before.xlsx"
    _build_formula_workbook(before, "=SUM(B2:B3)")
    after = tmp_path / "after.xlsx"
    after.write_bytes(before.read_bytes())
    _remove_stored_cell(after, "B4")

    result = verify_excel_edit(before.read_bytes(), after.read_bytes())

    assert result.diff["formula_to_blanks"] == []
    assert result.diff["missing_formula_cells"] == [
        {"location": "Revenue!B4", "formula": "=SUM(B2:B3)", "old_val": "412"}
    ]
    assert result.status == "FAIL"


def test_modern_excel_calculation_errors_are_detected(tmp_path: Path):
    before = tmp_path / "before.xlsx"
    openpyxl.Workbook().save(before)
    workbook = openpyxl.Workbook()
    workbook.active["A1"] = "#SPILL!"
    workbook.active["A1"].data_type = "e"
    workbook.active["A2"] = "#CALC!"
    workbook.active["A2"].data_type = "e"
    after = tmp_path / "Errors.xlsx"
    workbook.save(after)
    receipt = tmp_path / "receipt.html"

    result = runner.invoke(
        app, ["compare", str(before), str(after), "--json", "--html-report", str(receipt)]
    )
    payload = json.loads(result.stdout)
    assert result.exit_code == 1
    assert {f["after"]["value"] for f in payload["findings"] if f["kind"] == "new_error"} == {
        "#SPILL!",
        "#CALC!",
    }
    html = receipt.read_text(encoding="utf-8")
    assert "#SPILL!" in html
    assert "#CALC!" in html


def _build_named_workbook(
    path: Path,
    *,
    metric_row: int,
    metric_name: str = "MetricTotal",
    named_range: str | None = None,
):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["A1"] = "Header"
    sheet[f"B{metric_row - 1}"] = 250
    sheet[f"B{metric_row}"] = f"=SUM(B{metric_row - 1}:B{metric_row - 1})"
    workbook.defined_names.add(
        DefinedName(metric_name, attr_text=named_range or f"'Revenue'!$B${metric_row}")
    )
    if named_range is None:
        workbook.defined_names.add(
            DefinedName(
                "MetricValue",
                attr_text=f"'Revenue'!$B${metric_row - 1}",
            )
        )
    workbook.save(path)


def _rule_findings(report: dict) -> dict[str, dict]:
    return {
        finding["location"]: finding
        for finding in report["findings"]
        if finding["kind"] in {"rule_failed", "rule_not_checked"}
    }


def test_named_range_moves_with_row_insertion(tmp_path: Path):
    before, after = _pair(tmp_path, _build_named_workbook, {"metric_row": 4}, {"metric_row": 5})
    rules = {
        "must_be_formula": ["MetricTotal"],
        "assertions": [{"location": "MetricValue", "equals": 250}],
    }
    assert _rule_findings(compare_workbooks(before, before, rules=rules)) == {}
    assert _rule_findings(compare_workbooks(before, after, rules=rules)) == {}


def test_named_range_missing_ambiguous_and_coordinate_rules(tmp_path: Path):
    workbook = tmp_path / "Revenue.xlsx"
    _build_named_workbook(
        workbook,
        metric_row=4,
        metric_name="AmbiguousMetric",
        named_range="'Revenue'!$B$3:$B$4",
    )
    rules = {
        "must_be_formula": ["MissingMetric", "AmbiguousMetric", "Revenue!B4"],
        "assertions": [{"location": "MissingMetric", "equals": 250}],
    }

    report = compare_workbooks(workbook, workbook, rules=rules)

    findings = _rule_findings(report)
    assert set(findings) == {"MissingMetric", "AmbiguousMetric"}
    assert {f["kind"] for f in findings.values()} == {"rule_not_checked"}
    assert "no cell or name called 'MissingMetric'" in findings["MissingMetric"]["explanation"]
    assert "AmbiguousMetric" in findings["AmbiguousMetric"]["explanation"]
    assert report["outcome"] == "INCOMPLETE"


def test_uncached_formula_cannot_pass_numeric_assertion(tmp_path: Path):
    workbook = tmp_path / "Revenue.xlsx"
    _build_formula_workbook(workbook, "=ROUND(SUM(B2:B3),0)")
    rules = {"assertions": [{"location": "Revenue!B4", "equals": 412}]}

    report = compare_workbooks(workbook, workbook, rules=rules)

    assert [f["kind"] for f in _rule_findings(report).values()] == ["rule_not_checked"]
    assert report["outcome"] == "INCOMPLETE"


def test_uncached_formula_the_edit_reaches_is_incomplete(tmp_path: Path):
    before = tmp_path / "before.xlsx"
    _build_sample_workbook(before)
    # ROUND isn't calculated by Attestory (#75), so its result stays missing.
    book = openpyxl.load_workbook(before)
    book["Revenue"]["B4"] = "=ROUND(SUM(B2:B3),0)"
    after = tmp_path / "after.xlsx"
    book.save(after)
    receipt = tmp_path / "receipt.html"

    result = runner.invoke(
        app, ["compare", str(before), str(after), "--html-report", str(receipt)]
    )

    assert result.exit_code == 3, result.output
    assert "INCOMPLETE" in result.output
    html = receipt.read_text(encoding="utf-8")
    assert "INCOMPLETE" in html
    assert "Formulas without calculated results" in html


def test_cross_file_checks_are_incomplete(tmp_path: Path):
    workbook = tmp_path / "Model.xlsx"
    wb = openpyxl.Workbook()
    wb.active.title = "Revenue"
    wb.active["B4"] = 412
    wb.save(workbook)
    rules = {
        "cross_file_checks": [
            {
                "file_a": "Model.xlsx",
                "file_b": "actuals.xlsx",
                "metric_a": {"location": "Revenue!B4"},
                "metric_b": {"location": "Revenue!B4"},
            }
        ]
    }

    report = compare_workbooks(workbook, workbook, rules=rules)

    assert report["outcome"] == "INCOMPLETE"
    assert any(
        check["id"] == "cross_file_checks" and check["status"] == "incomplete"
        for check in report["checks"]
    )


def test_failed_check_keeps_incomplete_findings_in_json_and_receipt(tmp_path: Path):
    before, after = _pair(
        tmp_path, _build_sample_workbook, {}, {"overwrite_total_with_hardcode": True}
    )
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump({
            "must_be_formula": ["Revenue!B4"],
            "assertions": [{"location": "Missing!B4", "equals": 1}],
        }),
        encoding="utf-8",
    )
    receipt = tmp_path / "receipt.html"

    result = runner.invoke(
        app,
        ["compare", str(before), str(after), "--json", "--rules", str(rules),
         "--html-report", str(receipt)],
    )
    payload = json.loads(result.stdout)

    assert result.exit_code == 1
    assert payload["outcome"] == "FAIL"
    kinds = {f["kind"] for f in payload["findings"]}
    assert {"formula_replaced", "rule_failed"} <= kinds
    html = receipt.read_text(encoding="utf-8")
    assert "FAIL" in html and "Revenue!B4" in html


def test_labeled_excel_verification_corpus(tmp_path: Path):
    cases_path = (
        Path(__file__).parent
        / "fixtures"
        / "excel_verification"
        / "cases.yaml"
    )
    cases = yaml.safe_load(cases_path.read_text(encoding="utf-8"))["cases"]

    for case in cases:
        case_dir = tmp_path / case["id"]
        case_dir.mkdir()
        before, after = case_dir / "before.xlsx", case_dir / "Model.xlsx"
        _build_labeled_workbook(before, case["baseline"])
        _build_labeled_workbook(after, case["candidate"])

        report = compare_workbooks(before, after, rules=case["rules"])

        kinds = {finding["kind"] for finding in report["findings"]}
        assert report["outcome"] == case["expected_outcome"], case["id"]
        assert set(case["expected_findings"]) <= kinds, (case["id"], kinds)
        if case["id"] == "row_insertion_named_range":
            # The inserted row moves the total; it isn't a hardcode.
            assert "formula_replaced" not in kinds
        if case["id"] == "unresolved_external_reference":
            # Listed under "not inspected", without making the check incomplete
            # on its own: the assertion on the formula without a result does.
            assert any("other workbooks" in item for item in report["not_inspected"])
