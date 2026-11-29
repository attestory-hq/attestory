"""Claude Code hooks cover Bash edits and report results to Claude (#68)."""

import json
from pathlib import Path

import openpyxl
from typer.testing import CliRunner

from attestory.cli import app
from attestory.engine import commit_file, init_workspace
from attestory.hooks import HOOK_MATCHER, register_tool_use_hooks

runner = CliRunner()


def _forecast(path: Path, total: object = "=SUM(B2:B3)") -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet["B2"] = 200000
    sheet["B3"] = 212000
    sheet["B4"] = total
    workbook.save(path)


def _hook(
    command: str, root: Path, tool: str, tool_use_id: str = "toolu_1", **tool_input
):
    event = {
        "session_id": "session",
        "cwd": str(root),
        "tool_name": tool,
        "tool_use_id": tool_use_id,
        "tool_input": tool_input or {"command": "python edit.py"},
    }
    return runner.invoke(app, [command], input=json.dumps(event))


def _history(root: Path) -> list[dict]:
    return json.loads(
        (root / ".attestory" / "history.json").read_text(encoding="utf-8")
    )["commits"]


def test_bash_edit_of_a_tracked_workbook_is_audited_and_fail_is_reported(
    tmp_path: Path,
):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)

    before = _hook("hook-pre-tool-use", tmp_path, "Bash")
    assert before.exit_code == 0, before.output
    _forecast(workbook, total=412000)  # the script's edit
    after = _hook("hook-post-tool-use", tmp_path, "Bash")

    assert after.exit_code == 0, after.output
    payload = json.loads(after.stdout)
    assert payload["decision"] == "block"
    assert "Q4_Forecast.xlsx: FAIL" in payload["reason"]
    assert "Revenue!B4" in payload["reason"]
    assert payload["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert len(_history(tmp_path)) == 2


def test_bash_command_that_creates_a_workbook_is_audited(tmp_path: Path):
    before = _hook("hook-pre-tool-use", tmp_path, "Bash", tool_use_id="toolu_new")
    assert before.exit_code == 0
    (tmp_path / "reports").mkdir()
    _forecast(tmp_path / "reports" / "New.xlsx")
    after = _hook("hook-post-tool-use", tmp_path, "Bash", tool_use_id="toolu_new")

    assert after.exit_code == 0, after.output
    payload = json.loads(after.stdout)
    assert "decision" not in payload
    assert "reports/New.xlsx: INCOMPLETE" in payload["hookSpecificOutput"][
        "additionalContext"
    ]


def test_bash_pre_hook_captures_files_changed_outside_any_hook(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)
    _forecast(workbook, total="=B2+B3")  # changed by something no hook saw

    result = _hook("hook-pre-tool-use", tmp_path, "Bash")
    assert result.exit_code == 0, result.output
    commits = _history(tmp_path)
    assert len(commits) == 2
    assert commits[1]["message"] == "Claude Code PreToolUse baseline"


def test_bash_without_supported_changes_is_silent(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    commit_file(tmp_path, workbook)
    ignored = tmp_path / "node_modules" / "pkg" / "fixture.csv"

    assert _hook("hook-pre-tool-use", tmp_path, "Bash").stdout == ""
    ignored.parent.mkdir(parents=True)
    ignored.write_text("a\n1\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    after = _hook("hook-post-tool-use", tmp_path, "Bash")
    assert after.exit_code == 0
    assert after.stdout == ""
    assert len(_history(tmp_path)) == 1


def test_write_edit_fail_is_reported_with_block_decision(tmp_path: Path):
    workbook = tmp_path / "Q4_Forecast.xlsx"
    _forecast(workbook)
    assert _hook(
        "hook-pre-tool-use", tmp_path, "Edit", file_path=str(workbook)
    ).exit_code == 0
    _forecast(workbook, total=412000)
    after = _hook("hook-post-tool-use", tmp_path, "Edit", file_path=str(workbook))

    assert after.exit_code == 0
    payload = json.loads(after.stdout)
    assert payload["decision"] == "block"
    assert "formula =SUM(B2:B3) was replaced by the value 412000" in payload["reason"]


def test_html_edits_are_audited(tmp_path: Path):
    page = tmp_path / "dashboard.html"
    page.write_text("<h1>ARR $412,000</h1>", encoding="utf-8")
    after = _hook("hook-post-tool-use", tmp_path, "Write", file_path=str(page))
    assert after.exit_code == 0
    assert "dashboard.html: PASS" in json.loads(after.stdout)["hookSpecificOutput"][
        "additionalContext"
    ]


def test_registration_upgrades_old_matchers_and_keeps_mixed_entries(tmp_path: Path):
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir()
    settings_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Write|Edit|MultiEdit",
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "attestory hook-pre-tool-use",
                                }
                            ],
                        }
                    ],
                    "PostToolUse": [
                        {
                            "matcher": "Write|Edit",
                            "hooks": [
                                {"type": "command", "command": "custom-lint"},
                                {
                                    "type": "command",
                                    "command": "attestory hook-post-tool-use",
                                },
                            ],
                        }
                    ],
                }
            }
        ),
        encoding="utf-8",
    )

    assert register_tool_use_hooks(tmp_path) == {
        "PreToolUse": True,
        "PostToolUse": False,
    }
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert settings["hooks"]["PreToolUse"][0]["matcher"] == HOOK_MATCHER
    assert settings["hooks"]["PostToolUse"][0]["matcher"] == "Write|Edit"
    assert register_tool_use_hooks(tmp_path) == {
        "PreToolUse": False,
        "PostToolUse": False,
    }


def test_bash_scan_skips_dependency_and_metadata_folders(tmp_path: Path):
    from attestory.cli import _supported_files_modified_since

    for folder in ("node_modules/pkg", ".venv/lib", ".git", "reports"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "Model.xlsx").write_bytes(b"x")
    (tmp_path / "Top.xlsx").write_bytes(b"x")

    found = _supported_files_modified_since(tmp_path, since=0)
    assert [p.relative_to(tmp_path).as_posix() for p in found] == [
        "Top.xlsx",
        "reports/Model.xlsx",
    ]
