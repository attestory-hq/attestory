"""A failed audit must never become the baseline for later audits (#64)."""

import io
import json
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest
from typer.testing import CliRunner

from attestory import verify_excel_edit
from attestory.cli import app
from attestory.engine import (
    approve_baseline,
    commit_file,
    init_workspace,
    snapshot_before,
)

runner = CliRunner()
COWORK_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins"
    / "claude-cowork"
    / "skills"
    / "attestory-cowork"
    / "scripts"
    / "workbook_audit.py"
)


def _forecast(path: Path, total: object = "=SUM(B2:B3)", b2: int = 250000) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = b2
    sheet["B3"] = 162000
    sheet["B4"] = total
    workbook.save(path)


def _values_only(path: Path, value: int) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = value
    workbook.save(path)


def test_recommitting_a_hardcoded_formula_keeps_failing(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    first = commit_file(tmp_path, workbook)["record"]
    assert first["baseline_eligible"] is True

    _forecast(workbook, total=412000)
    second = commit_file(tmp_path, workbook)
    assert second["record"]["audit_status"] == "FAIL"
    assert second["record"]["baseline_eligible"] is False

    third = commit_file(tmp_path, workbook)
    assert third["record"]["audit_status"] == "FAIL"
    assert third["record"]["baseline_version"] == 1
    assert third["record"]["baseline_sha256"] == first["sha256"]
    assert [item["location"] for item in third["diff"]["hardcode_overrides"]] == [
        "Revenue!B4"
    ]
    changelog = (tmp_path / ".attestory" / "changelog.md").read_text(encoding="utf-8")
    assert "Baseline:** not advanced" in changelog


def test_pass_advances_the_baseline(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Values.xlsx"
    _values_only(workbook, 1)
    commit_file(tmp_path, workbook)

    _values_only(workbook, 2)
    second = commit_file(tmp_path, workbook)["record"]
    assert second["audit_status"] == "PASS"
    assert second["baseline_eligible"] is True

    _values_only(workbook, 3)
    third = commit_file(tmp_path, workbook)
    assert third["record"]["baseline_version"] == 2
    assert third["diff"]["value_changes"] == [
        {"location": "Revenue!B2", "old_val": "2", "new_val": "3"}
    ]


def test_incomplete_audit_with_a_baseline_does_not_advance_it(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)

    _forecast(workbook, total="=B2+B3")
    second = commit_file(tmp_path, workbook)["record"]
    assert second["audit_status"] == "INCOMPLETE"
    assert second["baseline_eligible"] is False

    third = commit_file(tmp_path, workbook)
    assert third["record"]["baseline_version"] == 1
    assert len(third["diff"]["formula_changes"]) == 1


def test_pre_edit_capture_of_a_broken_file_does_not_become_the_baseline(
    tmp_path: Path,
):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)

    # Broken by a path that no hook saw (for example a Bash script).
    _forecast(workbook, total=412000)
    captured = snapshot_before(tmp_path, workbook)
    assert captured["captured"] is True
    assert captured["record"]["audit_status"] == "FAIL"

    after_edit = commit_file(tmp_path, workbook, message="post-edit")
    assert after_edit["record"]["audit_status"] == "FAIL"
    assert after_edit["record"]["baseline_version"] == 1


def test_first_good_audit_after_failures_becomes_the_baseline(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _forecast(workbook, total="#REF!")
    first = commit_file(tmp_path, workbook)["record"]
    assert first["audit_status"] == "FAIL"
    assert first["baseline_eligible"] is False

    _forecast(workbook)
    second = commit_file(tmp_path, workbook)["record"]
    assert second["baseline_version"] is None
    missing = [
        finding
        for finding in second["incomplete_findings"]
        if finding["rule"] == "missing_baseline"
    ]
    assert missing and "every earlier audit failed" in missing[0]["reason"]
    assert second["baseline_eligible"] is True

    _forecast(workbook, total=412000)
    third = commit_file(tmp_path, workbook)
    assert third["record"]["baseline_version"] == 2
    assert third["record"]["audit_status"] == "FAIL"


def test_approve_requires_force_for_a_failed_audit(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)
    _forecast(workbook, total=412000)
    commit_file(tmp_path, workbook)

    with pytest.raises(ValueError, match="--force"):
        approve_baseline(tmp_path, workbook)

    approved = approve_baseline(
        tmp_path, workbook, force=True, note="Total intentionally fixed"
    )
    assert approved["version"] == 2
    assert approved["approved_baseline"]["forced"] is True
    assert approved["approved_baseline"]["note"] == "Total intentionally fixed"

    later = commit_file(tmp_path, workbook)
    assert later["record"]["baseline_version"] == 2
    assert later["diff"]["hardcode_overrides"] == []
    history = json.loads(
        (tmp_path / ".attestory" / "history.json").read_text(encoding="utf-8")
    )
    assert history["commits"][1]["approved_baseline"]["forced"] is True
    changelog = (tmp_path / ".attestory" / "changelog.md").read_text(encoding="utf-8")
    assert "v2 approved as baseline" in changelog


def test_approve_cli(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)
    _forecast(workbook, total=412000)
    commit_file(tmp_path, workbook)

    refused = runner.invoke(app, ["approve", "Q4_Forecast.xlsx"])
    assert refused.exit_code == 1

    approved = runner.invoke(
        app, ["approve", "Q4_Forecast.xlsx", "--version", "2", "--force"]
    )
    assert approved.exit_code == 0, approved.stdout


def test_diff_and_report_use_the_audited_baseline(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)
    _forecast(workbook, total=412000)
    commit_file(tmp_path, workbook)
    commit_file(tmp_path, workbook)

    diff = runner.invoke(app, ["diff", "Q4_Forecast.xlsx", "--json"])
    assert diff.exit_code == 1
    payload = json.loads(diff.stdout)
    assert payload["status"] == "FAIL"
    assert [item["cell"] for item in payload["hardcoded_regressions"]] == [
        "Revenue!B4"
    ]

    report = runner.invoke(app, ["report", "Q4_Forecast.xlsx", "--json"])
    assert report.exit_code == 1
    summary = json.loads(report.stdout)["summary_stats"]
    assert summary["hardcode_overrides"] == 1
    assert summary["baseline_version"] == 1
    assert summary["baseline_eligible"] is False


def test_edit_and_verify_uses_the_supplied_original_even_with_findings():
    def workbook_bytes(total: object) -> bytes:
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Revenue"
        sheet["B2"] = 250000
        sheet["B3"] = 162000
        sheet["B4"] = total
        sheet["C1"] = "#REF!"
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()

    result = verify_excel_edit(
        workbook_bytes("=SUM(B2:B3)"),
        workbook_bytes(412000),
        filename="forecast.xlsx",
    )
    assert result.status == "FAIL"
    kinds = {finding["kind"] for finding in result.findings}
    assert "hardcode_override" in kinds
    assert not any(
        finding.get("rule") == "missing_baseline" for finding in result.findings
    )


def _cowork(*arguments: str) -> dict:
    completed = subprocess.run(
        [sys.executable, str(COWORK_SCRIPT), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    return json.loads(completed.stdout)


def test_cowork_cannot_restage_a_candidate_to_launder_it(tmp_path: Path):
    original = tmp_path / "Q4_Forecast.xlsx"
    _forecast(original)
    staged = _cowork("stage", str(original))
    candidate = Path(staged["candidate"])
    _forecast(candidate, total=412000)

    restaged = _cowork("stage", str(candidate))
    assert restaged["status"] == "INCOMPLETE"
    assert "cannot be staged again" in restaged["error"]


def test_cowork_rejects_a_baseline_from_another_staging(tmp_path: Path):
    original = tmp_path / "Q4_Forecast.xlsx"
    _forecast(original)
    first = _cowork("stage", str(original))
    candidate = Path(first["candidate"])
    _forecast(candidate, total=412000)

    other = tmp_path / "Other.xlsx"
    _forecast(other, total=412000)
    second = _cowork("stage", str(other))

    result = _cowork("audit", second["baseline"], str(candidate))
    assert result["status"] != "PASS"
    assert result["verified"] is False
    assert any(
        "not captured for this candidate" in item["reason"]
        for item in result["incomplete_findings"]
    )
