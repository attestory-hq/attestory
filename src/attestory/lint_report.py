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

_CSS = """
:root{color-scheme:light dark;--bg:#f6f7f2;--card:#fff;--ink:#111318;--muted:#5f6570;--line:#e3e5e8;
--pass:#12804a;--fail:#c33b17;--warn:#8a5a00;--passbg:#effaf2;--failbg:#fdf0ec}
@media(prefers-color-scheme:dark){:root{--bg:#111827;--card:#1f2937;--ink:#f3f4f6;--muted:#aab4c4;--line:#374151;
--passbg:#16301f;--failbg:#3a1d14}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;padding:14px 28px;background:var(--card);border-bottom:1px solid var(--line)}
header h1{margin:0;font-size:20px}.pill{font-weight:700;font-size:14px;padding:4px 12px;border-radius:999px;color:#fff}
.pill.PASS{background:var(--pass)}.pill.FAIL{background:var(--fail)}.file{font-weight:600;overflow-wrap:anywhere}
.hash{font:12px ui-monospace,Consolas,monospace;color:#fff;background:#3a3f47;padding:4px 10px;border-radius:999px}
main{max-width:940px;margin:0 auto;padding:18px 24px 40px}.lead{font-size:17px;font-weight:600}
.where,.muted{color:var(--muted);font-size:13px}
.card{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);border-radius:8px;padding:12px 16px;margin:12px 0}
.card.blocking{border-left-color:var(--fail)}.card.info{border-left-color:var(--line)}
.card h3{margin:0 0 6px;font-size:14px;text-transform:uppercase;letter-spacing:.02em}
.card h3 span{text-transform:none;letter-spacing:0;font-weight:600}.card p{margin:6px 0 0}
code{font:600 14px ui-monospace,Consolas,monospace}
.panel{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px;margin:12px 0}
.panel summary{font-weight:700;cursor:pointer}ul.rows{list-style:none;padding:0;margin:8px 0 0}
ul.rows li{display:flex;gap:10px;padding:6px 0;border-top:1px solid var(--line)}
.mark{width:1.2em;font-weight:800;text-align:center}.mark.passed{color:var(--pass)}.mark.failed{color:var(--fail)}
footer{text-align:center;color:var(--muted);font-size:13px;padding:16px}
"""


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def lint_html(report: AuditReport, file_name: str, path: str) -> str:
    """A standalone HTML receipt for one linted workbook. It loads nothing."""
    blocking = sum(1 for f in report.findings if f.severity == "blocking")
    pill = (
        f"FAIL • {_plural(blocking, 'problem')}" if report.outcome == "FAIL"
        else f"PASS • {_plural(len(report.findings), 'note')}"
    )
    cards = "".join(
        f'<article class="card {escape(f.severity)}"><h3>{escape(f.title)} '
        f'<span>• {escape(f.code or "")} • {escape(f.location)}</span></h3>'
        + (f"<p><code>{escape(f.after['formula'])}</code></p>" if f.after and f.after.get("formula") else "")
        + f"<p>{escape(f.explanation)}</p><p class=\"muted\">What to do: {escape(f.next_step)}</p></article>"
        for f in report.findings
    )
    checks = "".join(
        f'<li><span class="mark {escape(c.status)}">{"✓" if c.status == "passed" else "✗"}</span>'
        f"<span><b>{escape(c.id)}</b> {escape(c.label)}"
        + (f' <span class="where">({escape(c.detail)})</span>' if c.detail else "")
        + ("" if c.required else ' <span class="where">(worth a look; never fails)</span>')
        + "</span></li>"
        for c in report.checks
    )
    sha = report.candidate_sha256 or ""
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(report.outcome)}: {escape(file_name)} (Attestory lint)</title><style>{_CSS}</style></head><body>"
        f'<header><h1>Attestory lint</h1><span class="pill {escape(report.outcome)}">{escape(pill)}</span>'
        f'<span class="file">{escape(file_name)}</span>'
        + (f'<span class="hash" title="SHA-256: {escape(sha)}">sha256 {escape(sha[:4])}…{escape(sha[-4:])}</span>' if sha else "")
        + f'</header><main><p class="where">{escape(path)}' + (f"<br>SHA-256: {escape(sha)}" if sha else "")
        + f'</p><p class="lead">{escape(report.headline)}</p>{cards}'
        f'<details class="panel" open><summary>Rules that ran ({len(report.checks)})</summary><ul class="rows">{checks}</ul></details>'
        f'<details class="panel"><summary>Not checked</summary><ul>'
        + "".join(f"<li>{escape(item)}</li>" for item in report.not_inspected)
        + "</ul></details></main><footer>Checked on this computer by Attestory • Nothing was uploaded</footer></body></html>"
    )
