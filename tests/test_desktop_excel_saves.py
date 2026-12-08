"""The desktop app's watcher under the save sequences Excel really uses.

Excel never writes a workbook in place. On Windows it writes a temporary file
next to the workbook and swaps it in, sometimes through a backup name, and
keeps an owner file (`~$Model.xlsx`) while the workbook is open. On macOS it
writes inside a hidden staging folder and moves the result over the workbook.
Either way a single save is a burst of create, rename and delete events, and
the workbook may briefly be locked against reading.

These tests replay those sequences with plain file operations, so they run on
Linux without Excel, against `attestory-watch-probe`: the app's own watcher
(desktop/watcher) on one folder, printing what the app would check. Each
workbook it hands over is then compared and linted with Attestory's checks.
"""

from __future__ import annotations

import io
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import openpyxl
import pytest

import attestory

ROOT = Path(__file__).resolve().parents[1]
WATCHER = ROOT / "desktop" / "watcher"
QUIET_MS = 400
QUIET = QUIET_MS / 1000
# Long enough after the last event that any further check would have shown up.
SETTLE = QUIET * 3 + 0.5


# ------------------------------------------------------------------ workbooks


def _workbook(edit=None) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Model"
    ws.append(["Region", "Q1", "Q2"])
    for region, q1, q2 in [("North", 120, 130), ("South", 80, 95), ("East", 60, 70)]:
        ws.append([region, q1, q2])
    ws.append(["West", 40, 45])
    ws["A6"], ws["B6"], ws["C6"] = "Total", "=SUM(B2:B5)", "=SUM(C2:C5)"
    ws["A7"], ws["C7"] = "Growth", "=C6/B6-1"
    if edit:
        edit(ws)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _new_input(ws):
    ws["B3"] = 85  # an input changed: nothing wrong


def _typed_total(ws):
    ws["C6"] = 340  # the total's formula replaced by the number it showed


def _misaligned_sumifs(ws):
    ws["A8"], ws["B8"] = "South Q1", '=SUMIFS(B2:B5,A3:A6,"South")'


BASELINE = _workbook()
GOOD_EDIT = _workbook(_new_input)
BAD_EDIT = _workbook(_typed_total)
LINT_FAIL = _workbook(_misaligned_sumifs)


def _compare(before: bytes, after: Path) -> str:
    return attestory.compare_workbooks(before, after, filename="Model.xlsx")["outcome"]


def _lint(path: Path) -> str:
    return attestory.lint_workbook(path)["outcome"]


# ------------------------------------------------------------------ how Excel saves


