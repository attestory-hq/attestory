import json
from collections import Counter, defaultdict
from html import escape as e
from pathlib import Path

from .compare import CHANNELS, analyze, identity
from .runner import ROOT

LABELS = {"difference": "Investigate", "policy": "Expected", "match": "Match"}


def counts(row, key):
    src = row[key]
    if "error" in src:
        return "Error"
    values = (
        src["report"]["findings"]
        if key != "desktop"
        else [x for x in src["items"] if x["section"] in ("new", "existing")]
    )
    c = Counter(x.get("severity") for x in values)
    return f"{c['blocking']} / {c['review']}"


def output(row, key):
    src = row[key]
    if "error" in src:
        return e(src["error"])
    r = src["report"]
    main = src.get("status", r)
    findings = src.get("items", r["findings"])
    text = f"<small>{key.upper()}</small><b>{main['outcome']} · {counts(row, key)}</b>"
    text += e(main["headline"])
    for f in findings:
        text += f"<b>{e(identity(f))}</b>{e(f.get('section', ''))} {e(f.get('severity', ''))} · {e(f['title'])}"
    return text


def badge(state):
    return f'<mark class="{state}">{LABELS[state]}</mark>'


def step(row, result):
    names = " → ".join(x["file"] for x in row["versions"])
    parts = [
        f'<article><div class="flex"><strong>{row["mode"].title()} · {names}</strong>{badge(result["state"])}</div>'
    ]
    for key, style in [("issues", "difference"), ("notes", "hint")]:
        if result[key]:
            parts.append(
                f'<ul class="{style}">'
                + "".join(f"<li>{e(msg)}</li>" for msg in result[key])
                + "</ul>"
            )
    parts.append(
        '<div class="cells">'
        + "".join(f"<div>{output(row, k)}</div>" for k in CHANNELS)
        + "</div>"
    )
    raw = e(json.dumps(row, indent=2, ensure_ascii=False))
    return (
        "".join(parts)
        + f"<details><summary>Evidence and expectations</summary><pre>{raw}</pre></details></article>"
    )


def write_dashboard(rows, folder, revision):
    groups = defaultdict(list)
    results = []
    for row in rows:
        result = analyze(row)
        groups[row["case"]].append((row, result))
        results.append(
            dict(case=row["case"], step=row["step"], mode=row["mode"], **result)
        )
    blocks = []
    tally = Counter()
    for slug, group in groups.items():
        state = next(k for k in LABELS if any(d["state"] == k for _, d in group))
        tally[state] += 1
        primary = next(r for r, _ in group if r["step"] == 1 and r["mode"] == "compare")
        label = e(primary["label"])
        terms = [slug, primary["label"]]
        for r, _ in group:
            for k in CHANNELS:
                for f in r[k].get("report", {}).get("findings", []):
                    terms.extend([identity(f), f["kind"], f["title"]])
        search = e(" ".join(sorted(set(terms))).lower())
        top = "".join(f"<span>{counts(primary, k)}</span>" for k in CHANNELS)
        content = "".join(
            step(r, d)
            for r, d in sorted(
                group, key=lambda pair: list(LABELS).index(pair[1]["state"])
            )
        )
        links = " · ".join(
            f'<a href="cases/{slug}/{file}">{file}</a>'
            for file in [
                "original.xlsx",
                "modified.xlsx",
                "corrected.xlsx",
                "expected-results.json",
            ]
        )
        blocks.append(
            (
                list(LABELS).index(state),
                f'''<details class="case" data-state="{state}" data-search="{search}">
        <summary class="row"><strong>{label}</strong>{top}{badge(state)}</summary>
        <article>{links}</article>{content}</details>''',
            )
        )
    summary = {
        "revision": revision,
        "scenarios": len(groups),
        "counts": dict(tally),
        "results": results,
    }
    (folder / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf8"
    )
    page = Path(__file__).with_name("dashboard.html").read_text(encoding="utf8")
    metrics = [("Scenarios", len(groups), "")] + [
        (LABELS[k], tally[k], k) for k in LABELS
    ]
    tiles = "".join(
        f'<div><small>{l}</small><b class="{c}">{n}</b></div>' for l, n, c in metrics
    )
    for key, value in {
        "LOGO": (ROOT / "desktop/ui/attestory.svg").read_text(),
        "REV": e(revision),
        "COUNT": len(groups),
        "SAVES": 3 * len(groups),
        "ROWS": len(rows),
        "METRICS": tiles,
        "DETAILS": "".join(html for _, html in sorted(blocks)),
    }.items():
        page = page.replace("__" + key + "__", str(value))
    (folder / "index.html").write_text(page, encoding="utf8")
    return tally
