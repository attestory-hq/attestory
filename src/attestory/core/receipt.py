"""The one report every check produces: attestory compare and lint, the
browser checker and the desktop app. Static HTML that loads nothing.

Users see it as a "report". The module and function names keep "receipt",
which the desktop app and the parity tests use.

A port of receiptBody/receiptPage in web/attestory-core.mjs, kept identical
by tests/test_js_receipt_parity.py: change both together.

``meta`` holds what the report doesn't: ``name`` (the file name), and
optionally ``path``, ``checked_at``, ``compared_with``, ``formulas``,
``duration_ms`` and ``details`` (a list of [label, value] pairs shown under
"Audit details").
"""

from __future__ import annotations

import re

from attestory.core.audit import AuditReport
from attestory.core.locations import split_sheet
from attestory.core.messages import show

RECEIPT_CSS = """
.receipt{--ink:#111318;--muted:#5f6570;--line:#e3e5e8;--pass:#12804a;--fail:#c33b17;--warn:#8a5a00;--card:#fff;color:var(--ink)}
.receipt .lead{font-size:17px;font-weight:600;margin:0 0 6px}
.receipt .pill{display:inline-block;font-size:14px;font-weight:700;padding:4px 12px;border-radius:999px;color:#fff;white-space:nowrap}
.receipt .pill.PASS{background:var(--pass)}.receipt .pill.FAIL{background:var(--fail)}.receipt .pill.INCOMPLETE{background:#b07800}
.receipt .where{color:var(--muted);font-size:13px}
.receipt .stats{display:flex;flex-wrap:wrap;margin:14px 0;background:var(--card);border:1px solid var(--line);border-radius:8px}
.receipt .stat{flex:1 1 160px;display:flex;gap:8px;align-items:center;padding:10px 14px;border-right:1px solid var(--line)}
.receipt .stat:last-child{border-right:0}
.receipt .stat .icon{display:inline-grid;place-items:center;width:26px;height:26px;border-radius:6px;background:#fbf3c4;font-size:13px;font-weight:700}
.receipt .card{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--warn);border-radius:8px;padding:12px 16px;margin:12px 0}
.receipt .card.blocking{border-left-color:var(--fail)}
.receipt .level{display:inline-block;font-size:11px;font-weight:700;padding:1px 6px;border-radius:4px;margin-right:8px;color:#fff;background:var(--warn);vertical-align:1px}
.receipt .level.blocking{background:var(--fail)}.receipt .level.info{background:var(--muted)}
.receipt .card h4{margin:0 0 8px;font-size:14px;text-transform:uppercase;letter-spacing:.02em}
.receipt .card h4 .where{text-transform:none;letter-spacing:0;font-size:14px;color:var(--ink)}
.receipt .card p{margin:8px 0 0}.receipt .card .next{color:var(--muted)}
.receipt .compare{display:grid;grid-template-columns:1fr auto 1fr;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.receipt .compare>div{padding:8px 12px;overflow-wrap:anywhere}
.receipt .compare span{display:block;font-size:13px;color:var(--muted)}
.receipt .compare .before{background:#effaf2}.receipt .compare .before code{color:var(--pass)}
.receipt .compare .after{background:#fdf0ec}.receipt .compare .after code{color:var(--fail)}
.receipt .compare .vs{align-self:center;color:var(--muted);background:#fff;padding:0 4px}
.receipt code{font:600 14px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace}
.receipt .empty{color:var(--muted);font-style:italic}
.receipt .panel{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px;margin:12px 0}
.receipt .panel summary{font-weight:700;cursor:pointer}
.receipt ul.rows{list-style:none;padding:0;margin:8px 0 0}
.receipt ul.rows li{display:flex;gap:10px;padding:6px 0;border-top:1px solid var(--line)}
.receipt ul.rows li .grow{flex:1;overflow-wrap:anywhere}
.receipt .mark{width:1.2em;font-weight:800;text-align:center;color:var(--muted)}
.receipt .mark.done,.receipt .mark.passed{color:var(--pass)}
.receipt .mark.done_wrong,.receipt .mark.not_done,.receipt .mark.failed{color:var(--fail)}
.receipt .st{font-size:12px;font-weight:600;color:var(--muted)}
.receipt .st.done,.receipt .st.passed{color:var(--pass)}.receipt .st.failed,.receipt .st.done_wrong{color:var(--fail)}
.receipt .st.not_done,.receipt .st.incomplete{color:var(--warn)}
.receipt dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:8px 0 0}
.receipt dt{color:var(--muted)}.receipt dd{margin:0;overflow-wrap:anywhere}
"""

