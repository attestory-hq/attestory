"""Render the README's lint score badge from this build's lint results."""

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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


def check_original(cards):
    """The release history in benchmarks/lint_history.json scores the original cases, so they must not change."""
    history = json.loads((ROOT / "benchmarks/lint_history.json").read_text(encoding="utf-8"))
    ids = set(history["cases"])
    original = sorted((c for c in cards if c["id"] in ids), key=lambda c: c["id"])
    inputs = [{k: c[k] for k in ("id", "rule", "formula", "subtotal", "value") if c[k] is not None} for c in original]
    if hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest() != history["inputs_sha256"]:
        raise ValueError("The original benchmark changed. Add a new case ID instead.")


def build(report, out):
    cards = card_data(report)
    check_original(cards)
    total = len(cards)
    solved = sum(c["solved"] for c in cards)
    badge = f"""<svg xmlns="http://www.w3.org/2000/svg" width="196" height="28" role="img"
      aria-label="Lint benchmark: {solved} of {total} correct">
      <rect width="196" height="28" rx="5" fill="#121410"/>
      <rect x="119" y="2" width="75" height="24" rx="4" fill="#e5fa39"/>
      <g font-family="Verdana,sans-serif" font-size="12" font-weight="bold" text-anchor="middle">
      <text x="60" y="18" fill="white">Lint benchmark</text>
      <text x="156" y="18" fill="#121410">{solved} / {total}</text></g></svg>"""
    out.mkdir(parents=True, exist_ok=True)
    (out / "score.svg").write_text(badge, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    # The badge keeps its published address, /challenges/score.svg, so existing links still work.
    parser.add_argument("--out", type=Path, default=ROOT / "site/challenges")
    args = parser.parse_args()
    build(json.loads((args.out / "results.json").read_text(encoding="utf-8")), args.out)
