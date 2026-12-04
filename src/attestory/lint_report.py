"""Settings and receipts for ``attestory lint`` (see attestory.core.lint).

Rules are chosen on the command line (``--select``, ``--ignore``) or in a
settings file, found in the current folder or the nearest folder above it:

    # .attestory.toml
    [lint]
    select = ["ERR", "STR"]
    ignore = ["ERR006"]

    # pyproject.toml
    [tool.attestory.lint]
    ignore = ["STR002"]
"""

from __future__ import annotations

import tomllib
from html import escape
from pathlib import Path

from attestory.core.audit import AuditReport
from attestory.receipt_style import receipt_style

SETTINGS_FILES = (".attestory.toml", "pyproject.toml")


class SettingsError(ValueError):
    """A settings file couldn't be read."""


def _codes(value, where: str) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SettingsError(f"{where} must be a list of rule codes, such as [\"ERR001\", \"STR\"].")
    return value


def find_settings(start: Path) -> tuple[Path | None, dict]:
    """The nearest settings file at or above ``start`` that has lint settings, and those settings."""
    for folder in [start, *start.parents]:
        for name in SETTINGS_FILES:
            path = folder / name
            if not path.is_file():
                continue
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
                raise SettingsError(f"Couldn't read {path}: {error}") from error
            section = data.get("lint") if name == ".attestory.toml" else (
                data.get("tool", {}).get("attestory", {}).get("lint")
            )
            if section is None:
                continue
            if not isinstance(section, dict):
                raise SettingsError(f"The lint settings in {path} must be a table.")
            return path, {
                "select": _codes(section.get("select"), f"select in {path}"),
                "ignore": _codes(section.get("ignore"), f"ignore in {path}"),
            }
    return None, {"select": None, "ignore": None}


def split_codes(text: str | None) -> list[str] | None:
    """'ERR001, STR' -> ['ERR001', 'STR']."""
    if text is None:
        return None
    return [part.strip() for part in text.split(",") if part.strip()]


# ------------------------------------------------------------------ receipt


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _finding_html(finding) -> str:
    formula = finding.after.get("formula") if finding.after else None
    return (
        f'<li class="finding {escape(finding.severity)}"><strong>{escape(finding.title)}</strong>'
        f'<span class="code">{escape(finding.code or "")}</span> · {escape(finding.location)}'
        + (f"<br><code>{escape(formula)}</code>" if formula else "")
        + f"<p>{escape(finding.explanation)}</p><p class=\"muted\">What to do: {escape(finding.next_step)}</p></li>"
    )


def lint_html(report: AuditReport, file_name: str, path: str, checked_at: str = "") -> str:
    """The receipt for one workbook checked on its own: the same stylesheet
    and structure as `attestory commit`'s receipt. It loads nothing."""
    by_severity = {
        severity: [f for f in report.findings if f.severity == severity]
        for severity in ("blocking", "review", "info")
    }
    sections = "".join(
        f'<section class="card{" violations" if severity == "blocking" else ""}"><strong>{title}</strong>'
        f'<ul class="findings">{"".join(_finding_html(f) for f in items)}</ul></section>'
        for severity, title in (("blocking", "Problems"), ("review", "Worth a look"), ("info", "Notes"))
        if (items := by_severity[severity])
    )
    rules = "".join(
        f"<li>{'Failed' if c.status == 'failed' else 'Passed'}: <strong>{escape(c.id)}</strong> "
        f"{escape(c.label)}{f' ({escape(c.detail)})' if c.detail else ''}"
        f"{'' if c.required else ' (worth a look; never fails)'}</li>"
        for c in report.checks
    )
    not_checked = "".join(f"<li>{escape(item)}</li>" for item in report.not_inspected)
    sha = report.candidate_sha256 or ""
    status = report.outcome
    cards = (
        ("Problems", len(by_severity["blocking"])),
        ("Worth a Look", len(by_severity["review"])),
        ("Notes", len(by_severity["info"])),
        ("Rules Run", len(report.checks)),
    )
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Attestory Receipt — {escape(file_name)}</title><style>{receipt_style(status)}</style></head>"
        f'<body><main><header><span class="badge">{escape(status)}</span><h1>Attestory Receipt</h1>'
        f"<div>{escape(file_name)} · checked on its own (attestory lint)</div>"
        f'<p>{escape(report.headline)}</p><div class="meta">'
        f"<span><strong>File</strong> {escape(path)}</span>"
        f"<span><strong>SHA-256</strong> {escape(sha)}</span>"
        + (f"<span><strong>Timestamp</strong> {escape(checked_at)}</span>" if checked_at else "")
        + f"<span><strong>Compared against</strong> nothing (one workbook)</span>"
        f"<span><strong>Outcome</strong> {escape(status)}</span></div></header>"
        '<section class="cards">'
        + "".join(f'<div class="card"><span>{label}</span><strong>{count}</strong></div>' for label, count in cards)
        + "</section>"
        + sections
        + f'<section class="card"><strong>Rules that ran</strong><ul>{rules}</ul></section>'
        f'<section class="card"><strong>Not checked</strong><ul>{not_checked}</ul></section>'
        "<p class=\"muted\">Checked on this computer by Attestory. Nothing was uploaded. This receipt isn't signed: "
        "keep it with the exact workbook, whose SHA-256 is shown above.</p></main></body></html>"
    )
