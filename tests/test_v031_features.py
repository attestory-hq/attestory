import json
import time
from pathlib import Path
from zipfile import BadZipFile

import openpyxl
import yaml
from typer.testing import CliRunner
from watchdog.events import FileMovedEvent

import attestory.watcher as watcher_module
from attestory.cli import app
from attestory.engine import commit_file, init_workspace, workspace_status
from attestory.watcher import (
    SnapshotEventHandler,
    is_ignored_path,
    snapshot_if_changed,
)

runner = CliRunner()




def _write_workbook(path: Path, amount: int = 250) -> None:
    workbook = openpyxl.Workbook()
    workbook.active["B4"] = amount
    workbook.save(path)


def test_status_lists_verified_and_rule_violating_files(tmp_path: Path, monkeypatch):
    init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".attestory" / "rules.yaml").write_text(
        yaml.safe_dump({"must_be_formula": ["Sheet!B4"]}), encoding="utf-8"
    )
    actuals_path = tmp_path / "Actuals.xlsx"
    workbook_path = tmp_path / "Q4_Forecast.xlsx"
    _write_workbook(actuals_path, "=100+150")  # a formula: passes the rule
    _write_workbook(workbook_path)  # a typed number: breaks it
    commit_file(tmp_path, actuals_path)  # first version: becomes the baseline
    workbook = openpyxl.load_workbook(actuals_path)
    workbook.active["A1"] = "Actuals"
    workbook.save(actuals_path)
    commit_file(tmp_path, actuals_path)  # an ordinary edit: PASS
    commit_file(tmp_path, workbook_path)

    result = runner.invoke(app, ["status"])

    assert result.exit_code == 0, result.stdout
    assert "Actuals.xlsx" in result.stdout
    assert "Q4_Forecast.xlsx" in result.stdout
    assert "PASS" in result.stdout
    assert "FAIL" in result.stdout
    assert "Open Errors / Rule Violations" in result.stdout


def test_watcher_ignores_noise_and_deduplicates_content(tmp_path: Path):
    assert is_ignored_path(Path("~$lock.xlsx"))
    assert is_ignored_path(Path(".attestory/history.csv"))
    assert is_ignored_path(Path("working.tmp"))
    assert is_ignored_path(Path("actuals.csv"))  # Attestory checks Excel workbooks only
    assert not is_ignored_path(Path("actuals.xlsx"))

    init_workspace(tmp_path)
    source = tmp_path / "actuals.xlsx"
    _write_workbook(source)
    first = snapshot_if_changed(tmp_path, source)
    assert first is not None
    assert first["record"]["version"] == 1
    assert snapshot_if_changed(tmp_path, source) is None

    _write_workbook(source, 500)
    second = snapshot_if_changed(tmp_path, source)
    assert second is not None
    assert second["record"]["version"] == 2


def test_watcher_retries_transient_read_then_snapshots_once(tmp_path: Path, monkeypatch):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _write_workbook(workbook)
    attempts = 0

    def transient_commit(root, path, message):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise BadZipFile("workbook is still being saved")
        return {"record": {"file": "Q4_Forecast.xlsx", "version": attempts}}

    monkeypatch.setattr(watcher_module, "commit_file", transient_commit)
    monkeypatch.setattr(watcher_module.time, "sleep", lambda _delay: None)

    result = snapshot_if_changed(
        tmp_path,
        workbook,
        retry_attempts=3,
        retry_delay=0.01,
    )

    assert result["record"]["version"] == 2
    assert attempts == 2


def test_watcher_move_destinations_schedule_one_snapshot(tmp_path: Path, monkeypatch):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    replacement = tmp_path / "Q4_Forecast.tmp"
    _write_workbook(replacement, 300)
    replacement.rename(workbook)
    scheduled_paths = []

    def fake_snapshot(root, path, retry_attempts, retry_delay):
        scheduled_paths.append(path)
        return {"record": {"file": "Q4_Forecast.xlsx", "version": 1}}

    monkeypatch.setattr(watcher_module, "snapshot_if_changed", fake_snapshot)
    commits = []
    handler = SnapshotEventHandler(
        tmp_path,
        debounce=0.01,
        on_commit=lambda result: commits.append(result),
    )

    handler.on_moved(FileMovedEvent(str(tmp_path / "Q4.tmp"), str(workbook)))

    deadline = time.monotonic() + 1
    while not scheduled_paths and time.monotonic() < deadline:
        time.sleep(0.01)

    handler.stop()
    assert scheduled_paths == [workbook.resolve()]
    assert len(commits) == 1


