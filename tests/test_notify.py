"""attestory notify and attestory.notify_app: check an edit, and tell the desktop
app about it through its inbox folder (docs/JSON.md, "Desktop app request")."""

import datetime as dt
import json
import os
import sys
from pathlib import Path

import openpyxl
import pytest
from typer.testing import CliRunner

import attestory
from attestory import notify
from attestory.cli import app

runner = CliRunner()


def _forecast(path: Path, total: object = "=SUM(B2:B3)", b2: object = 250000) -> Path:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = b2
    sheet["B3"] = 162000
    sheet["B4"] = total
    book.save(path)
    return path


@pytest.fixture
def app_dir(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "app"
    monkeypatch.setenv("ATTESTORY_APP_DIR", str(folder))
    return folder


def _heartbeat(folder: Path, age: float = 5) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=age)
    (folder / "app-running.json").write_text(json.dumps({
        "format_version": 1,
        "updated_at": at.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "version": "0.1.0",
        "pid": 1,
    }))


def _requests(folder: Path) -> list[dict]:
    inbox = folder / "inbox"
    if not inbox.exists():
        return []
    return [json.loads(p.read_text()) for p in sorted(inbox.iterdir()) if p.is_file()]


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    return {
        "before": _forecast(tmp_path / "before.xlsx"),
        "edited": _forecast(tmp_path / "edited.xlsx", b2=260000),
        "hardcoded": _forecast(tmp_path / "hardcoded.xlsx", total=412000),
    }


def _run(*args) -> tuple[int, str]:
    result = runner.invoke(app, ["notify", *map(str, args)])
    return result.exit_code, " ".join(result.output.split())


# ------------------------------------------------------------------ the app's folder


def test_the_app_folder_is_tauris_app_data_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("ATTESTORY_APP_DIR", raising=False)
    home = Path.home()
    if sys.platform == "win32":
        assert notify.app_dir() == Path(os.environ["APPDATA"]) / "io.github.attestory-hq.attestory"
    elif sys.platform == "darwin":
        assert notify.app_dir() == home / "Library/Application Support/io.github.attestory-hq.attestory"
    else:
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
        assert notify.app_dir() == home / ".local/share/io.github.attestory-hq.attestory"
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
        assert notify.app_dir() == tmp_path / "io.github.attestory-hq.attestory"
    monkeypatch.setenv("ATTESTORY_APP_DIR", str(tmp_path / "x"))
    assert notify.app_dir() == tmp_path / "x"


def test_the_app_counts_as_running_for_90_seconds_after_its_heartbeat(app_dir):
    assert not notify.app_running(), "no heartbeat"
    _heartbeat(app_dir, age=5)
    assert notify.app_running()
    _heartbeat(app_dir, age=85)
    assert notify.app_running()
    _heartbeat(app_dir, age=95)
    assert not notify.app_running()
    for bad in ("", "{", '{"updated_at": 5}', '{"updated_at": "2026-12-08T10:00:00"}', "[]"):
        (app_dir / "app-running.json").write_text(bad)
        assert not notify.app_running(), bad


# ------------------------------------------------------------------ the command


def test_with_the_app_running_the_request_is_sent(app_dir, files):
    _heartbeat(app_dir)
    code, output = _run(files["edited"], "--before", files["before"], "--source", "claude")
    assert code == 0
    assert output.startswith(f"PASS {files['edited']} (compared with {files['before']})")
    assert output.endswith("Sent to the Attestory app.")
    [request] = _requests(app_dir)
    assert request["format_version"] == 1
    assert request["after"] == str(files["edited"].resolve())
    assert request["before"] == str(files["before"].resolve())
    assert request["source"] == "claude"
    assert "change_list" not in request
    created = dt.datetime.fromisoformat(request["created_at"])
    assert abs(dt.datetime.now(dt.UTC) - created) < dt.timedelta(minutes=1)
    assert request["created_at"].endswith("Z")


def test_without_the_app_the_result_is_printed_and_nothing_sent(app_dir, files):
    code, output = _run(files["hardcoded"], "--before", files["before"])
    assert code == 1
    assert output.startswith("FAIL")
    assert output.endswith("The Attestory app isn't running: nothing sent.")
    assert _requests(app_dir) == []
    assert not (app_dir / "inbox").exists()
    # A stale heartbeat is the same as none.
    _heartbeat(app_dir, age=600)
    assert _run(files["edited"], "--before", files["before"])[1].endswith("nothing sent.")
    assert _requests(app_dir) == []


def test_json_is_compares_report_with_sent_to_app(app_dir, files):
    result = runner.invoke(app, ["notify", str(files["hardcoded"]), "--before", str(files["before"]), "--json"])
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["outcome"] == "FAIL" and data["sent_to_app"] is False
    compared = attestory.compare_workbooks(files["before"], files["hardcoded"])
    assert {k: v for k, v in data.items() if k != "sent_to_app"} == compared

    _heartbeat(app_dir)
    data = json.loads(runner.invoke(app, ["notify", str(files["edited"]), "--before", str(files["before"]), "--json"]).output)
    assert data["sent_to_app"] is True
    assert len(_requests(app_dir)) == 1


