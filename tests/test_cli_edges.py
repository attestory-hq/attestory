"""CLI and receipt rough edges (#90)."""

import json
from pathlib import Path

import openpyxl
import pytest
from typer.testing import CliRunner

from attestory.cli import app, generate_report
from attestory.engine import commit_file, init_workspace

runner = CliRunner()


def _workbook(path: Path, value: int, rows: int = 1) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Data"
    for row in range(1, rows + 1):
        sheet[f"A{row}"] = value + row
    book.save(path)


def test_commit_errors_are_reported_without_a_traceback(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "broken.xlsx").write_bytes(b"not a zip file")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.xlsx"
    _workbook(outside, 1)

    for target in ("broken.xlsx", str(outside), "notes.xlsm"):
        if target == "notes.xlsm":
            (tmp_path / target).write_bytes(b"")
        result = runner.invoke(app, ["commit", target])
        assert result.exit_code == 1, (target, result.output)
        assert "Could not audit" in result.output
        assert result.exception is None or isinstance(result.exception, SystemExit)


def test_historical_receipt_does_not_compare_the_current_file(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1)
    commit_file(tmp_path, workbook)
    _workbook(workbook, 2)
    commit_file(tmp_path, workbook)

    historical = generate_report(tmp_path, "Data.xlsx", version=1)
    assert historical["summary"]["workbook_match"] is None
    assert historical["summary"]["signature_valid"] is True
    latest = generate_report(tmp_path, "Data.xlsx")
    assert latest["summary"]["workbook_match"] is True


def test_pass_badge_is_green_even_with_review_notes(tmp_path: Path):
    init_workspace(tmp_path)
    page = tmp_path / "dashboard.html"
    script = '<script src="https://cdn.example.com/a.js"></script>'
    page.write_text(f"<h1>ARR $1</h1>{script}", encoding="utf-8")
    commit_file(tmp_path, page)
    page.write_text(f"<h1>ARR $2</h1>{script}", encoding="utf-8")
    record = commit_file(tmp_path, page)["record"]
    assert record["audit_status"] == "PASS"
    assert record["stats"]["external_references"] == 1

    # Receipts are for Excel workbooks only.
    with pytest.raises(ValueError, match="Receipts are for Excel workbooks"):
        generate_report(tmp_path, "dashboard.html")


def test_receipt_rows_are_capped(tmp_path: Path, monkeypatch):
    from attestory.core import receipt

    monkeypatch.setattr(receipt, "_LIMIT", 5)
    init_workspace(tmp_path)
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1, rows=8)
    commit_file(tmp_path, workbook)
    _workbook(workbook, 100, rows=8)
    commit_file(tmp_path, workbook)

    report = generate_report(tmp_path, "Data.xlsx")
    html = (tmp_path / report["path"]).read_text(encoding="utf-8")
    assert html.count("<b>Value changed</b>") == 5
    assert "Other changes (8)" in html and "And 3 more." in html
    assert report["summary"]["total_changes"] == 8


def test_log_handles_legacy_history_without_diff_summary(
    tmp_path: Path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    workbook = tmp_path / "Data.xlsx"
    _workbook(workbook, 1)
    commit_file(tmp_path, workbook)
    history_path = tmp_path / ".attestory" / "history.json"
    history = json.loads(history_path.read_text(encoding="utf-8"))
    del history["commits"][0]["diff_summary"]
    history_path.write_text(json.dumps(history), encoding="utf-8")

    result = runner.invoke(app, ["log", "Data.xlsx"])
    assert result.exit_code == 0, result.output
