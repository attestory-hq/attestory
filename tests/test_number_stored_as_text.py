"""Numbers retyped as text must not pass unnoticed (#74).

Snapshots stored only each cell's value as a string, so 412000 and "412000"
looked identical, and numeric assertions accepted any text that float() could
parse, including "NaN" and "inf".
"""

import hashlib
import json
from pathlib import Path

import openpyxl
import pyarrow.parquet as pq
import pytest
import yaml
from typer.testing import CliRunner

from attestory.cli import app, generate_report
from attestory.core.values import looks_numeric
from attestory.engine import commit_file, init_workspace

runner = CliRunner()


def _save(path: Path, b2: object, a2: object = "North") -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["A2"] = a2
    sheet["B2"] = b2
    sheet["B3"] = 212000
    workbook.save(path)


def _audit(tmp_path: Path, before: dict, after: dict, rules: dict | None = None) -> dict:
    init_workspace(tmp_path)
    if rules is not None:
        (tmp_path / ".attestory" / "rules.yaml").write_text(yaml.safe_dump(rules))
    workbook = tmp_path / "Model.xlsx"
    _save(workbook, **before)
    commit_file(tmp_path, workbook)
    _save(workbook, **after)
    return commit_file(tmp_path, workbook)["record"]


@pytest.mark.parametrize("text", ["200000", "$200,000", "(200,000)", " 2.5e5 ", "−200000"])
def test_number_replaced_by_numeric_text_fails(tmp_path: Path, text: str):
    record = _audit(tmp_path, {"b2": 200000}, {"b2": text})

    assert record["audit_status"] == "FAIL"
    [violation] = record["rule_violations"]
    assert violation["rule"] == "number_stored_as_text"
    assert violation["location"] == "Revenue!B2"
    assert "SUM" in violation["description"]
    [change] = [f for f in record["findings"] if f["kind"] == "value_change"]
    assert (change["old_type"], change["new_type"]) == ("number", "text")


def test_identical_digits_as_text_are_a_change(tmp_path: Path):
    # The case that used to produce no diff at all.
    record = _audit(tmp_path, {"b2": 200000}, {"b2": "200000"})
    assert record["diff_summary"]["total_changes"] == 1


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ({"b2": 200000}, {"b2": 210000}),  # number edit
        ({"b2": 200000}, {"b2": "n/a"}),  # deliberate non-numeric text
        ({"b2": 200000}, {"b2": 200000, "a2": "2024"}),  # text label edit
        ({"b2": "200000"}, {"b2": "210000"}),  # was already text
    ],
)
def test_other_value_edits_do_not_fail(tmp_path: Path, before: dict, after: dict):
    record = _audit(tmp_path, before, after)
    assert record["audit_status"] != "FAIL"
    assert not record["rule_violations"]


@pytest.mark.parametrize("text", ["412000", "NaN", "inf", "1e9"])
def test_numeric_assertions_require_a_number(tmp_path: Path, text: str):
    rules = {"assertions": [{"location": "Revenue!B2", "min_value": 0}]}
    record = _audit(tmp_path, {"b2": "seed"}, {"b2": text}, rules)

    violations = [v for v in record["rule_violations"] if v["rule"] == "numeric_assertion"]
    assert violations
    assert violations[0]["actual"] == f"not a number: {text!r}"


def test_numeric_assertion_still_accepts_numbers(tmp_path: Path):
    rules = {"assertions": [{"location": "Revenue!B2", "min_value": 0}]}
    record = _audit(tmp_path, {"b2": 5}, {"b2": 7}, rules)
    assert not record["rule_violations"]


def test_snapshots_record_value_types(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _save(workbook, b2=200000)
    record = commit_file(tmp_path, workbook)["record"]
    rows = pq.read_table(tmp_path / record["snapshot"]).to_pylist()
    types = {row["cell_id"]: row["val_type"] for row in rows}
    assert types == {"A2": "text", "B2": "number", "B3": "number"}


def test_baseline_without_types_is_compared_as_before(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _save(workbook, b2=200000)
    first = commit_file(tmp_path, workbook)["record"]
    # Rewrite the baseline snapshot the way older versions stored it: no
    # value types, and no core snapshot in its metadata.
    snapshot = tmp_path / first["snapshot"]
    table = pq.read_table(snapshot)
    pq.write_table(table.drop(["val_type"]).replace_schema_metadata(None), snapshot)
    history = tmp_path / ".attestory" / "history.json"
    data = json.loads(history.read_text())
    for commit in data["commits"]:
        if commit["snapshot"] == first["snapshot"]:
            commit["snapshot_sha256"] = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    history.write_text(json.dumps(data))

    _save(workbook, b2="200000")
    record = commit_file(tmp_path, workbook)["record"]
    assert not record["rule_violations"]


def test_receipt_and_cli_diff_show_the_retyped_cell(tmp_path: Path, monkeypatch):
    _audit(tmp_path, {"b2": 200000}, {"b2": "200000"})
    report = generate_report(tmp_path, "Model.xlsx")
    html = (tmp_path / report["path"]).read_text(encoding="utf-8")
    assert "Number replaced by text" in html

    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["diff", "Model.xlsx"])
    assert "NUMBER AS TEXT" in result.output
    assert "Revenue!B2" in result.output


@pytest.mark.parametrize(
    ("text", "numeric"),
    [
        ("412000", True),
        ("412,000.50", True),
        ("$412,000", True),
        ("-5", True),
        ("(5)", True),
        ("12%", True),
        ("€1,234", True),
        ("n/a", False),
        ("", False),
        ("Q4", False),
        ("12 units", False),
        ("1,23", False),
        ("$", False),
    ],
)
def testlooks_numeric(text: str, numeric: bool):
    assert looks_numeric(text) is numeric


@pytest.mark.parametrize("location", ["Revenue!B2", "'Revenue'!$B$2", "revenue!b2"])
def test_numeric_assertions_require_a_number_for_excel_style_references(
    tmp_path: Path, location: str
):
    rules = {"assertions": [{"location": location, "min_value": 0}]}
    record = _audit(tmp_path, {"b2": 5}, {"b2": "412000"}, rules)

    violations = [v for v in record["rule_violations"] if v["rule"] == "numeric_assertion"]
    assert violations
    assert violations[0]["actual"] == "not a number: '412000'"
