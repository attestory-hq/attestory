"""Rules (must_be_formula, assertions) given to compare: scoping, Excel-style
references and sheet-scoped names (#72)."""

from pathlib import Path

import openpyxl
import pytest
import yaml
from openpyxl.workbook.defined_name import DefinedName

from attestory import compare_workbooks
from attestory.core.locations import normalize_cell


def _workbook(path: Path, sheet: str = "Revenue", total: object = "=SUM(B2:B3)") -> Path:
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = sheet
    ws["B2"] = 1
    ws["B3"] = 2
    ws["B4"] = total
    book.save(path)
    return path


def _rule_findings(report: dict) -> list[tuple[str, str]]:
    return sorted(
        (item["kind"], item["location"])
        for item in report["findings"]
        if item["kind"] in {"rule_failed", "rule_not_checked"}
    )


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("Revenue!B4", "Revenue!B4"),
        ("Revenue!$B$4", "Revenue!B4"),
        ("revenue!b4", "revenue!B4"),
        ("'Q4 Plan'!$A$3", "Q4 Plan!A3"),
        ("'Bob''s Plan'!C7", "Bob's Plan!C7"),
        ("Total", None),
        ("'Q4 Plan'!Total", None),
        ("Revenue!B0", None),
    ],
)
def test_normalize_cell(reference: str, expected: str | None):
    assert normalize_cell(reference) == expected


def test_rules_are_read_from_a_yaml_file(tmp_path: Path):
    before = _workbook(tmp_path / "before.xlsx")
    after = _workbook(tmp_path / "after.xlsx", total=3)
    rules = tmp_path / "rules.yaml"
    rules.write_text(
        yaml.safe_dump({
            "version": 1,
            "must_be_formula": ["Revenue!B4"],
            "assertions": [{"location": "Revenue!B2", "max_value": 0}],
            "business_rules": ["Notes like these are ignored."],
        }),
        encoding="utf-8",
    )
    report = compare_workbooks(before, after, rules=rules)
    assert report["outcome"] == "FAIL"
    assert _rule_findings(report) == [
        ("rule_failed", "Revenue!B2"),
        ("rule_failed", "Revenue!B4"),
    ]


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("must_be_formulas: [Revenue!B4]\n", "Unknown key in the rules: must_be_formulas"),
        ("- Revenue!B4\n", "must be a YAML mapping"),
        ("must_be_formula: [\n", "isn't valid YAML"),
    ],
)
def test_invalid_rules_files_are_rejected(tmp_path: Path, contents: str, message: str):
    workbook = _workbook(tmp_path / "Model.xlsx")
    rules = tmp_path / "rules.yaml"
    rules.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        compare_workbooks(workbook, workbook, rules=rules)


def test_deleting_the_sheet_still_fails(tmp_path: Path):
    before = _workbook(tmp_path / "before.xlsx")
    after = _workbook(tmp_path / "after.xlsx", sheet="Costs")
    report = compare_workbooks(before, after, rules={"must_be_formula": ["Revenue!B4"]})
    assert report["outcome"] == "FAIL"
    assert ("rule_failed", "Revenue!B4") in _rule_findings(report)


def test_file_key_scopes_a_rule(tmp_path: Path):
    rules = {
        "must_be_formula": [{"location": "Revenue!B4", "file": "Q4_Forecast.xlsx"}],
        "assertions": [
            {"location": "Revenue!B2", "equals": 99, "file": "Q4_Forecast.xlsx"}
        ],
    }
    other = _workbook(tmp_path / "Other.xlsx", total=3)
    assert _rule_findings(compare_workbooks(other, other, rules=rules)) == []

    forecast = _workbook(tmp_path / "Q4_Forecast.xlsx", total=3)
    assert _rule_findings(compare_workbooks(forecast, forecast, rules=rules)) == [
        ("rule_failed", "Revenue!B2"),
        ("rule_failed", "Revenue!B4"),
    ]
    # Bytes have no name: filename= gives the one rules are matched against.
    data = forecast.read_bytes()
    report = compare_workbooks(data, data, rules=rules, filename="Q4_Forecast.xlsx")
    assert len(_rule_findings(report)) == 2
    assert _rule_findings(compare_workbooks(data, data, rules=rules, filename="Other.xlsx")) == []


def test_excel_style_references_resolve(tmp_path: Path):
    workbook = _workbook(tmp_path / "Plan.xlsx", sheet="Q4 Plan")
    rules = {
        "must_be_formula": ["'Q4 Plan'!$B$4", "'q4 plan'!b4"],
        "assertions": [{"location": "'Q4 Plan'!$B$2", "equals": 1}],
    }
    report = compare_workbooks(workbook, workbook, rules=rules)
    assert _rule_findings(report) == []
    assert report["outcome"] == "PASS"


def test_sheet_scoped_names_resolve(tmp_path: Path):
    workbook = tmp_path / "Plan.xlsx"
    book = openpyxl.Workbook()
    first = book.active
    first.title = "Q4 Plan"
    first["A1"] = 1
    first["A3"] = "=A1*2"
    first.defined_names["Total"] = DefinedName("Total", attr_text="'Q4 Plan'!$A$3")
    second = book.create_sheet("Q1 Plan")
    second["A3"] = 5
    second.defined_names["Total"] = DefinedName("Total", attr_text="'Q1 Plan'!$A$3")
    first.defined_names["OnlyHere"] = DefinedName("OnlyHere", attr_text="'Q4 Plan'!$A$1")
    book.save(workbook)
    rules = {
        "must_be_formula": ["'Q4 Plan'!Total", "Total"],
        "assertions": [{"location": "onlyhere", "equals": 1}],
    }

    report = compare_workbooks(workbook, workbook, rules=rules)
    # "Total" is defined on two sheets, so it can't be checked; the others are.
    assert _rule_findings(report) == [("rule_not_checked", "Total")]
    [unchecked] = [f for f in report["findings"] if f["kind"] == "rule_not_checked"]
    assert "sheet" in unchecked["explanation"].lower()
    assert report["outcome"] == "INCOMPLETE"


def test_external_defined_names_are_listed_not_checked(tmp_path: Path):
    # #92 reports names that point at another workbook; scoping names to
    # sheets (#72) must keep doing so for both kinds of names.
    workbook = tmp_path / "Model.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 1
    book.defined_names.add(DefinedName("Budget", attr_text="'[Budget.xlsx]Revenue'!$B$4"))
    sheet.defined_names.add(DefinedName("Local", attr_text="'[Budget.xlsx]Revenue'!$B$5"))
    book.save(workbook)

    report = compare_workbooks(workbook, workbook)
    assert any("other workbooks (2 references)" in item for item in report["not_inspected"])
    # Listed, without making the check incomplete.
    assert report["outcome"] == "PASS"