_PAGE_CSS = """
body{margin:0;font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:#111318;background:#fbfaee}
.top{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;padding:14px 28px;background:#fff;border-bottom:1px solid #e3e5e8}
.brand{display:flex;gap:8px;align-items:center;font-size:20px;font-weight:800;padding-right:18px;border-right:1px solid #e3e5e8}
.top h1{margin:0;font-size:20px}
.top .file{font-weight:600;overflow-wrap:anywhere}
.top .hash{font:12px ui-monospace,Consolas,monospace;color:#fff;background:#3a3f47;padding:4px 10px;border-radius:999px}
.top .local{margin-left:auto;color:#5f6570;font-size:14px}
main .lead .pill{display:none}
main{max-width:940px;margin:0 auto;padding:18px 24px 40px}
.meta{color:#5f6570;font-size:13px;margin:0 0 12px;overflow-wrap:anywhere}
footer{padding:16px;text-align:center;font-size:13px;color:#5f6570;border-top:1px solid #e3e5e8;background:#fff}
@media print{.receipt details{display:block}}
"""

_LOGO = '<svg width="26" height="26" viewBox="0 0 64 64" aria-hidden="true" fill="none" stroke="#e04a24" stroke-width="5"><rect x="6" y="6" width="51" height="51" rx="3"/><path d="M28 6v51M43 6v51M6 27h51M6 42h51"/><path d="M11 22.5 17 10l6 12.5M13.4 18h7.2" stroke-width="4"/></svg>'

_MARK = {"done": "✓", "done_wrong": "✗", "not_done": "✗", "unverified": "–",
         "passed": "✓", "failed": "✗", "incomplete": "–", "not_applicable": "–"}
_RESULT = {"done": "Done", "done_wrong": "Done wrong", "not_done": "Not done", "unverified": "Unverified"}
_LABEL = {"passed": "Passed", "failed": "Failed", "incomplete": "Not checked", "not_applicable": "Not applicable"}
_LIMIT = 100
_WASNT, _WERENT = "formula result wasn't", "formula results weren't"
_ESCAPES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}


def _esc(value) -> str:
    return "".join(_ESCAPES.get(c, c) for c in ("" if value is None else str(value)))


def _level(severity: str) -> str:
    """The finding's level in words (error, warning, advisory), not only colour."""
    from attestory.core.audit import SEVERITY_NAMES

    return f'<span class="level {_esc(severity)}">{_esc(SEVERITY_NAMES.get(severity, severity))}</span>'


def _coverage(coverage: dict | None) -> str:
    """What a lint report covered, in one line (none for compare)."""
    if not coverage:
        return ""
    rules = len(coverage["rules_run"]) + len(coverage["rules_stopped"])
    text = (
        f"{_plural(coverage['sheets'], 'sheet', 'sheets')}, "
        f"{_plural(coverage['formulas'], 'formula', 'formulas')}, {_plural(rules, 'rule', 'rules')}."
    )
    if coverage["formulas_without_saved_result"]:
        text += f" {_plural(coverage['formulas_without_saved_result'], 'formula has', 'formulas have')} no saved result."
    if coverage["rules_stopped"]:
        text += f" Stopped at the time limit: {', '.join(coverage['rules_stopped'])}."
    return f'<p class="where">Checked: {_esc(text)}</p>'


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _issues(report: dict) -> int:
    n = sum(1 for f in report["findings"] if f["severity"] in {"blocking", "review"})
    return max(1, n) if report["outcome"] == "FAIL" else n


def _pill(report: dict) -> str:
    n = _issues(report)
    if report["outcome"] == "PASS":
        # A pass with things to review isn't a pass with issues.
        return f"PASS • {n} to review" if n else "PASS"
    if report["outcome"] == "FAIL":
        return f"FAIL • {_plural(n, 'issue', 'issues')} found"
    return "NOT FULLY CHECKED"


