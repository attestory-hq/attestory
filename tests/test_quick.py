"""The 60-second round: verified questions Attestory answers right, picked fairly."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build_quick import POOL, ROUND, eligible, page

QUESTIONS = json.loads(POOL.read_text(encoding="utf-8"))["questions"]


def test_only_questions_attestory_answers_right_take_part():
    chosen = eligible(QUESTIONS)
    assert len(chosen) >= 250
    for q in chosen:
        assert bool(q["attestory"]) == (q["answer"] == "no")
    for level in set(ROUND):
        answers = {q["answer"] for q in chosen if q["level"] == level}
        assert answers == {"yes", "no"}, level


def test_page_makes_no_request_and_hides_the_answers():
    html = page(QUESTIONS)
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "default-src 'none'" in policy and "connect-src" not in policy
    assert not re.search(r"<script[^>]*\bsrc=|fetch\(|XMLHttpRequest|sendBeacon", html)
    assert not re.search(r"\$[a-z]+", html)
    game = re.search(r'<script id="game" type="application/json">(.*?)</script>', html, re.DOTALL).group(1)
    assert '"answer"' not in game and "E2 returns" not in game and '"attestory"' not in game


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_every_round_has_the_levels_distinct_patterns_and_both_answers(tmp_path):
    script = re.search(r"<script>(.*?)</script>", page(QUESTIONS), re.DOTALL).group(1)
    game = re.search(r'<script id="game" type="application/json">(.*?)</script>', page(QUESTIONS), re.DOTALL).group(1)
    logic = script[script.index("const KEY"):script.index("$highlight") if "$highlight" in script
                   else script.index("const COLORS")]
    logic += script[script.index("function seeded"):script.index("const day =")]
    probe = tmp_path / "pick.js"
    probe.write_text(
        f"const game = {game};\n{logic}\n"
        "const out = [];\n"
        "for (let d = 0; d < 400; d++) {\n"
        "  const r = pick('2027-01-' + d);\n"
        "  out.push(r.map(q => [q.level, q.pattern, answers.get(q.id).answer, q.complexity]));\n"
        "}\n"
        "console.log(JSON.stringify([out, pick('2027-01-01').map(q => q.id), pick('2027-01-01').map(q => q.id)]));\n",
        encoding="utf-8",
    )
    rounds, first, again = json.loads(
        subprocess.run(["node", str(probe)], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert first == again  # the same day gives everyone the same round
    for r in rounds:
        assert [level for level, _, _, _ in r] == list(ROUND)
        assert [(level, score) for level, _, _, score in r] == sorted((level, score) for level, _, _, score in r)
        assert len({pattern for _, pattern, _, _ in r}) == len(r)
        assert sum(answer == "no" for _, _, answer, _ in r) in (2, 3)
    assert len({tuple(p for _, p, _, _ in r) for r in rounds}) > 350  # rounds differ from day to day


def test_game_pages_carry_the_brand_of_the_homepage():
    """game.css repeats the homepage's colours; it must not drift from them."""
    def colours(css):
        return dict(re.findall(r"(--[a-z]+):(#[0-9a-f]{6})", re.search(r":root\{([^}]*)\}", css).group(1)))
    home = colours((ROOT / "web" / "index.template.html").read_text(encoding="utf-8"))
    games = colours((ROOT / "web" / "game.css").read_text(encoding="utf-8"))
    assert {k: games.get(k) for k in home} == home
    logo = (ROOT / "desktop" / "ui" / "attestory.svg").read_text(encoding="utf-8")
    html = page(QUESTIONS)
    assert logo in html and 'class="band mast"' in html and 'class="band hero"' in html


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_every_score_gets_a_verdict_and_only_a_perfect_one_the_title(tmp_path):
    probe = tmp_path / "verdict.js"
    probe.write_text((ROOT / "web" / "verdict.js").read_text(encoding="utf-8") + (
        "const out = [];\n"
        "for (const total of [3, 5]) for (let score = 0; score <= total; score++)\n"
        "  out.push([score, total, verdict(score, total, 52)]);\n"
        "console.log(JSON.stringify(out));\n"), encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(probe)], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    for score, total, v in out:
        assert all(v[k] for k in ("badge", "title", "line", "cta"))
        assert ("Excel master" in v["badge"]) == (score == total)
        assert "Attestory" in v["line"]
    perfect = next(v for score, total, v in out if score == total == 5)
    assert "saved you about 0:51" in perfect["line"] and "0:52" in perfect["cta"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_result_scales_the_players_own_pace_to_a_real_workbook(tmp_path):
    probe = tmp_path / "scale.js"
    probe.write_text((ROOT / "web" / "verdict.js").read_text(encoding="utf-8") + (
        "console.log(JSON.stringify([[41, 5], [0, 5], [3, 5], [5, 5], [1000, 5]].map(a => atScale(...a))));\n"), encoding="utf-8")
    slow, instant, quick, hour, glacial = json.loads(
        subprocess.run(["node", str(probe)], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
    assert "5,000 formulas would take you about 11 hours" in slow
    assert "about 17 minutes" in instant  # under a second counts as one
    assert "about 50 minutes" in quick and "about an hour" in hour
    assert "about 278 hours" in glacial
    assert all(line.endswith("Attestory checks one that size in a few seconds.") for line in (slow, instant, hour))


def test_the_ranges_are_outlined_only_after_answering():
    html = (ROOT / "web" / "quick.template.html").read_text(encoding="utf-8")
    ask = html[html.index("function ask("):html.index("function answer(")]
    answer = html[html.index("function answer("):html.index("function next(")]
    assert "marks.show" not in ask and "marks.clear()" in ask
    assert "marks.show(q.formula)" in answer


def test_every_rule_attestory_reports_is_explained_in_plain_words():
    from scripts.build_quick import RULES
    codes = {code for q in eligible(QUESTIONS) for code in q["attestory"]}
    assert codes <= set(RULES), codes - set(RULES)


def test_link_previews_show_the_games_own_image(tmp_path, monkeypatch):
    """Re-render with scripts/render_quick_preview.py after changing the brand."""
    import struct

    from scripts.build_quick import PREVIEW, main

    assert PREVIEW.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", PREVIEW.read_bytes()[16:24]) == (1200, 630)
    html = page(QUESTIONS)
    assert '<meta property="og:image" content="https://getattestory.com/quick/preview.png">' in html
    out = tmp_path / "quick" / "index.html"
    monkeypatch.setattr(sys, "argv", ["build_quick.py", "--out", str(out)])
    assert main() == 0
    assert (out.parent / "preview.png").read_bytes() == PREVIEW.read_bytes()
