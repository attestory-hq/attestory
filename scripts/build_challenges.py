"""Render the static challenge page and README badge from this build's lint results."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from html import escape
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/attestory-hq/attestory"


def profile(login):
    if not re.fullmatch(r"[A-Za-z0-9-]+", login):
        raise ValueError("Expected a GitHub login")
    return f'<a href="https://github.com/{login}">@{login}</a>'


def card_data(report):
    """A case is solved only when both engines meet the labelled expectation."""
    engines = report["engines"]
    rows = engines["Python"]
    js = {row["id"]: row for row in engines["JavaScript"]}
    ids = {row["id"] for row in rows}
    if not ids or len(ids) != len(rows) or ids != js.keys() or len(js) != len(engines["JavaScript"]):
        raise ValueError("Expected matching, unique case IDs in both engines")
    cards = []
    for row in rows:
        other = js[row["id"]]
        if row["status"] in {"error", "incomplete"} or other["status"] in {"error", "incomplete"}:
            raise ValueError("Cannot publish an incomplete run")
        if any(row.get(k) != other.get(k) for k in ("formula", "subtotal", "rule", "value", "intended")):
            raise ValueError("Engines used different inputs")
        expected = "clean" if row["value"] == row["intended"] else "hit"
        cards.append({
            "id": row["id"], "rule": row["rule"], "formula": row["formula"], "subtotal": row.get("subtotal"),
            "value": row["value"], "intended": row["intended"], "python": row["status"], "js": other["status"],
            "solved": row["status"] == other["status"] == expected,
        })
    return cards


def community(challenges, cards):
    by_id = {card["id"]: card for card in cards}
    counts = defaultdict(set)
    entries = []
    if len({item["issue"] for item in challenges}) != len(challenges):
        raise ValueError("Duplicate challenge issue")
    for item in challenges:
        issue = int(item["issue"])
        members = [by_id[key] for key in item["cases"]]
        if not members:
            raise ValueError("Each confirmed challenge needs a case")
        outstanding = [c for c in members if not c["solved"]]
        focus = (outstanding or members)[0]
        label = "Open" if outstanding else "Solved"
        link = f'{REPO}/issues/{issue}'
        credit = f'Reported by {profile(item["reporter"])}'
        counts[item["reporter"]].add("False alarm hunter" if focus["value"] == focus["intended"] else "Bug hunter")
        if item.get("pr"):
            pr = int(item["pr"])
            credit += f' · <a href="{REPO}/pull/{pr}">PR #{pr}</a> by {profile(item["author"])}'
            counts[item["author"]].add("Patch contributor" if outstanding else "Formula fixer")
        entries.append((bool(outstanding), f"""<li><span class="status {label}">{label}</span>
          <div><a href="{link}">#{issue} · {escape(item['title'])}</a><small>{credit}</small></div>
          <a class="try" href="#play" data-case="{escape(focus['id'])}">Try case ↗</a></li>"""))
    wall = "".join(
        f'<li>{profile(user)}<span>{" · ".join(sorted(roles))}</span></li>' for user, roles in sorted(counts.items())
    )
    return sum(opened for opened, _ in entries), "".join(html for _, html in sorted(entries, key=lambda e: not e[0])), wall


def history_rows(cards, revision):
    history = json.loads((ROOT / "benchmarks/lint_history.json").read_text(encoding="utf-8"))
    ids = set(history["cases"])
    original = sorted((c for c in cards if c["id"] in ids), key=lambda c: c["id"])
    inputs = [{k: c[k] for k in ("id", "rule", "formula", "subtotal", "value") if c[k] is not None} for c in original]
    if hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest() != history["inputs_sha256"]:
        raise ValueError("The original benchmark changed. Add a new case ID instead.")
    current = {c["id"] for c in cards if c["solved"]}
    errors = {c["id"] for c in original if c["intended"] != c["value"]}
    entries = []
    for run in history["runs"]:
        missed = set(run["incorrect"])
        if not missed <= ids or not re.fullmatch(r"[a-f0-9]{7,40}", run["revision"]):
            raise ValueError("Invalid history entry")
        entries.append((run["name"], run["revision"], ids - missed))
    entries.append(("Current build", revision, ids & current))
    return "".join(
        f'<li><a href="{REPO}/commit/{sha}">{escape(name)} · {sha}</a><b>{len(passed)} / {len(ids)}</b>'
        f'<small>{len(errors & passed)} of {len(errors)} errors caught · {len(ids - errors - passed)} false alarms</small></li>'
        for name, sha, passed in entries
    )


def build(report, out):
    cards = card_data(report)
    challenges = json.loads((ROOT / "benchmarks/challenges.json").read_text(encoding="utf-8"))
    opened, entries, wall = community(challenges, cards)
    total = len(cards)
    solved = sum(c["solved"] for c in cards)
    revision = report["revision"]
    if not re.fullmatch(r"[a-f0-9]{7,40}(-dirty)?", revision):
        raise ValueError("Invalid revision")
    logo = (ROOT / "desktop/ui/attestory.svg").read_text(encoding="utf-8")
    favicon = next(line for line in (ROOT / "web/index.template.html").read_text(encoding="utf-8").splitlines()
                   if line.startswith('<link rel="icon"'))
    stats = []
    for rule, title in (("ERR001", "Lookups & conditional sums"), ("ERR002", "Subtotals")):
        group = [card for card in cards if card["rule"] == rule]
        stats.append(f'<p>{title}<b>{sum(c["solved"] for c in group)} / {len(group)}</b></p>')
    controls = [c for c in cards if c["value"] == c["intended"]]
    alarms = sum("false alarm" in (c["python"], c["js"]) for c in controls)
    template = Template((ROOT / "web/challenges.template.html").read_text(encoding="utf-8"))
    page = template.substitute(
        history=history_rows(cards, revision.removesuffix("-dirty")),
        logo=logo, favicon=favicon, repo=REPO, revision=revision, sha=revision.removesuffix("-dirty"),
        solved=solved, total=total, stats="".join(stats), alarms=alarms, controls=len(controls),
        open=opened, submitted=len(challenges), closed=len(challenges)-opened, entries=entries, wall=wall,
        cards=json.dumps(cards, separators=(",", ":")).replace("<", r"\u003c"),
    )
    badge = f"""<svg xmlns="http://www.w3.org/2000/svg" width="196" height="28" role="img"
      aria-label="Lint challenges: {solved} of {total} correct">
      <rect width="196" height="28" rx="5" fill="#121410"/>
      <rect x="119" y="2" width="75" height="24" rx="4" fill="#e5fa39"/>
      <g font-family="Verdana,sans-serif" font-size="12" font-weight="bold" text-anchor="middle">
      <text x="60" y="18" fill="white">Lint challenges</text>
      <text x="156" y="18" fill="#121410">{solved} / {total}</text></g></svg>"""
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "score.svg").write_text(badge, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "site/challenges")
    args = parser.parse_args()
    build(json.loads((args.out / "results.json").read_text(encoding="utf-8")), args.out)