def _side(side: dict | None) -> str:
    if not side:
        return '<span class="empty">empty</span>'
    if side.get("formula"):
        return f"<code>{_esc(side['formula'])}</code>"
    if side.get("refers_to"):
        return f"<code>{_esc(side['refers_to'])}</code>"
    kind = side.get("value_type")
    if kind == "number":
        return f"<code>{_esc(show(side.get('value'), 'number'))}</code> (typed number)"
    if kind == "text":
        return f"<code>{_esc(side.get('value'))}</code> (text)"
    if kind == "empty":
        return '<span class="empty">empty</span>'
    return f"<code>{_esc(show(side.get('value'), kind))}</code>"


def _compare(f: dict) -> str:
    # Findings about one version (lint, errors) show the cell as it is.
    if not f.get("before"):
        after = f.get("after") or {}
        return f"<p><code>{_esc(after['formula'])}</code></p>" if after.get("formula") else ""
    return (
        f'<div class="compare"><div class="before"><span>Before</span>{_side(f.get("before"))}</div>'
        f'<div class="vs">vs</div><div class="after"><span>After</span>{_side(f.get("after"))}</div></div>'
    )


def _card(f: dict) -> str:
    moved = f" (was {split_sheet(f['moved_from'])[1]})" if f.get("moved_from") else ""
    where = (f"{f['code']} • " if f.get("code") else "") + (
        f"{f['count']} cells from {f['location']}" if f.get("count") else f["location"] + moved
    )
    return (
        f'<article class="card {_esc(f["severity"])}"><h4>{_level(f["severity"])}{_esc(f["title"])} <span class="where">• {_esc(where)}</span></h4>'
        + ("" if f.get("count") else _compare(f))
        + f"<p>{_esc(f['explanation'])}</p>"
        + (f'<p class="next">What to do: {_esc(f["next_step"])}</p>' if f.get("next_step") else "")
        + "</article>"
    )


def _line(f: dict) -> str:
    where = f"{f['code']} • {f['location']}" if f.get("code") else f["location"]
    return (
        f'<li><span class="grow"><b>{_esc(f["title"])}</b> <span class="where">{_esc(where)}</span>'
        f"<br>{_esc(f['explanation'])}</span></li>"
    )


def _collapse(items: list[dict], groups: list[dict]) -> list[dict]:
    by_id = {g["id"]: g for g in groups or []}
    seen, out = set(), []
    for f in items:
        g = by_id.get(f["group"]) if f.get("group") and f["severity"] != "blocking" else None
        if g is None:
            out.append(f)
        elif g["id"] not in seen:
            seen.add(g["id"])
            out.append(g)
    return out


_WORKBOOK = re.compile(r"\[([^\]]+)\]")
_NAMES_SHOWN = 20


def _swap(f: dict) -> tuple[str, str] | None:
    """The two workbooks, when a name now points to the same cells in another one."""
    before = (f.get("before") or {}).get("refers_to") or ""
    after = (f.get("after") or {}).get("refers_to") or ""
    old, new = set(_WORKBOOK.findall(before)), set(_WORKBOOK.findall(after))
    if f["kind"] != "name_redirected" or len(old) != 1 or len(new) != 1 or old == new:
        return None
    swap = (old.pop(), new.pop())
    return swap if before.replace(f"[{swap[0]}]", f"[{swap[1]}]") == after else None


def _relinked(items: list[dict]) -> list[dict]:
    """Names moved together from one linked workbook to another: one card for them all."""
    swaps: dict[tuple[str, str], list[str]] = {}
    for f in items:
        if (swap := _swap(f)) is not None:
            swaps.setdefault(swap, []).append(f["location"])
    out, seen = [], set()
    for f in items:
        swap = _swap(f)
        if swap is None or len(swaps[swap]) < 2:
            out.append(f)
        elif swap not in seen:
            seen.add(swap)
            names = swaps[swap]
            shown = ", ".join(names[:_NAMES_SHOWN]) + (
                f" and {len(names) - _NAMES_SHOWN} more" if len(names) > _NAMES_SHOWN else ""
            )
            old, new = swap
            out.append(
                {
                    "severity": f["severity"],
                    "title": "Names point to another workbook",
                    "location": f"{len(names)} names",
                    "explanation": (
                        f"{len(names)} names referred to cells in the linked workbook {old} and now "
                        f"refer to the same cells in {new}: {shown}. Anything that uses them, "
                        f"such as formulas, charts or data validation, now reads {new}."
                    ),
                    "next_step": f"Point them back to {old}, or confirm the change is intended.",
                }
            )
    return out


