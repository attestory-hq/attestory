"""Public challenges count only dual-engine successes and preserve the release cohort."""

import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.lint import cases, score
from scripts.build_challenges import build, card_data, community, history_rows


def _report():
    rows = []
    for case in cases():
        row = score(case, "PASS", {})
        row["status"] = "hit" if row["broken"] else "clean"
        rows.append(row)
    return {"revision": "abcd123", "engines": {"Python": rows, "JavaScript": [dict(r) for r in rows]}}


def test_page_badge_and_history_share_the_dual_engine_score(tmp_path):
    report = _report()
    cases_js = report["engines"]["JavaScript"]
    n = len(cases_js)
    next(c for c in cases_js if c["id"] == "lookup-grouped")["status"] = "miss"
    build(report, tmp_path)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    badge = ElementTree.parse(tmp_path / "score.svg").getroot()
    assert f'{n - 1} of {n} correct' in badge.attrib["aria-label"]
    assert f'{n - 1} <span>/ {n} correct' in html
    assert 'data-case="lookup-grouped"' in html
    assert "Current build · abcd123</a><b>37 / 38" in html
    assert "27 / 38" in html and "30 / 38" in html
    assert "template=missed_problem.yml" in html and "template=false_alarm.yml" in html
    assert "$cards" not in html


def test_unknown_cases_and_incomplete_results_cannot_be_published():
    report = _report()
    js = report["engines"]["JavaScript"]
    js[0]["status"] = "incomplete"
    with pytest.raises(ValueError, match="incomplete"):
        card_data(report)
    js.pop(0)
    with pytest.raises(ValueError, match="matching"):
        card_data(report)


def test_challenge_wall_links_issues_once_and_escapes_text():
    cards = card_data(_report())
    item = {"issue": 11, "cases": ["lookup-grouped", "lookup-nested"], "title": "A < B", "reporter": "someone"}
    count, html, wall = community([item], cards)
    assert count == 0 and "Solved" in html and "A &lt; B" in html
    assert "@someone" in wall
    next(c for c in cards if c["id"] == "lookup-nested")["solved"] = False
    count, html, _ = community([item], cards)
    assert count == 1 and 'data-case="lookup-nested"' in html
    with pytest.raises(ValueError, match="Duplicate"):
        community([item, item], cards)


def test_history_ignores_new_cases_but_detects_changed_formulas():
    cards = card_data(_report())
    cards.append({**cards[0], "id": "a-new-case", "solved": False})
    assert "38 / 38" in history_rows(cards, "abcd123")
    next(c for c in cards if c["id"] == "lookup-aligned")["formula"] = "=0"
    with pytest.raises(ValueError, match="benchmark changed"):
        history_rows(cards, "abcd123")
