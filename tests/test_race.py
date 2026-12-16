"""The race page: a planted-mistake sheet whose every claim is calculated."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from attestory.core import read_workbook
from attestory.core.lint import lint
from game.race import race, sheets, values
from scripts.build_race import DATA, VERIFICATION, _hash, page, workbook

SAVED = json.loads(DATA.read_text(encoding="utf-8"))


def test_race_file_is_up_to_date():
    """Rebuild with python scripts/build_race.py data (it runs both engines)."""
    saved = {**SAVED, "mistakes": {r: {k: v for k, v in m.items() if k != "attestory"}
                                   for r, m in SAVED["mistakes"].items()}}
    assert saved == race()
    assert all(m["attestory"]["title"] for m in SAVED["mistakes"].values())


def test_each_mistake_changes_its_value_and_only_its_dependents_go_wrong():
    clean, planted = sheets()
    right, shown = values(clean), values(planted)
    changed = {ref for ref in planted if shown[ref] != right[ref]}
    assert changed == set(SAVED["mistakes"]) | set(SAVED["affected"])
    assert len(SAVED["mistakes"]) == 3
    for ref, mistake in SAVED["mistakes"].items():
        assert clean[ref] != planted[ref] == mistake["formula"]


def test_every_value_was_confirmed_by_excel_and_libreoffice():
    checks = json.loads(VERIFICATION.read_text(encoding="utf-8"))["race"]
    for name, cells in zip(("race-clean", "race-planted"), sheets(), strict=True):
        expected = values(cells)
        formulas = {ref for ref, v in cells.items() if str(v).startswith("=")}
        assert set(checks[name]) == formulas
        for ref in formulas:
            assert checks[name][ref] == {"LibreOffice": expected[ref], "Excel": expected[ref]}, (name, ref)


def test_attestory_flags_exactly_the_mistakes_in_the_file_players_download():
    report = lint(read_workbook(workbook(SAVED))).to_dict()
    assert {f["location"] for f in report["findings"]} == {f"Sales!{ref}" for ref in SAVED["mistakes"]}


def test_page_makes_no_request_and_hides_the_answers():
    html = page(SAVED)
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "default-src 'none'" in policy and "connect-src" not in policy
    assert not re.search(r"<script[^>]*\bsrc=|fetch\(|XMLHttpRequest|sendBeacon", html)
    assert not re.search(r"\$[a-z]+", html)  # every template field filled ($F$2 is a reference)
    for mistake in SAVED["mistakes"].values():
        assert mistake["attestory"]["title"] not in html
        assert mistake["clean"] not in html
    game = json.loads(re.search(r'<script id="game" type="application/json">(.*?)</script>', html, re.DOTALL).group(1))
    assert sorted(game["mistakes"]) == sorted(_hash(ref) for ref in SAVED["mistakes"])


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_page_script_checks_and_reveals_the_same_answers(tmp_path):
    html = page(SAVED)
    script = re.search(r"<script>(.*?)</script>", html, re.DOTALL).group(1)
    key = re.search(r'const KEY = "(.*?)"', script).group(1)
    functions = script[script.index("function hash"):script.index("const isMistake")]
    game = re.search(r'<script id="game" type="application/json">(.*?)</script>', html, re.DOTALL).group(1)
    probe = tmp_path / "probe.js"
    probe.write_text(
        f"const KEY = {json.dumps(key)};\nconst game = {game};\n{functions}\n"
        "const refs = Object.keys(game.cells);\n"
        "console.log(JSON.stringify({mistakes: refs.filter(r => game.mistakes.includes(hash(r))).sort(),"
        " affected: refs.filter(r => game.affected.includes(hash(r))).sort(),"
        " reveal: Object.keys(unscramble(game.reveal)).sort()}));\n",
        encoding="utf-8",
    )
    out = json.loads(subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True).stdout)
    assert out == {"mistakes": sorted(SAVED["mistakes"]), "affected": sorted(SAVED["affected"]),
                   "reveal": sorted(SAVED["mistakes"])}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_selecting_a_formula_outlines_the_ranges_it_uses(tmp_path):
    """As Excel does: each reference, with $ signs, and never text in quotes."""
    script = re.search(r"<script>(.*?)</script>", page(SAVED), re.DOTALL).group(1)
    parser = script[script.index("const COLORS"):script.index("function highlighter")]
    formulas = ["=SUMIFS($F$3:$F$21,$A$2:$A$20,H4)", "=SUM(E7:E10,E9)", '=SUMIFS(F2:F5,A2:A5,"B12")']
    probe = tmp_path / "refs.js"
    probe.write_text(
        parser + f"\nconsole.log(JSON.stringify({json.dumps(formulas)}.map(f => references(f).map("
        "r => [r.text, letters(r.left) + r.top, letters(r.right) + r.bottom]))));\n",
        encoding="utf-8",
    )
    out = json.loads(subprocess.run(["node", str(probe)], capture_output=True, text=True, check=True).stdout)
    assert out == [
        [["$F$3:$F$21", "F3", "F21"], ["$A$2:$A$20", "A2", "A20"], ["H4", "H4", "H4"]],
        [["E7:E10", "E7", "E10"], ["E9", "E9", "E9"]],
        [["F2:F5", "F2", "F5"], ["A2:A5", "A2", "A5"]],
    ]