def _more(items: list[dict], render) -> str:
    return "".join(render(item) for item in items[:_LIMIT]) + (
        f'<p class="where">And {len(items) - _LIMIT} more.</p>' if len(items) > _LIMIT else ""
    )


def _panel(title: str, inner: str, open_: bool = False) -> str:
    return f'<details class="panel"{" open" if open_ else ""}><summary>{_esc(title)}</summary>{inner}</details>'


def _stats(report: dict, meta: dict) -> str:
    tiles = []

    def tile(icon: str, n: int, one: str, many: str) -> None:
        tiles.append(
            f'<div class="stat"><span class="icon">{icon}</span><span><b>{n}</b> {_esc(one if n == 1 else many)}</span></div>'
        )

    if report.get("baseline_sha256"):
        tile("✎", len(report.get("direct_edits") or []), "direct edit", "direct edits")
        tile("↳", len(report.get("knock_on_changes") or []), "knock-on change", "knock-on changes")
    else:
        tile("!", sum(1 for f in report["findings"] if f["severity"] == "blocking"), "error", "errors")
        tile("?", sum(1 for f in report["findings"] if f["severity"] == "review"), "warning", "warnings")
        tile("i", sum(1 for f in report["findings"] if f["severity"] == "info"), "advisory", "advisories")
    if meta.get("formulas") is not None:
        tile("ƒx", meta["formulas"], "formula in the workbook", "formulas in the workbook")
    change_list = report.get("change_list")
    current = (
        [r for r in change_list.get("requests") or [] if r.get("current")]
        if change_list and change_list.get("status") == "found"
        else []
    )
    if current:
        done = sum(1 for r in current if r.get("result") == "done")
        tiles.append(
            f'<div class="stat"><span class="icon">✓</span><span><b>{done}</b> of <b>{len(current)}</b> requests done</span></div>'
        )
    return f'<div class="stats">{"".join(tiles)}</div>'


def _change_list(change_list: dict | None) -> str:
    if not change_list:
        return ""
    if change_list.get("status") != "found":
        return _panel("Requested changes", f"<p>{_esc(change_list.get('reason'))}</p>")
    rows = []
    for r in change_list.get("requests") or []:
        if not r.get("current"):
            continue
        detail = " ".join(c["detail"] for c in r["checks"] if c.get("result") != "passed" and c.get("detail"))
        result = r.get("result")
        rows.append(
            f'<li><span class="mark {_esc(result)}">{_MARK.get(result, "–")}</span>'
            f'<span class="grow">{_esc(r.get("id"))}. {_esc(r.get("request"))} <span class="st {_esc(result)}">{_esc(_RESULT.get(result, result))}</span>'
            + (f'<br><span class="where">{_esc(detail)}</span>' if detail else "")
            + "</span></li>"
        )
    unrequested = change_list.get("unrequested") or []
    extra = f"<p><b>Edited without a request:</b> {_esc(', '.join(unrequested[:20]))}</p>" if unrequested else ""
    return _panel(
        "Requested changes (AI change list)",
        f"<p>{_esc(change_list.get('summary') or change_list.get('reason'))}</p><ul class=\"rows\">{''.join(rows)}</ul>{extra}",
        True,
    )


def _as_dict(report) -> dict:
    return report.to_dict() if isinstance(report, AuditReport) else report


