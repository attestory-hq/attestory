"""Attestory's Excel audit core.

Depends only on openpyxl and the Python standard library, so the same audit
can run in the CLI, the Cowork plugin and a browser.

    from attestory.core import audit_files
    report = audit_files("forecast_original.xlsx", "forecast_edited.xlsx")
    print(report.outcome, report.headline)
"""

from __future__ import annotations

from pathlib import Path
from typing import BinaryIO

from attestory.core.audit import AuditReport, Check, Finding, audit
from attestory.core.workbook import (
    Cell,
    WorkbookReadError,
    WorkbookSnapshot,
    read_workbook,
)

Source = str | Path | bytes | BinaryIO

__all__ = [
    "AuditReport",
    "Cell",
    "Check",
    "Finding",
    "WorkbookReadError",
    "WorkbookSnapshot",
    "audit",
    "audit_files",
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
