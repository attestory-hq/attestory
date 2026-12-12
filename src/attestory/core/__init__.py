"""Attestory's Excel audit core.

Depends only on openpyxl and the Python standard library, so the same audit
can run in the CLI, the Python API and a browser.

    from attestory.core import audit_files
    report = audit_files("forecast_original.xlsx", "forecast_edited.xlsx")
    print(report.outcome, report.headline)

    from attestory.core import lint_file
    report = lint_file("forecast.xlsx", select=["ERR", "STR"])
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO

from attestory.core.audit import AuditReport, Check, Finding, audit
from attestory.core.lint import RULES, lint
from attestory.core.workbook import (
    Cell,
    WorkbookReadError,
    WorkbookSnapshot,
    read_workbook,
)

Source = str | Path | bytes | BinaryIO

__all__ = [
    "RULES",
    "AuditReport",
    "Cell",
    "Check",
    "Finding",
    "WorkbookReadError",
    "WorkbookSnapshot",
    "audit",
    "audit_files",
    "lint",
    "lint_file",
    "read_workbook",
]


def audit_files(
    original: Source | None,
    edited: Source,
    rules: dict | None = None,
    *,
    artifact: str | None = None,
) -> AuditReport:
    """Read and audit two workbooks. ``original`` may be None (no baseline)."""
    baseline = read_workbook(original) if original is not None else None
    return audit(baseline, read_workbook(edited), rules, artifact=artifact)


def lint_file(
    workbook: Source, select: list[str] | None = None, ignore: list[str] | None = None
) -> AuditReport:
    """Read one workbook and check it on its own (see attestory.core.lint)."""
    return lint(read_workbook(workbook), select, ignore)
