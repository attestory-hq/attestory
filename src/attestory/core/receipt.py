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
.receipt{--ink:#121410;--muted:#54574e;--line:#cecec6;--pass:#12804a;--fail:#ae310d;--warn:#8a5a00;--card:#fff;color:var(--ink)}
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
body{margin:0;font:15px/1.5 Arial,Helvetica,sans-serif;color:#121410;background:#f6f6ef}
.top{background:#e5fa39;padding:0 24px}
.top>div{max-width:940px;margin:auto;display:flex;flex-wrap:wrap;align-items:center;gap:10px 18px;padding:16px 0}
.top .mast{justify-content:space-between;padding:20px 0;border-bottom:1px solid #1115}
.wordmark{display:block;width:204px;height:auto}
.top h1{margin:0;font-size:22px;line-height:1.1;letter-spacing:-.04em}
.top .file{font-weight:600;overflow-wrap:anywhere}
.top .hash{font:12px ui-monospace,Consolas,monospace;color:#fff;background:#121410;padding:4px 10px;border-radius:999px}
.top .local{margin-left:auto;color:#54574e;font-size:14px}
@media(max-width:600px){.wordmark{width:166px}.top .local{margin-left:0}}
main .lead .pill{display:none}
main{max-width:940px;margin:0 auto;padding:18px 24px 40px}
.meta{color:#54574e;font-size:13px;margin:0 0 12px;overflow-wrap:anywhere}
footer{padding:16px;text-align:center;font-size:13px;color:#54574e;border-top:1px solid #cecec6;background:#fff}
@media print{.receipt details{display:block}}
"""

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


def no_formulas(report: dict) -> bool:
    coverage = report.get("coverage") or {}
    return (report["outcome"] == "PASS" and coverage.get("formulas") == 0
            and not report["findings"] and not coverage.get("rules_stopped"))


def _pill(report: dict) -> str:
    if no_formulas(report):
        return "No formulas to check"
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


def _code_attr(f: dict) -> str:
    return f' data-code="{_esc(f["code"])}"' if f.get("code") else ""


def _card(f: dict) -> str:
    moved = f" (was {split_sheet(f['moved_from'])[1]})" if f.get("moved_from") else ""
    where = (f"{f['code']} • " if f.get("code") else "") + (
        f"{f['count']} cells from {f['location']}" if f.get("count") else f["location"] + moved
    )
    return (
        f'<article class="card {_esc(f["severity"])}"{_code_attr(f)}><h4>{_level(f["severity"])}{_esc(f["title"])} <span class="where">• {_esc(where)}</span></h4>'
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
    calc = report.get("recalculation")
    calculated = report.get("calculated_results") or []
    details = "".join(f"<dt>{_esc(label)}</dt><dd>{_esc(value)}</dd>" for label, value in meta.get("details") or [])
    other_title = "Other changes" if report.get("baseline_sha256") else "Advisories"
    return (
        '<div class="receipt">'
        f'<p class="lead"><span class="pill {_esc(report["outcome"])}">{_esc(_pill(report))}</span> {"" if no_formulas(report) else _esc(report["headline"])}</p>'
        + (f'<p class="where">{_esc(report["edit_summary"])}</p>' if report.get("edit_summary") else "")
        + (f'<p class="where">LibreOffice Calc ({_esc(calc["status"])}): {_esc(calc["detail"])} '
           f'{_esc(calc["limitation"])}</p>' if calc else "")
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
        f"<title>{'No formulas to check' if no_formulas(report) else _esc(report['outcome'])}: {_esc(meta.get('name'))} (Attestory report)</title><style>{_PAGE_CSS}{RECEIPT_CSS}</style></head><body>"
        f'<header class="top"><div class="mast"><span class="brand"><svg class="wordmark" role="img" viewBox="0 0 204 36" fill="#121410"><title>Attestory</title><g id="mark"><rect transform="rotate(-11 15 17)" x="4" y="3" width="22" height="29" rx="3" fill="#f6f6ef" stroke="#121410" stroke-width="2.5"/><path transform="rotate(-11 15 17)" d="M8 9H18" stroke="#121410" stroke-width="2.8"/><path transform="rotate(-11 15 17)" d="M8 14H22V26H8ZM8 20H22M15 14V26" fill="none" stroke="#121410" stroke-width="1.8"/><circle cx="25" cy="24" r="9.4" stroke="#121410" stroke-width="2.4" fill="#f6f6ef"/><path d="M20 24L24 27.5L30 20.5" fill="none" stroke="#121410" stroke-width="3" stroke-linejoin="round"/></g><path transform="translate(2 0) scale(.98 1)" d="M61.4 19.1L58.5 19.1Q56.8 19.1 55.9 19.7Q55.0 20.3 55.0 21.5L55.0 21.5Q55.0 22.5 55.7 23.1Q56.4 23.7 57.7 23.7L57.7 23.7Q59.3 23.7 60.4 22.6Q61.4 21.5 61.4 19.8L61.4 19.8L61.4 19.1ZM67.1 17.0L67.1 17.0L67.1 27L61.4 27L61.4 24.4Q60.3 26 58.9 26.7Q57.5 27.5 55.5 27.5L55.5 27.5Q52.8 27.5 51.1 25.9Q49.4 24.3 49.4 21.8L49.4 21.8Q49.4 18.7 51.5 17.2Q53.6 15.8 58.1 15.8L58.1 15.8L61.4 15.8L61.4 15.4Q61.4 14.0 60.4 13.4Q59.3 12.8 57.1 12.8L57.1 12.8Q55.3 12.8 53.8 13.2Q52.2 13.5 50.9 14.2L50.9 14.2L50.9 10.0Q52.7 9.5 54.5 9.3Q56.3 9.1 58.1 9.1L58.1 9.1Q62.9 9.1 65.0 10.9Q67.1 12.8 67.1 17.0ZM70.8 4.5L76.4 4.5L76.4 9.5L82.2 9.5L82.2 13.5L76.4 13.5L76.4 20.9Q76.4 22.1 76.9 22.6Q77.4 23 78.8 23L78.8 23L81.7 23L81.7 27L76.9 27Q73.6 27 72.2 25.6Q70.8 24.2 70.8 20.9L70.8 20.9L70.8 13.5L68.0 13.5L68.0 9.5L70.8 9.5L70.8 4.5ZM84.1 4.5L89.7 4.5L89.7 9.5L95.5 9.5L95.5 13.5L89.7 13.5L89.7 20.9Q89.7 22.1 90.2 22.6Q90.7 23 92.1 23L92.1 23L95.0 23L95.0 27L90.2 27Q86.9 27 85.5 25.6Q84.1 24.2 84.1 20.9L84.1 20.9L84.1 13.5L81.3 13.5L81.3 9.5L84.1 9.5L84.1 4.5ZM114.3 18.2L114.3 18.2L114.3 19.8L101.3 19.8Q101.5 21.8 102.7 22.8Q103.9 23.7 106.1 23.7L106.1 23.7Q107.9 23.7 109.7 23.2Q111.6 22.7 113.5 21.6L113.5 21.6L113.5 25.9Q111.5 26.7 109.5 27.1Q107.6 27.5 105.6 27.5L105.6 27.5Q100.8 27.5 98.2 25.0Q95.6 22.6 95.6 18.3L95.6 18.3Q95.6 14.0 98.1 11.5Q100.7 9.1 105.3 9.1L105.3 9.1Q109.4 9.1 111.9 11.6Q114.3 14.0 114.3 18.2ZM101.3 16.3L108.6 16.3Q108.6 14.8 107.7 13.8Q106.7 12.8 105.2 12.8L105.2 12.8Q103.6 12.8 102.6 13.7Q101.6 14.6 101.3 16.3L101.3 16.3ZM130.3 10.0L130.3 10.0L130.3 14.3Q128.5 13.5 126.8 13.2Q125.1 12.8 123.6 12.8L123.6 12.8Q122.0 12.8 121.3 13.2Q120.5 13.6 120.5 14.4L120.5 14.4Q120.5 15.1 121.1 15.5Q121.7 15.8 123.2 16.0L123.2 16.0L124.2 16.1Q128.5 16.7 129.9 17.9Q131.4 19.2 131.4 21.8L131.4 21.8Q131.4 24.6 129.4 26.0Q127.3 27.5 123.2 27.5L123.2 27.5Q121.5 27.5 119.6 27.2Q117.8 26.9 115.8 26.4L115.8 26.4L115.8 22.1Q117.5 22.9 119.2 23.3Q121 23.7 122.8 23.7L122.8 23.7Q124.5 23.7 125.3 23.3Q126.1 22.8 126.1 21.9L126.1 21.9Q126.1 21.2 125.5 20.8Q125.0 20.5 123.3 20.3L123.3 20.3L122.3 20.1Q118.5 19.7 117.0 18.4Q115.5 17.1 115.5 14.5L115.5 14.5Q115.5 11.8 117.5 10.4Q119.4 9.1 123.3 9.1L123.3 9.1Q124.8 9.1 126.5 9.3Q128.3 9.5 130.3 10.0ZM134.1 4.5L139.7 4.5L139.7 9.5L145.5 9.5L145.5 13.5L139.7 13.5L139.7 20.9Q139.7 22.1 140.2 22.6Q140.7 23 142.1 23L142.1 23L145.0 23L145.0 27L140.2 27Q136.9 27 135.5 25.6Q134.1 24.2 134.1 20.9L134.1 20.9L134.1 13.5L131.4 13.5L131.4 9.5L134.1 9.5L134.1 4.5ZM155.3 13.1L155.3 13.1Q153.4 13.1 152.4 14.4Q151.4 15.8 151.4 18.3L151.4 18.3Q151.4 20.8 152.4 22.1Q153.4 23.5 155.3 23.5L155.3 23.5Q157.1 23.5 158.0 22.1Q159.0 20.8 159.0 18.3L159.0 18.3Q159.0 15.8 158.0 14.4Q157.1 13.1 155.3 13.1ZM155.3 9.1L155.3 9.1Q159.8 9.1 162.3 11.5Q164.8 14.0 164.8 18.3L164.8 18.3Q164.8 22.6 162.3 25.0Q159.8 27.5 155.3 27.5L155.3 27.5Q150.7 27.5 148.2 25.0Q145.6 22.6 145.6 18.3L145.6 18.3Q145.6 14.0 148.2 11.5Q150.7 9.1 155.3 9.1ZM179.9 9.2L179.9 14.3Q179.2 13.9 178.4 13.8Q177.7 13.6 177.0 13.6L177.0 13.6Q174.8 13.6 173.7 15.0Q172.5 16.4 172.5 18.9L172.5 18.9L172.5 27L166.9 27L166.9 9.5L172.5 9.5L172.5 12.4Q173.6 10.7 175.0 9.9Q176.4 9.1 178.3 9.1L178.3 9.1Q178.6 9.1 178.9 9.1Q179.3 9.1 179.9 9.2L179.9 9.2ZM188.6 27.7L180.8 9.5L186.4 9.5L191.1 21.4L195.1 9.5L200.7 9.5L193.3 28.7Q192.2 31.6 190.7 32.7Q189.3 33.9 186.8 33.9L186.8 33.9L183.6 33.9L183.6 30.2L185.4 30.2Q186.8 30.2 187.4 29.8Q188.1 29.3 188.4 28.2L188.4 28.2L188.6 27.7Z"/></svg></span><h1>Workbook check report</h1></div><div>'
        f'<span class="receipt"><span class="pill {_esc(report["outcome"])}">{_esc(_pill(report))}</span></span>'
        f'<span class="file">{_esc(meta.get("name"))}</span>'
        + (f'<span class="hash" title="SHA-256: {_esc(sha)}">sha256 {_esc(sha[:4])}…{_esc(sha[-4:])}</span>' if sha else "")
        + f'<span class="local">Checked on this computer{duration}</span></div></header>'
        + "<main>"
        + (f'<p class="meta">{"<br>".join(_esc(x) for x in lines)}</p>' if lines else "")
        + receipt_body(report, meta)
        + "</main>"
        '<footer>Checked locally with Attestory · getattestory.com<br>'
        "No workbook data was uploaded by Attestory. Keep this report with the exact file whose SHA-256 is shown above.</footer>"
        "</body></html>"
    )