def _write_slowly(path: Path, data: bytes, chunks: int = 8) -> None:
    """Write in pieces, as Excel streams a workbook, so each piece is an event."""
    step = max(1, len(data) // chunks)
    with open(path, "wb") as f:
        for at in range(0, len(data), step):
            f.write(data[at : at + step])
            f.flush()
            time.sleep(0.005)


class WindowsExcel:
    """Excel for Windows: owner file while open; temp file swapped in on save."""

    def __init__(self, folder: Path, name: str = "Model.xlsx"):
        self.folder = folder
        self.workbook = folder / name
        self.owner = folder / f"~${name}"

    def open(self) -> None:
        # 165 bytes: the user name, padded, as Excel writes it.
        self.owner.write_bytes(b"\x07Analyst".ljust(165, b" "))

    def save(self, data: bytes, backup: bool = False) -> None:
        temp = self.folder / "~DF9A2B.tmp"
        _write_slowly(temp, data)
        if backup:
            old = self.folder / "~RF1234.TMP"
            os.rename(self.workbook, old)
            os.rename(temp, self.workbook)
            os.remove(old)
        else:
            os.replace(temp, self.workbook)

    def close(self) -> None:
        os.remove(self.owner)


class MacExcel:
    """Excel for Mac: writes in a hidden staging folder, then moves the file over."""

    def __init__(self, folder: Path, staging: Path, name: str = "Model.xlsx"):
        self.folder = folder
        self.staging = staging
        self.workbook = folder / name
        self.owner = folder / f"~${name}"

    def open(self) -> None:
        self.owner.write_bytes(b"\x07Analyst".ljust(165, b" "))

    def save(self, data: bytes) -> None:
        self.staging.mkdir(parents=True)
        staged = self.staging / self.workbook.name
        _write_slowly(staged, data)
        os.replace(staged, self.workbook)
        shutil.rmtree(self.staging)

    def close(self) -> None:
        os.remove(self.owner)


# ------------------------------------------------------------------ the probe


@pytest.fixture(scope="session")
def probe_binary() -> str:
    if sys.platform != "linux":
        # The sequences are the same everywhere, but only Linux's file events
        # have been checked against them; the Windows and macOS event shapes
        # are covered by the watcher's own tests (cargo test in desktop/watcher).
        pytest.skip("replayed on Linux only")
    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.skip("cargo is not installed")
    if (
        subprocess.run(
            [cargo, "--version"], check=False, capture_output=True
        ).returncode
        != 0
    ):
        pytest.skip("cargo has no Rust toolchain")
    built = subprocess.run(
        [cargo, "build", "--quiet", "--message-format=json"]
        + ["--manifest-path", str(WATCHER / "Cargo.toml")]
        + ["--bin", "attestory-watch-probe"],
        check=False,
        capture_output=True,
        text=True,
        timeout=1200,
    )
    assert built.returncode == 0, built.stderr
    for line in built.stdout.splitlines():
        message = json.loads(line)
        if (
            message.get("reason") == "compiler-artifact"
            and message["target"]["name"] == "attestory-watch-probe"
            and message.get("executable")
        ):
            return message["executable"]
    raise AssertionError("cargo built no attestory-watch-probe")


class Probe:
    """The watcher running on one folder; collects what it would check."""

    def __init__(self, binary: str, folder: Path, out: Path, quiet_ms: int):
        out.mkdir()
        self.log = out / "events.log"
        self._stderr = open(self.log, "w")  # noqa: SIM115 (closed in close())
        self.proc = subprocess.Popen(
            [binary, str(folder), str(out), str(quiet_ms)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._stderr,
            text=True,
        )
        self._lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.seen: list[dict] = []
        first = self.next(timeout=20)
        assert first and first["kind"] == "watching", first
        self.seen.clear()

    def _read(self) -> None:
        for line in self.proc.stdout:
            message = json.loads(line)
            message["at"] = time.monotonic()
            self._lines.put(message)

    def next(self, timeout: float) -> dict | None:
        try:
            message = self._lines.get(timeout=timeout)
        except queue.Empty:
            return None
        self.seen.append(message)
        return message

    def wait_for(self, kind: str, timeout: float = 15, **match) -> dict:
        deadline = time.monotonic() + timeout
        while (left := deadline - time.monotonic()) > 0:
            message = self.next(left)
            if (
                message
                and message["kind"] == kind
                and all(message.get(k) == v for k, v in match.items())
            ):
                return message
        raise AssertionError(f"no {kind} {match} in {self.seen}\n{self.events()}")

    def settle(self, quiet_for: float = SETTLE) -> list[dict]:
        """Everything said until nothing more is said for `quiet_for` seconds."""
        said = []
        while (message := self.next(quiet_for)) is not None:
            said.append(message)
        return said

    def send(self, command: str) -> None:
        """drop on, drop off or rescan (see desktop/watcher/src/bin/probe.rs)."""
        self.proc.stdin.write(command + "\n")
        self.proc.stdin.flush()

    def checks(self) -> list[dict]:
        return [m for m in self.seen if m["kind"] == "ready"]

    def events(self) -> str:
        self._stderr.flush()
        return "file events:\n" + self.log.read_text(encoding="utf-8")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self._stderr.close()


@pytest.fixture
def watch(probe_binary, tmp_path):
    probes: list[Probe] = []

    def start(folder: Path, quiet_ms: int = QUIET_MS) -> Probe:
        probe = Probe(probe_binary, folder, tmp_path / f"probe{len(probes)}", quiet_ms)
        probes.append(probe)
        return probe

    yield start
    for probe in probes:
        probe.close()


@pytest.fixture
def folder(tmp_path) -> Path:
    work = tmp_path / "Work"
    work.mkdir()
    (work / "Model.xlsx").write_bytes(BASELINE)
    return work


def _only_check(probe: Probe) -> dict:
    """The one check after a save: nothing before it, nothing after."""
    check = probe.wait_for("ready")
    later = probe.settle()
    others = [m for m in probe.seen if m["kind"] != "ready" or m is not check]
    assert not others, f"expected exactly one check, got {probe.seen}\n{probe.events()}"
    assert not later
    return check


# ------------------------------------------------------------------ Windows


@pytest.mark.parametrize("backup", [False, True], ids=["replace", "backup-swap"])
def test_a_windows_save_is_checked_once_per_save(watch, folder, backup):
    excel = WindowsExcel(folder)
    excel.open()
    probe = watch(folder)

    excel.save(GOOD_EDIT, backup=backup)
    check = _only_check(probe)
    assert check["path"] == str(excel.workbook.resolve())
    assert Path(check["file"]).read_bytes() == GOOD_EDIT
    assert _compare(BASELINE, Path(check["file"])) == "PASS"
    # A PASS becomes the baseline, as in the app.
    baseline = GOOD_EDIT

    excel.save(BAD_EDIT, backup=backup)
    check = probe.wait_for("ready")
    assert probe.settle() == []
    assert Path(check["file"]).read_bytes() == BAD_EDIT
    assert _compare(baseline, Path(check["file"])) == "FAIL"

    # Still open: the owner file stays, and causes nothing.
    assert excel.owner.exists()
    excel.close()
    assert probe.settle() == []
    assert len(probe.checks()) == 2
    assert not list(folder.glob("*.tmp")) and not list(folder.glob("*.TMP"))


def test_closing_the_workbook_checks_without_waiting(watch, folder):
    """Excel removing its owner file means the workbook is closed: check now."""
    excel = WindowsExcel(folder)
    excel.open()
    probe = watch(folder, quiet_ms=8000)

    excel.save(BAD_EDIT, backup=True)
    excel.close()
    closed = time.monotonic()
    check = probe.wait_for("ready", timeout=6)
    assert check["at"] - closed < 4, "checked only after the quiet period"
    assert probe.settle(quiet_for=1.5) == []
    assert _compare(BASELINE, Path(check["file"])) == "FAIL"


def test_autosave_every_few_moments_is_checked_once(watch, folder):
    excel = WindowsExcel(folder)
    excel.open()
    probe = watch(folder)
    versions = [
        _workbook(lambda ws, n=n: ws.__setitem__("B3", 80 + n)) for n in range(5)
    ]
    for data in versions:
        excel.save(data, backup=True)
        time.sleep(QUIET / 4)
    check = _only_check(probe)
    assert Path(check["file"]).read_bytes() == versions[-1]


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="needs file permissions that bind the reader (not root)",
)
def test_a_workbook_locked_after_the_save_is_read_again(watch, folder):
    """Windows can refuse a read (WinError 32) for a moment after the rename,
    while Excel, an antivirus or the indexer still holds the file. Here the
    file refuses reads (EACCES) for the first two attempts."""
    excel = WindowsExcel(folder)
    excel.open()
    probe = watch(folder)

    excel.save(BAD_EDIT)
    excel.workbook.chmod(0)
    try:
        probe.wait_for("retry", attempts=1)
        probe.wait_for("retry", attempts=2)
    finally:
        excel.workbook.chmod(0o644)
    check = probe.wait_for("ready", timeout=10)
    assert check["attempts"] == 2, probe.seen
    assert probe.settle() == []
    assert [m["kind"] for m in probe.seen] == ["retry", "retry", "ready"]
    assert Path(check["file"]).read_bytes() == BAD_EDIT
    assert _compare(BASELINE, Path(check["file"])) == "FAIL"


def test_a_workbook_caught_half_written_is_read_once_complete(watch, folder):
    """A sync client writing the workbook in place, pausing halfway."""
    probe = watch(folder)
    workbook = folder / "Model.xlsx"
    with open(workbook, "wb") as f:
        f.write(GOOD_EDIT[: len(GOOD_EDIT) // 2])
        f.flush()
        probe.wait_for("retry", attempts=1)
        f.write(GOOD_EDIT[len(GOOD_EDIT) // 2 :])
    check = probe.wait_for("ready")
    assert probe.settle() == []
    assert Path(check["file"]).read_bytes() == GOOD_EDIT
    assert len(probe.checks()) == 1


# ------------------------------------------------------------------ macOS


@pytest.mark.parametrize(
    "staging",
    [
        ".sb-123456",
        ".TemporaryItems/folders.501/TemporaryItems",
        "../.TemporaryItems/folders.501/TemporaryItems",
    ],
    ids=["sandbox-sibling", "temporary-items", "temporary-items-outside"],
)
def test_a_mac_save_is_checked_once(watch, folder, staging):
    excel = MacExcel(folder, folder / staging / "(A Document Being Saved By Excel)")
    excel.open()
    probe = watch(folder)

    excel.save(LINT_FAIL)
    check = _only_check(probe)
    assert check["path"] == str(excel.workbook.resolve())
    assert Path(check["file"]).read_bytes() == LINT_FAIL
    assert _lint(Path(check["file"])) == "FAIL"
    assert not excel.staging.exists()

    excel.close()
    assert probe.settle() == []


# ------------------------------------------------------------------ what is never a save


def test_temporary_and_lock_files_never_cause_a_check(watch, folder):
    probe = watch(folder)
    # Valid workbook bytes everywhere, so a file taken for a workbook would be
    # read and reported.
    for name in [
        "~$Model.xlsx",
        "~$Budget.xlsm",
        "~DF9A2B.tmp",
        "~RF1234.TMP",
        "~WRL0001.tmp",
        "Model.xlsx.tmp",
        "._Model.xlsx",
        ".~lock.Model.xlsx#",
        ".Model.xlsx",
    ]:
        (folder / name).write_bytes(GOOD_EDIT)
    for hidden in [".sb-123456", ".TemporaryItems/folders.501", ".git"]:
        (folder / hidden).mkdir(parents=True)
        (folder / hidden / "Model.xlsx").write_bytes(GOOD_EDIT)
        os.rename(folder / hidden / "Model.xlsx", folder / hidden / "Other.xlsm")
    os.rename(folder / "~DF9A2B.tmp", folder / "~DF0000.tmp")
    os.rename(folder / "~RF1234.TMP", folder / ".sb-123456" / "~RF1234.TMP")
    for name in ["~$Model.xlsx", "~$Budget.xlsm", "~WRL0001.tmp", "._Model.xlsx"]:
        os.remove(folder / name)
    shutil.rmtree(folder / ".sb-123456")

    assert probe.settle() == [], probe.events()
    assert (folder / "Model.xlsx").read_bytes() == BASELINE


def test_attribute_changes_are_not_saves(watch, folder):
    """Saving sets timestamps, permissions and, on macOS, extended attributes
    on the workbook afterwards (Finder tags, quarantine). None of that changes
    its bytes, so none of it is checked again."""
    excel = WindowsExcel(folder)
    probe = watch(folder)
    excel.save(GOOD_EDIT)
    _only_check(probe)

    workbook = excel.workbook
    os.utime(workbook, (time.time() + 60, time.time() + 60))
    workbook.chmod(0o600)
    workbook.chmod(0o644)
    if hasattr(os, "setxattr"):
        try:
            os.setxattr(workbook, "user.com.apple.lastuseddate", b"\0" * 16)
        except OSError:
            pass  # not every file system keeps extended attributes
    assert probe.settle() == [], probe.events()
    assert len(probe.checks()) == 1


# ------------------------------------------------------------------ when the watcher misses things


def test_a_save_made_while_events_were_lost_is_found_by_looking_again(watch, folder):
    """Windows drops file events when many files change at once (as when
    OneDrive syncs) and says so; the watcher then looks at its folders again.
    Only workbooks that changed are checked."""
    (folder / "Other.xlsx").write_bytes(BASELINE)
    probe = watch(folder)
    excel = WindowsExcel(folder)

    probe.send("drop on")
    excel.save(BAD_EDIT, backup=True)
    assert probe.settle() == []  # the save went unseen
    probe.send("drop off")
    probe.send("rescan")

    probe.wait_for("rescan")
    check = probe.wait_for("ready")
    assert check["path"] == str(excel.workbook.resolve())
    assert probe.settle() == []
    assert len(probe.checks()) == 1
    assert _compare(BASELINE, Path(check["file"])) == "FAIL"


def test_a_folder_that_goes_away_and_comes_back_is_watched_again(watch, folder):
    """A drive unplugged and plugged in again, a share reconnected: the old
    watch is dead. The folder is watched again when it's back, and what
    changed meanwhile is checked."""
    probe = watch(folder)
    shutil.rmtree(folder)
    probe.wait_for("missing")

    folder.mkdir()
    (folder / "Model.xlsx").write_bytes(GOOD_EDIT)
    probe.wait_for("watching")
    check = probe.wait_for("ready")
    assert Path(check["file"]).read_bytes() == GOOD_EDIT

    # And the new watch works: an ordinary save is seen.
    WindowsExcel(folder).save(BAD_EDIT)
    check = probe.wait_for("ready")
    assert Path(check["file"]).read_bytes() == BAD_EDIT
    assert probe.settle() == []
    assert len(probe.checks()) == 2
