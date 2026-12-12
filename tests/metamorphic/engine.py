"""Running jobs (lint one model, compare two) in Python and in JavaScript.

Results are reduced to what the properties compare: the outcome, and for
each cell the set of (rule or kind, kind, severity) of the findings covering
it. Wording, grouping and order are left out on purpose: they may change
with a transformation; what a cell is flagged as may not.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .model import Model, build
from .snippets import RULES

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"


@dataclass(frozen=True)
class Job:
    """lint(edited), or compare(original, edited) when original is given."""

    edited: Model
    original: Model | None = None


@dataclass
class Result:
    outcome: str
    cells: dict[str, frozenset]  # "Sheet!B3" -> {(code or kind, kind, severity)}
    findings: list[dict]
    error: str | None = None


def covered(finding: dict) -> set[str]:
    """The cells a finding covers, as docs/JSON.md defines them: ``locations``
    (every cell it covers) with ``location``, documented as their first."""
    return {finding["location"], *(finding.get("locations") or [])}


def reduce(report: dict) -> Result:
    cells: dict[str, set] = {}
    for finding in report["findings"]:
        entry = (finding.get("code") or finding["kind"], finding["kind"], finding["severity"])
        for location in covered(finding):
            cells.setdefault(location, set()).add(entry)
    return Result(report["outcome"], {k: frozenset(v) for k, v in cells.items()}, report["findings"])


def node_available() -> bool:
    return shutil.which("node") is not None


def run_python(jobs: dict[str, Job], *, rules=RULES) -> dict[str, Result]:
    from attestory.core import audit, read_workbook
    from attestory.core.lint import lint

    out = {}
    for name, job in jobs.items():
        try:
            edited = read_workbook(build(job.edited))
            if job.original is None:
                report = lint(edited, select=rules).to_dict()
            else:
                report = audit(read_workbook(build(job.original)), edited).to_dict()
            out[name] = reduce(report)
        except Exception as error:  # noqa: BLE001 - a crash is a result to report
            out[name] = Result("ERROR", {}, [], f"{type(error).__name__}: {error}")
    return out


def run_javascript(jobs: dict[str, Job], *, rules=RULES) -> dict[str, Result]:
    """All jobs in one Node process, through tests/js/parity_driver.mjs."""
    with tempfile.TemporaryDirectory(prefix="attestory-metamorphic-") as folder:
        folder = Path(folder)
        manifest, built = [], {}
        for name, job in jobs.items():
            entry = {"id": name, "artifact": "workbook.xlsx", "rules": None}
            for side in ("original", "edited"):
                model = getattr(job, side)
                if model is None:
                    continue
                key = id(model)
                if key not in built:
                    built[key] = folder / f"{len(built)}.xlsx"
                    built[key].write_bytes(build(model))
                entry[side] = str(built[key])
            if job.original is None:
                entry["lint"] = {"select": rules}
            manifest.append(entry)
        (folder / "manifest.json").write_text(json.dumps({"cases": manifest}), encoding="utf-8")
        run = subprocess.run(
            ["node", str(DRIVER), str(folder / "manifest.json"), str(folder / "out.json")],
            capture_output=True, text=True, check=False,
        )
        if run.returncode != 0:
            raise RuntimeError(f"JavaScript driver failed: {run.stderr[-2000:]}")
        raw = json.loads((folder / "out.json").read_text(encoding="utf-8"))
    out = {}
    for name in jobs:
        item = raw.get(name, {"error": "no result"})
        out[name] = Result("ERROR", {}, [], item["error"]) if "error" in item else reduce(item["report"])
    return out
