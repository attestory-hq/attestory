"""Rules removed since the previous audit, and unsupported guardrails (#76)."""

from pathlib import Path

import openpyxl
import yaml

from attestory.engine import commit_file, init_workspace


def _rules(root: Path, rules: dict) -> None:
    (root / ".attestory" / "rules.yaml").write_text(
        yaml.safe_dump(rules), encoding="utf-8"
    )


def _workbook(path: Path, value: int) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Data"
    sheet["A1"] = value
    book.save(path)


def test_default_rules_have_no_guardrails(tmp_path: Path):
    init_workspace(tmp_path)
    config = yaml.safe_load(
        (tmp_path / ".attestory" / "rules.yaml").read_text(encoding="utf-8")
    )
    assert "guardrails" not in config


def test_guardrails_settings_are_reported_as_unsupported(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(tmp_path, {"guardrails": {"flag_excel_errors": False}})
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1)
    record = commit_file(tmp_path, workbook)["record"]
    notes = [c for c in record["required_checks"] if c["check"] == "guardrails"]
    assert notes and notes[0]["status"] == "unsupported"
    assert notes[0]["required"] is False


def test_removing_a_rule_is_reported(tmp_path: Path):
    init_workspace(tmp_path)
    _rules(
        tmp_path,
        {
            "assertions": [{"location": "Data!A1", "min_value": 0}],
            "must_be_formula": [],
        },
    )
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1)
    commit_file(tmp_path, workbook)
    _workbook(workbook, 2)
    assert commit_file(tmp_path, workbook)["record"]["audit_status"] == "PASS"

    _rules(tmp_path, {"assertions": [], "must_be_formula": []})
    _workbook(workbook, 3)
    record = commit_file(tmp_path, workbook)["record"]
    assert record["audit_status"] == "INCOMPLETE"
    finding = next(
        f for f in record["incomplete_findings"] if f["rule"] == "ruleset_change"
    )
    assert "Data!A1" in finding["reason"]


def test_adding_a_rule_is_not_reported(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1)
    commit_file(tmp_path, workbook)
    _rules(tmp_path, {"assertions": [{"location": "Data!A1", "min_value": 0}]})
    _workbook(workbook, 2)
    record = commit_file(tmp_path, workbook)["record"]
    assert record["audit_status"] == "PASS"


def test_recommitting_does_not_clear_a_removed_rule(tmp_path: Path):
    # The removed rule is compared with the baseline, which an INCOMPLETE
    # audit doesn't replace, so committing again can't make it disappear.
    from attestory.engine import approve_baseline

    init_workspace(tmp_path)
    _rules(tmp_path, {"assertions": [{"location": "Data!A1", "min_value": 0}]})
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1)
    commit_file(tmp_path, workbook)
    _workbook(workbook, 2)
    assert commit_file(tmp_path, workbook)["record"]["audit_status"] == "PASS"

    _rules(tmp_path, {"assertions": []})
    for value in (3, 4):
        _workbook(workbook, value)
        record = commit_file(tmp_path, workbook)["record"]
        assert record["audit_status"] == "INCOMPLETE"
        assert "ruleset_change" in {f["rule"] for f in record["incomplete_findings"]}

    approve_baseline(tmp_path, workbook)
    _workbook(workbook, 5)
    record = commit_file(tmp_path, workbook)["record"]
    assert "ruleset_change" not in {f["rule"] for f in record["incomplete_findings"]}
    assert record["audit_status"] == "PASS"
