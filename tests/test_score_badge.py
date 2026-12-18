"""The README badge counts only dual-engine successes and preserves the original cases."""

import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.lint import cases, score
from scripts.build_score_badge import build, card_data, check_original


def _report():
    rows = []
    for case in cases():
        row = score(case, "PASS", {})
        row["status"] = "hit" if row["broken"] else "clean"
        rows.append(row)
    return {"revision": "abcd123", "engines": {"Python": rows, "JavaScript": [dict(r) for r in rows]}}


def test_badge_counts_a_case_only_when_both_engines_get_it_right(tmp_path):
    report = _report()
    cases_js = report["engines"]["JavaScript"]
    n = len(cases_js)
    next(c for c in cases_js if c["id"] == "lookup-grouped")["status"] = "miss"
    build(report, tmp_path)
    badge = ElementTree.parse(tmp_path / "score.svg").getroot()
    assert f"{n - 1} of {n} correct" in badge.attrib["aria-label"]
    assert [p.name for p in tmp_path.iterdir()] == ["score.svg"]


def test_unknown_cases_and_incomplete_results_cannot_be_published():
    report = _report()
    js = report["engines"]["JavaScript"]
    js[0]["status"] = "incomplete"
    with pytest.raises(ValueError, match="incomplete"):
        card_data(report)
    js.pop(0)
    with pytest.raises(ValueError, match="matching"):
        card_data(report)


def test_new_cases_are_allowed_but_changed_original_formulas_are_not():
    cards = card_data(_report())
    cards.append({**cards[0], "id": "a-new-case", "solved": False})
    check_original(cards)
    next(c for c in cards if c["id"] == "lookup-aligned")["formula"] = "=0"
    with pytest.raises(ValueError, match="benchmark changed"):
        check_original(cards)
