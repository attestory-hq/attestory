"""Rule scoping, Excel-style references and sheet-scoped names (#72)."""

from pathlib import Path

import openpyxl
import pytest
import yaml
from openpyxl.workbook.defined_name import DefinedName

from attestory.engine import commit_file, init_workspace
from attestory.rules import normalize_cell_location


def _rules(root: Path, rules: dict) -> None:
    (root / ".attestory" / "rules.yaml").write_text(
        yaml.safe_dump(rules), encoding="utf-8"
    )


def _workbook(path: Path, sheet: str = "Revenue", total: object = "=SUM(B2:B3)"):
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = sheet
    ws["B2"] = 1
    ws["B3"] = 2
    ws["B4"] = total
    book.save(path)


def _violations(record: dict) -> list[tuple[str, str]]:
    return [(item["rule"], item["location"]) for item in record["rule_violations"]]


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
def test_normalize_cell_location(reference: str, expected: str | None):
    assert normalize_cell_location(reference) == expected


def test_rule_for_another_workbook_does_not_fail_this_one(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(tmp_path, {"must_be_formula": ["Revenue!B4"]})
    forecast = tmp_path / "Q4_Forecast.xlsx"
    _workbook(forecast)
    assert commit_file(tmp_path, forecast)["record"]["rule_violations"] == []

    budget = tmp_path / "Budget.xlsx"
    _workbook(budget, sheet="Costs")
    record = commit_file(tmp_path, budget)["record"]
    assert record["rule_violations"] == []
    assert any(
        check["status"] == "not_applicable" and "Q4_Forecast.xlsx" in check["reason"]
        for check in record["required_checks"]
    )


def test_unscoped_rule_typo_is_still_reported(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(tmp_path, {"must_be_formula": ["Reveune!B4"]})
    forecast = tmp_path / "Q4_Forecast.xlsx"
    _workbook(forecast)
    record = commit_file(tmp_path, forecast)["record"]
    assert _violations(record) == [("must_be_formula", "Reveune!B4")]


def test_deleting_the_sheet_still_fails(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(tmp_path, {"must_be_formula": ["Revenue!B4"]})
    other = tmp_path / "Other.xlsx"
    _workbook(other)
    commit_file(tmp_path, other)

    forecast = tmp_path / "Q4_Forecast.xlsx"
    _workbook(forecast)
    commit_file(tmp_path, forecast)
    _workbook(forecast, sheet="Renamed")
    record = commit_file(tmp_path, forecast)["record"]
    assert _violations(record) == [("must_be_formula", "Revenue!B4")]


def test_file_key_scopes_a_rule(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(
        tmp_path,
        {
            "must_be_formula": [{"location": "Revenue!B4", "file": "Q4_Forecast.xlsx"}],
            "assertions": [
                {"location": "Revenue!B2", "equals": 99, "file": "Q4_Forecast.xlsx"}
            ],
        },
    )
    other = tmp_path / "Other.xlsx"
    _workbook(other, total=3)
    assert commit_file(tmp_path, other)["record"]["rule_violations"] == []

    forecast = tmp_path / "Q4_Forecast.xlsx"
    _workbook(forecast, total=3)
    record = commit_file(tmp_path, forecast)["record"]
    assert sorted(_violations(record)) == [
        ("must_be_formula", "Revenue!B4"),
        ("numeric_assertion", "Revenue!B2"),
    ]


def test_excel_style_references_resolve(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(
        tmp_path,
        {
            "must_be_formula": ["'Q4 Plan'!$B$4", "'q4 plan'!b4"],
            "assertions": [{"location": "'Q4 Plan'!$B$2", "equals": 1}],
        },
    )
    workbook = tmp_path / "Plan.xlsx"
    _workbook(workbook, sheet="Q4 Plan")
    record = commit_file(tmp_path, workbook)["record"]
    assert record["rule_violations"] == []
    assert not any(
        finding["rule"] in {"must_be_formula", "numeric_assertion"}
        for finding in record["incomplete_findings"]
    )


def test_sheet_scoped_names_resolve(tmp_path: Path):
    init_workspace(tmp_path)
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
    first.defined_names["OnlyHere"] = DefinedName(
        "OnlyHere", attr_text="'Q4 Plan'!$A$1"
    )
    book.save(workbook)
    _rules(
        tmp_path,
        {
            "must_be_formula": ["'Q4 Plan'!Total", "Total"],
            "assertions": [{"location": "onlyhere", "equals": 1}],
        },
    )

    record = commit_file(tmp_path, workbook)["record"]
    assert record["rule_violations"] == []
    reasons = {
        finding["location"]: finding["reason"]
        for finding in record["incomplete_findings"]
    }
    assert "several sheets" in reasons["Total"]
    assert "'Q4 Plan'!Total" not in reasons
    assert "onlyhere" not in reasons


def test_external_defined_names_are_still_reported(tmp_path: Path):
    # #92 reports names that point at another workbook; scoping names to
    # sheets (#72) must keep doing so for both kinds of names.
    from openpyxl.workbook.defined_name import DefinedName

    from attestory.engine import commit_file, init_workspace

    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 1
    book.defined_names.add(DefinedName("Budget", attr_text="'[Budget.xlsx]Revenue'!$B$4"))
    sheet.defined_names.add(DefinedName("Local", attr_text="'[Budget.xlsx]Revenue'!$B$5"))
    book.save(workbook)

    record = commit_file(tmp_path, workbook)["record"]
    external = {item["location"] for item in record["stats"]["unresolved_external_references"]}
    assert external == {"name:Budget", "name:Revenue!Local"}
    # Listed, as the core lists them under "not inspected", without making
    # the audit incomplete.
    assert not [f for f in record["incomplete_findings"] if f["rule"] == "external_reference"]