def receipt_body(report, meta: dict | None = None) -> str:
    """The report's body, for a page or a window: the <div class="receipt">."""
    report, meta = _as_dict(report), meta or {}
    findings = report["findings"]
    knock_on = set(report.get("knock_on_changes") or [])

    def result(x: dict) -> bool:
        return x["kind"] == "value_changed" and x["location"] in knock_on

    info = [x for x in findings if x["severity"] == "info"]
    blocking = _relinked([x for x in findings if x["severity"] == "blocking"])
    review = _relinked(_collapse([x for x in findings if x["severity"] == "review"], report.get("groups")))
    other = _collapse([x for x in info if not result(x)], report.get("groups"))
    results = [x for x in info if result(x)]
    checks = "".join(
        f'<li><span class="mark {_esc(c["status"])}">{_MARK.get(c["status"], "–")}</span>'
        f'<span class="grow">{_esc(c["label"])} <span class="st {_esc(c["status"])}">{_esc(_LABEL.get(c["status"], c["status"]))}</span>'
        + (f'<br><span class="where">{_esc(c["detail"])}</span>' if c.get("detail") else "")
        + "</span></li>"
        for c in report["checks"]
    )
    calculated = report.get("calculated_results") or []
    details = "".join(f"<dt>{_esc(label)}</dt><dd>{_esc(value)}</dd>" for label, value in meta.get("details") or [])
    other_title = "Other changes" if report.get("baseline_sha256") else "Advisories"
    return (
        '<div class="receipt">'
        f'<p class="lead"><span class="pill {_esc(report["outcome"])}">{_esc(_pill(report))}</span> {_esc(report["headline"])}</p>'
        + (f'<p class="where">{_esc(report["edit_summary"])}</p>' if report.get("edit_summary") else "")
        + _stats(report, meta)
        + _more(blocking, _card)
        + _more(review, _card)
        + _change_list(report.get("change_list"))
        + (_panel(f"{other_title} ({len(other)})", f'<ul class="rows">{_more(other, _line)}</ul>') if other else "")
        + (_panel(f"Values changed as a result ({len(results)})", f'<ul class="rows">{_more(results, _line)}</ul>') if results else "")
        + _panel(f"What was checked ({len(report['checks'])})", _coverage(report.get("coverage")) + f'<ul class="rows">{checks}</ul>')
        + (
            _panel(
                f"Calculated by Attestory ({len(calculated)})",
                f'<p class="where">{_plural(len(calculated), _WASNT, _WERENT)} saved in the file, '
                f"so Attestory calculated {'it' if len(calculated) == 1 else 'them'} from the saved values.</p>"
                + "<ul>" + "".join(f"<li>{_esc(location)}</li>" for location in calculated[:_LIMIT]) + "</ul>",
            )
            if calculated
            else ""
        )
        + _panel("Not checked", "<ul>" + "".join(f"<li>{_esc(t)}</li>" for t in report["not_inspected"]) + "</ul>")
        + (_panel("Audit details", f"<dl>{details}</dl>") if details else "")
        + "</div>"
    )


def receipt_page(report, meta: dict | None = None) -> str:
    """The standalone report page. It loads nothing."""
    report, meta = _as_dict(report), meta or {}
    sha = report.get("candidate_sha256") or ""
    lines = [
        x
        for x in (
            meta.get("path"),
            f"Checked {meta['checked_at']}" if meta.get("checked_at") else None,
            f"Compared with {meta['compared_with']}" if meta.get("compared_with") else None,
            f"SHA-256 of the checked file: {sha}" if sha else None,
        )
        if x
    ]
    duration = f" in {meta['duration_ms']} ms" if meta.get("duration_ms") else ""
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_esc(report['outcome'])}: {_esc(meta.get('name'))} (Attestory report)</title><style>{_PAGE_CSS}{RECEIPT_CSS}</style></head><body>"
        f'<header class="top"><span class="brand">{_LOGO}Attestory</span><h1>Workbook check report</h1>'
        f'<span class="receipt"><span class="pill {_esc(report["outcome"])}">{_esc(_pill(report))}</span></span>'
        f'<span class="file">{_esc(meta.get("name"))}</span>'
        + (f'<span class="hash" title="SHA-256: {_esc(sha)}">sha256 {_esc(sha[:4])}…{_esc(sha[-4:])}</span>' if sha else "")
        + f'<span class="local">Checked on this computer{duration}</span></header>'
        + "<main>"
        + (f'<p class="meta">{"<br>".join(_esc(x) for x in lines)}</p>' if lines else "")
        + receipt_body(report, meta)
        + "</main>"
        "<footer>Checked on this computer by Attestory • Nothing was uploaded • Keep this report with the exact file whose SHA-256 is shown above</footer>"
        "</body></html>"
    )
