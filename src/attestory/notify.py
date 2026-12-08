"""Telling the Attestory desktop app about an edit, through its inbox folder.

An agent or script that edited a workbook calls ``notify_app`` (or runs
``attestory notify``). If the desktop app is running, a request is written
into the app's ``inbox/`` folder and the app shows the edit compared with the
version before it, as a report and a notification. There are no sockets and
no network: the app and this module only share a folder. The request format
is in docs/JSON.md ("Desktop app request").

The app's folder is ``ATTESTORY_APP_DIR`` when set, else:

- Windows: ``%APPDATA%\\io.github.attestory-hq.attestory``
- macOS: ``~/Library/Application Support/io.github.attestory-hq.attestory``
- Linux: ``$XDG_DATA_HOME`` (or ``~/.local/share``) ``/io.github.attestory-hq.attestory``
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import uuid
from pathlib import Path

from attestory.core.workbook import WorkbookReadError

APP_IDENTIFIER = "io.github.attestory-hq.attestory"
REQUEST_FORMAT_VERSION = 1
HEARTBEAT_FILE = "app-running.json"
# The app writes its heartbeat every 30 seconds; older than this, it's not running.
HEARTBEAT_FRESH = dt.timedelta(seconds=90)

_EXCEL_SUFFIXES = (".xlsx", ".xlsm")


def app_dir() -> Path:
    """The desktop app's data folder (where its inbox and heartbeat are)."""
    override = os.environ.get("ATTESTORY_APP_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg and Path(xdg).is_absolute() else Path.home() / ".local" / "share"
    return base / APP_IDENTIFIER


def app_running(now: dt.datetime | None = None) -> bool:
    """Whether the app wrote its heartbeat in the last 90 seconds."""
    try:
        data = json.loads((app_dir() / HEARTBEAT_FILE).read_text(encoding="utf-8"))
        updated = dt.datetime.fromisoformat(str(data["updated_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if updated.tzinfo is None:
        return False
    now = now or dt.datetime.now(dt.UTC)
    return abs(now - updated) < HEARTBEAT_FRESH


def _workbook_path(source: str | Path, role: str) -> Path:
    path = Path(source)
    if not path.exists():
        raise FileNotFoundError(f"{path}: file not found.")
    if not path.is_file():
        raise WorkbookReadError(f"{path} isn't a file.")
    if path.suffix.lower() not in _EXCEL_SUFFIXES:
        raise WorkbookReadError(f"{path} isn't an Excel workbook (.xlsx or .xlsm).")
    return path.resolve()


def _json_value(value):
    """YAML reads dates as dates; the request is JSON, so they're written as text."""
    if isinstance(value, dt.date | dt.datetime):
        return value.isoformat()
    raise TypeError(f"Can't write {type(value).__name__} into a request.")


def build_request(
    after: str | Path,
    before: str | Path | None = None,
    change_list: str | Path | dict | None = None,
    source: str = "agent",
) -> dict:
    """The request ``notify_app`` writes: paths made absolute, the change list
    read from its YAML file and put inside, so the app needs neither the file
    nor a YAML reader.

    Raises FileNotFoundError for a missing file, WorkbookReadError for a file
    that isn't a ``.xlsx`` or ``.xlsm``, and ValueError for an invalid change
    list, or a change list without ``before``.
    """
    from attestory.api import _read_yaml_mapping

    request: dict = {
        "format_version": REQUEST_FORMAT_VERSION,
        "after": str(_workbook_path(after, "edited")),
        "source": str(source or "agent"),
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    if before is not None:
        request["before"] = str(_workbook_path(before, "original"))
    if change_list is not None:
        if before is None:
            raise ValueError("A change list needs --before: it's checked by comparing the two versions.")
        request["change_list"] = json.loads(json.dumps(_read_yaml_mapping(change_list, "change list"), default=_json_value))
    return request


def write_request(request: dict, folder: Path | None = None) -> Path:
    """Write a request into the inbox whole or not at all: under a hidden
    temporary name first, which the app ignores, then renamed."""
    inbox = (folder or app_dir()) / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%S")
    name = f"{stamp}-{uuid.uuid4().hex[:12]}.json"
    partial = inbox / f".{name}.partial"
    partial.write_text(json.dumps(request, indent=2), encoding="utf-8")
    try:
        os.replace(partial, inbox / name)
    except OSError:
        partial.unlink(missing_ok=True)
        raise
    return inbox / name


def notify_app(
    after: str | Path,
    before: str | Path | None = None,
    change_list: str | Path | dict | None = None,
    source: str = "agent",
) -> bool:
    """Tell the running desktop app about an edit; return whether it was told.

    ``after`` is the edited workbook, ``before`` a copy of it from before the
    edit (the app copies it at once, so it may be deleted afterwards), and
    ``change_list`` a change list (a mapping or a YAML file,
    docs/CHANGE_LIST.md) to check the edit against. ``source`` names who made
    the edit, such as "claude" or "script"; the app shows "Edited by claude".

    Returns False, writing nothing, when the app isn't running (no heartbeat
    in the last 90 seconds) or its inbox can't be written. Runs no check
    itself: ``compare_workbooks`` and ``lint_workbook`` do that.

    Raises FileNotFoundError, WorkbookReadError or ValueError as
    ``build_request`` does, whether or not the app is running.
    """
    request = build_request(after, before, change_list, source)
    if not app_running():
        return False
    try:
        write_request(request)
    except OSError:
        return False
    return True