def test_without_before_it_lints(app_dir, files, tmp_path):
    _heartbeat(app_dir)
    misaligned = tmp_path / "Sales.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    for row, (region, amount) in enumerate([("North", 1), ("South", 2), ("North", 3), ("East", 4)], start=2):
        sheet[f"A{row}"], sheet[f"B{row}"] = region, amount
    sheet["D2"] = '=SUMIFS(B3:B6,A2:A5,"North")'
    book.save(misaligned)
    result = runner.invoke(app, ["notify", str(misaligned), "--json"])
    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data == {**attestory.lint_workbook(misaligned), "sent_to_app": True}
    [request] = _requests(app_dir)
    assert "before" not in request and request["source"] == "agent"

    code, output = _run(files["edited"])
    assert code == 0
    assert output.startswith(f"PASS {files['edited']}")


def test_a_change_list_goes_inside_the_request(app_dir, files, tmp_path):
    _heartbeat(app_dir)
    change_list = tmp_path / "requests.yaml"
    change_list.write_text(
        "requests:\n  - id: 1\n    request: Raise B2\n    covers: Revenue!B2\n    batch: 2026-12-08\n"
    )
    code, _ = _run(files["edited"], "--before", files["before"], "--change-list", change_list)
    assert code == 0
    [request] = _requests(app_dir)
    assert request["change_list"] == {
        "requests": [{"id": 1, "request": "Raise B2", "covers": "Revenue!B2", "batch": "2026-12-08"}]
    }


@pytest.mark.parametrize("make_args", [
    lambda f, t: [t / "missing.xlsx", "--before", f["before"]],
    lambda f, t: [f["edited"], "--before", t / "missing.xlsx"],
    lambda f, t: [t / "notes.txt"],
    lambda f, t: [f["edited"], "--change-list", t / "requests.yaml"],
    lambda f, t: [f["edited"], "--before", f["before"], "--change-list", t / "missing.yaml"],
])
def test_a_check_that_cant_run_exits_2_and_sends_nothing(app_dir, files, tmp_path, make_args):
    _heartbeat(app_dir)
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "requests.yaml").write_text("requests: []\n")
    args = make_args(files, tmp_path)
    code, _ = _run(*args)
    assert code == 2
    result = runner.invoke(app, ["notify", *map(str, args), "--json"])
    assert result.exit_code == 2
    assert "error" in json.loads(result.output)
    assert _requests(app_dir) == []


def test_requests_are_written_whole_under_a_hidden_name_first(app_dir, files, monkeypatch):
    request = notify.build_request(files["edited"], files["before"], source="script")
    seen = []
    real_replace = os.replace

    def watching_replace(src, dst):
        seen.append((Path(src).name, Path(dst).name, json.loads(Path(src).read_text())))
        return real_replace(src, dst)

    monkeypatch.setattr(notify.os, "replace", watching_replace)
    written = notify.write_request(request)
    [(temporary, final, content)] = seen
    assert temporary.startswith(".") and temporary.endswith(".partial"), "the app skips names starting with ."
    assert final == written.name and final.endswith(".json") and not final.startswith(".")
    assert content == request
    assert [p.name for p in (app_dir / "inbox").iterdir()] == [final]


def test_a_failed_rename_leaves_nothing_behind(app_dir, files, monkeypatch):
    def failing_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(notify.os, "replace", failing_replace)
    with pytest.raises(OSError):
        notify.write_request(notify.build_request(files["edited"]))
    assert list((app_dir / "inbox").iterdir()) == []


# ------------------------------------------------------------------ notify_app


def test_notify_app_says_whether_the_app_was_told(app_dir, files):
    assert attestory.notify_app(files["edited"], before=files["before"]) is False
    assert _requests(app_dir) == []
    _heartbeat(app_dir)
    assert attestory.notify_app(files["edited"], before=files["before"], source="claude") is True
    assert attestory.notify_app(files["edited"], change_list=None) is True
    sent = _requests(app_dir)
    assert len(sent) == 2
    assert {r["source"] for r in sent} == {"claude", "agent"}
    # A mapping is a change list too.
    assert attestory.notify_app(files["edited"], before=files["before"], change_list={"requests": []}) is True


def test_notify_app_checks_its_arguments_even_without_the_app(app_dir, files, tmp_path):
    with pytest.raises(FileNotFoundError):
        attestory.notify_app(tmp_path / "missing.xlsx")
    (tmp_path / "notes.txt").write_text("x")
    with pytest.raises(attestory.WorkbookReadError):
        attestory.notify_app(tmp_path / "notes.txt")
    with pytest.raises(ValueError, match="needs --before"):
        attestory.notify_app(files["edited"], change_list={"requests": []})


def test_notify_app_returns_false_when_the_inbox_cant_be_written(app_dir, files, monkeypatch):
    _heartbeat(app_dir)

    def failing_write(*args, **kwargs):
        raise OSError("read-only")

    monkeypatch.setattr(notify, "write_request", failing_write)
    assert attestory.notify_app(files["edited"]) is False
