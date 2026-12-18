"""Optional Calc pass. Only formula results can cross back into the original snapshots."""

import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from attestory.core.audit import BLOCKING, CALCULATION_LIMIT, AuditReport, Check, audit
from attestory.core.workbook import WorkbookSnapshot, read_workbook

# OOXMLRecalcMode 0 requests a hard recalculation even if the file has cached values.
_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
 <item oor:path="/org.openoffice.Office.Calc/Formula/Load">
  <prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop>
 </item>
 <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
  <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
 </item>
</oor:items>
"""
_LIMIT = "Calc results can differ from Excel. Macros are disabled."


class Unavailable(Exception):
    """The requested recalculation could not be verified."""


def _install_places() -> list[Path]:
    """Where LibreOffice's installers put soffice when it isn't on PATH: the
    Mac app (in /Applications or the user's own Applications folder), Windows'
    program folders, and the libreoffice.org packages for Linux in /opt."""
    places = [
        Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
        Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        if folder := os.environ.get(variable):
            places.append(Path(folder) / "LibreOffice" / "program" / "soffice.exe")
    places.extend(sorted(Path("/opt").glob("libreoffice*/program/soffice"), reverse=True))
    return places


def find_soffice() -> str | None:
    """LibreOffice's soffice: on PATH first, else where its installer puts it."""
    if exe := shutil.which("soffice"):
        return exe
    for place in _install_places():
        if place.is_file() and os.access(place, os.X_OK):
            return str(place)
    return None


def _convert(inputs: tuple[bytes, bytes]) -> tuple[WorkbookSnapshot, WorkbookSnapshot]:
    exe = find_soffice()
    if not exe:
        raise Unavailable("Install LibreOffice Calc, or put its soffice on PATH.")
    with TemporaryDirectory(prefix="attestory-calc-") as tmp:
        root = Path(tmp).resolve()
        profile = root / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user/registrymodifications.xcu").write_text(
            _PROFILE, encoding="utf8"
        )
        out = root / "out"
        out.mkdir()
        names = ("before.xlsx", "after.xlsx")
        for name, data in zip(names, inputs, strict=True):
            (root / name).write_bytes(data)
        subprocess.run(
            [
                str(Path(exe).resolve()),
                f"-env:UserInstallation={profile.as_uri()}",
                "--headless",
                "--norestore",
                "--calc",
                "--convert-to",
                "xlsx",
                "--outdir",
                str(out),
                *names,
            ],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=120,
        )
        if not all(
            (out / name).is_file() and not (out / name).is_symlink() for name in names
        ):
            raise Unavailable("Calc did not produce both workbooks.")
        return read_workbook(out / names[0]), read_workbook(out / names[1])


def _overlay(
    original: WorkbookSnapshot, converted: WorkbookSnapshot, role: str
) -> WorkbookSnapshot:
    if original.sheets != converted.sheets:
        raise Unavailable(f"Calc changed the sheet list in the {role} workbook.")
    cells = original.cells.copy()
    for address, cell in original.cells.items():
        if not cell.is_formula:
            continue
        result = converted.cells.get(address)
        if result is None or not result.is_formula or result.uncalculated:
            raise Unavailable(
                f"Calc returned no usable formula result for {role} cell {address}."
            )
        if (
            result.value_type == "error"
            and result.value == "#NAME?"
            and cell.value != "#NAME?"
        ):
            raise Unavailable(
                f"Calc could not resolve a name or function in {role} cell {address}. Check in Excel."
            )
        cells[address] = replace(cell, value=result.value, value_type=result.value_type)
    return replace(original, cells=cells)


def _keep_failures(original: AuditReport, refreshed: AuditReport) -> None:
    # A successful round trip must never erase an error already present in the
    # saved file (for example a stale cache or a failed value assertion).
    if original.outcome != "FAIL":
        return
    seen = {(f.kind, f.location, f.title) for f in refreshed.findings}
    for f in original.findings:
        if f.severity != BLOCKING or f.kind in {"not_calculated", "rule_not_checked"}:
            continue
        if (f.kind, f.location, f.title) not in seen:
            refreshed.findings.append(
                replace(f, explanation="In the saved file: " + f.explanation)
            )
    refreshed.findings.sort(key=lambda f: f.severity != BLOCKING)
    refreshed.checks.append(
        Check(
            "original_files", "Original saved files", "failed", detail=original.headline
        )
    )
    refreshed.outcome = "FAIL"
    refreshed.headline = (
        "The original files failed checks. Review the saved and recalculated results."
    )


def recalculate(
    original: AuditReport,
    inputs: tuple[bytes, bytes],
    baseline: WorkbookSnapshot,
    candidate: WorkbookSnapshot,
    rules: dict | None,
    *,
    artifact: str | None,
    change_list: dict | None,
) -> AuditReport:
    counts = [
        sum(c.is_formula for c in s.cells.values()) for s in (baseline, candidate)
    ]
    report = None
    try:
        if baseline.external_references or candidate.external_references:
            raise Unavailable(
                "Linked workbooks require independent verification in Excel."
            )
        before, after = _convert(inputs)
        left = _overlay(baseline, before, "original")
        right = _overlay(candidate, after, "edited")
    except Unavailable as exc:
        detail = str(exc)
    except subprocess.TimeoutExpired:
        detail = "Calc exceeded the 120 second time limit."
    except subprocess.CalledProcessError as exc:
        detail = f"Calc exited with code {exc.returncode}."
    except (OSError, ValueError, BadZipFile, EOFError, KeyError, SyntaxError):
        detail = "Calc could not run or its output could not be read."
    else:
        report = audit(left, right, rules, artifact=artifact, change_list=change_list)
        _keep_failures(original, report)
        report.not_inspected = [
            s for s in report.not_inspected if s != CALCULATION_LIMIT
        ]
        report.not_inspected.append("Excel-specific calculation behavior. " + _LIMIT)
        detail = f"Formula results available for {counts[0]} original and {counts[1]} edited cells."
    status = "passed"
    if report is None:
        status = "incomplete"
        headline = "Requested recalculation could not be completed."
        if original.outcome == "FAIL":
            headline += " The original files also failed checks."
        report = replace(
            original,
            outcome="INCOMPLETE",
            headline=headline,
            checks=list(original.checks),
            not_inspected=[
                *original.not_inspected,
                "LibreOffice Calc recalculation. " + detail,
            ],
        )
    report.checks.append(
        Check("recalculation", "LibreOffice Calc recalculation", status, detail=detail)
    )
    report.recalculation = {
        "engine": "LibreOffice Calc",
        "status": status,
        "detail": detail,
        "original_outcome": original.outcome,
        "before_formulas": counts[0],
        "after_formulas": counts[1],
        "limitation": _LIMIT,
    }
    return report
