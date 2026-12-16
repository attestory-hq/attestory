"""The game's questions: calculated answers, complexity levels, a fresh pool."""

import json
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.lint import cases, workbook
from game.evaluate import Error, Sheet, Unsupported
from game.generate import AMOUNTS, complexity, level, questions, sales

POOL = ROOT / "game" / "pool.json"
VERIFICATION = ROOT / "game" / "verification.json"


def calc(formula, total=None):
    return Sheet(sales(total, formula)).value("E2")


def test_evaluator_reproduces_every_benchmark_result():
    for case in cases():
        sheets, _ = workbook(case)
        assert Sheet(sheets["Sales"]).value("E2") == case["value"], case["id"]


@pytest.mark.parametrize(("formula", "total", "expected"), [
    ('=SUMIFS(B3:B6,A2:A5,"North")', None, 250),
    ('=SUMIF(A2:A5,"North",B3)', None, 250),  # sized to the criteria range
    ('=SUMIFS(B3:B5,A2:A5,"North")', None, Error("#VALUE!")),  # shapes differ
    ('=INDEX(B2:B5,MATCH("West",A2:A5,0)+1)', None, Error("#REF!")),
    ('=MATCH("Nowhere",A2:A5,0)', None, Error("#N/A")),
    ('=IFERROR(MATCH("Nowhere",A2:A5,0),7)', None, 7),
    ('=XLOOKUP("North",A2:A5,B3:B5)', None, Error("#VALUE!")),
    ('=INDEX(B1:B4,MATCH("North",A2:A5,0))', None, "Amount"),
    ('=SUMIFS(B2:B5,A2:A5,"East",OFFSET(C2,0,0,4,1),1)', None, 300),
    ("=ROUND(2.5,0)+ROUND(-2.5,0)*10", None, -27),  # halves away from zero
    ("=SUBTOTAL(9,B2:B6)", "=SUBTOTAL(9,B2:B5)", 1050),  # skips the SUBTOTAL in B6
    ("=SUBTOTAL(9,B2:B6)", "=SUM(B2:B5)", 2100),
    ("=SUM(B2:B6)/0", "=SUM(B2:B5)", Error("#DIV/0!")),
])
def test_evaluator_follows_excel(formula, total, expected):
    assert calc(formula, total) == expected


@pytest.mark.parametrize("formula", ["=VLOOKUP(1,A2:B5,2,0)", '=SUMIFS(B2:B5,A2:A5,">1")', "=Other!B2"])
def test_evaluator_refuses_what_it_does_not_calculate(formula):
    with pytest.raises(Unsupported):
        calc(formula)


@pytest.mark.parametrize(("formula", "score", "expected_level"), [
    ("=SUM(B2:B6)", 1, 1),
    ("=((SUM($B$2 : $B$6)))", 1, 1),  # brackets, $ and spaces add nothing
    ("=+SUM(B2:B5)", 1, 1),
    ('=XLOOKUP("North",A2:A5,B3:B6)', 1, 1),
    ("=SUM(B2:B5)+B6", 2, 2),
    ('=SUMIFS(B2:B5,A2:A5,"North",C2:C5,1)', 2, 2),
    ('=INDEX(B2:B5,MATCH("North",A2:A5,0))', 3, 2),
    ('=INDEX(B1:B5,MATCH("North",A2:A5,0)+1)', 4, 3),
    ("=ROUND(SUM(B2:B6)-B6,0)", 4, 3),
])
def test_complexity_sets_the_level(formula, score, expected_level):
    assert complexity(formula) == score
    assert level(score) == expected_level


def test_answers_come_from_the_calculation_and_hold_on_other_sheets():
    pool = questions()
    assert len({q["id"] for q in pool}) == len(pool) >= 300
    for q in pool:
        assert q["answer"] == ("no" if q["value"] != q["intended"] else "yes")
        assert q["question"].startswith("Does E2 return ") and q["question"].endswith("?")
    # Right only by luck: correct on the sheet shown, wrong once rows move.
    assert not any(q["formula"] == '=INDEX(B1:B4,MATCH("North",A2:A5,0)+1)' for q in pool)
    assert any(q["formula"] == '=INDEX(B1:B5,MATCH("North",A2:A5,0)+1)' and q["answer"] == "yes" for q in pool)
    assert sum(AMOUNTS) == 1050


def _saved():
    return json.loads(POOL.read_text(encoding="utf-8"))["questions"]


def test_every_level_mixes_mistakes_and_correct_formulas():
    pool = _saved()
    for number in (1, 2, 3):
        answers = Counter(q["answer"] for q in pool if q["level"] == number)
        total = answers["no"] + answers["yes"]
        assert total >= 80, number
        assert min(answers.values()) / total >= 0.3, (number, answers)


def test_every_question_shipped_was_confirmed_by_excel_and_libreoffice():
    """Re-run scripts/verify_game_pool.py on a Mac after changing the questions."""
    checks = json.loads(VERIFICATION.read_text(encoding="utf-8"))
    assert set(checks["applications"]) == {"LibreOffice", "Excel"}
    generated = questions()
    assert {q["id"] for q in generated} <= set(checks["results"]), "questions not yet verified"
    saved = _saved()
    for q in saved:
        found = checks["results"][q["id"]]
        assert found == {"LibreOffice": q["value"], "Excel": q["value"]}, q["formula"]
    # Left out only when an application couldn't calculate the formula
    # (Excel 2016 has no XLOOKUP), never because it disagreed.
    shipped = {q["id"] for q in saved}
    for q in generated:
        if q["id"] not in shipped:
            assert None in checks["results"][q["id"]].values(), q["formula"]
            assert "XLOOKUP" in q["formula"]


def test_pool_file_is_up_to_date():
    """Rebuild with scripts/build_game_pool.py (it also runs both engines)."""
    saved = _saved()
    shipped = {q["id"] for q in saved}
    assert [{k: v for k, v in q.items() if k != "attestory"} for q in saved] == [
        q for q in questions() if q["id"] in shipped
    ]
    assert all(isinstance(q["attestory"], list) for q in saved)