def test_watcher_exhausted_retries_preserve_history(tmp_path: Path, monkeypatch):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _write_workbook(workbook)
    baseline = commit_file(tmp_path, workbook)
    history_path = tmp_path / ".attestory" / "history.json"
    before = history_path.read_bytes()

    _write_workbook(workbook, amount=300)

    def locked_commit(root, path, message):
        raise PermissionError("workbook is locked")

    monkeypatch.setattr(watcher_module, "commit_file", locked_commit)
    monkeypatch.setattr(watcher_module.time, "sleep", lambda _delay: None)

    try:
        snapshot_if_changed(
            tmp_path,
            workbook,
            retry_attempts=3,
            retry_delay=0.01,
        )
    except PermissionError as error:
        assert str(error) == "workbook is locked"
    else:
        raise AssertionError("Expected exhausted retries to raise")

    assert history_path.read_bytes() == before
    assert len(json.loads(before)["commits"]) == 1
    assert json.loads(before)["commits"][0]["sha256"] == baseline["record"]["sha256"]


def test_nested_files_with_same_name_have_independent_history(tmp_path: Path):
    init_workspace(tmp_path)
    finance = tmp_path / "Finance" / "Forecast.xlsx"
    sales = tmp_path / "Sales" / "Forecast.xlsx"
    finance.parent.mkdir()
    sales.parent.mkdir()
    _write_workbook(finance)
    _write_workbook(sales, 900)

    finance_v1 = commit_file(tmp_path, finance)
    sales_v1 = commit_file(tmp_path, sales)

    assert finance_v1["record"]["file"] == "Finance/Forecast.xlsx"
    assert sales_v1["record"]["file"] == "Sales/Forecast.xlsx"
    assert finance_v1["record"]["snapshot"] != sales_v1["record"]["snapshot"]

    _write_workbook(finance, 300)
    finance_v2 = commit_file(tmp_path, finance)
    assert finance_v2["record"]["version"] == 2
    assert finance_v2["diff"]["total_changes"] == 1
    assert sales_v1["record"]["version"] == 1


def test_same_name_in_different_folders_has_distinct_snapshots(
    tmp_path: Path,
):
    init_workspace(tmp_path)
    (tmp_path / "east").mkdir()
    (tmp_path / "west").mkdir()
    east, west = tmp_path / "east" / "Forecast.xlsx", tmp_path / "west" / "Forecast.xlsx"
    _write_workbook(east)
    _write_workbook(west, 900)

    east_commit = commit_file(tmp_path, east)
    west_commit = commit_file(tmp_path, west)

    assert east_commit["record"]["artifact_key"] == "east/Forecast.xlsx"
    assert west_commit["record"]["artifact_key"] == "west/Forecast.xlsx"
    assert east_commit["record"]["snapshot"] != west_commit["record"]["snapshot"]
    assert Path(tmp_path / east_commit["record"]["snapshot"]).is_file()
    assert Path(tmp_path / west_commit["record"]["snapshot"]).is_file()


def test_legacy_history_is_preserved_and_flagged_for_review(tmp_path: Path):
    init_workspace(tmp_path)
    manifest_path = tmp_path / ".attestory" / "history.json"
    legacy_record = {
        "version": 1,
        "file": "Forecast.xlsx",
        "sha256": "abc123",
        "timestamp": "2024-01-01T00:00:00+00:00",
        "message": "legacy baseline",
        "snapshot": ".attestory/snapshots/Forecast_v1.parquet",
        "stats": {},
        "rule_violations": [],
        "diff_summary": {"total_changes": 0, "hardcode_overrides": 0},
    }
    manifest_path.write_text(
        json.dumps({"commits": [legacy_record]}), encoding="utf-8"
    )
    workbook = tmp_path / "Finance" / "Forecast.xlsx"
    workbook.parent.mkdir()
    _write_workbook(workbook)

    result = commit_file(tmp_path, workbook)
    history = json.loads(manifest_path.read_text(encoding="utf-8"))
    statuses = workspace_status(tmp_path)

    assert history["commits"][0]["file"] == "Forecast.xlsx"
    assert history["commits"][0]["identity_ambiguous"] is True
    assert result["record"]["version"] == 1
    assert result["record"]["file"] == "Finance/Forecast.xlsx"
    assert any(
        entry["file"] == "Forecast.xlsx" and entry["status"] == "INCOMPLETE"
        for entry in statuses
    )


def test_publish_workflow_is_valid_yaml():
    workflow_path = Path(__file__).parents[1] / ".github" / "workflows" / "publish.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    trigger = workflow.get("on", workflow.get(True))

    assert trigger["release"]["types"] == ["published"]
    assert workflow["jobs"]["pypi-publish"]["permissions"]["id-token"] == "write"
    assert workflow["jobs"]["pypi-publish"]["steps"][-1]["uses"].startswith(
        "pypa/gh-action-pypi-publish@"
    )
    assert workflow["jobs"]["pypi-publish"]["needs"] == "tests"
    assert workflow["jobs"]["tests"]["uses"] == "./.github/workflows/ci.yml"
