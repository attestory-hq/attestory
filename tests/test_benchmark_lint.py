"""Independent checks for the standalone lint benchmark and its labelled inputs."""

import sys
from pathlib import Path

from metamorphic.model import Model, build

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from attestory.core import read_workbook
from benchmarks.lint import (
    KINDS,
    TARGET,
    cases,
    measures,
    ratio,
    score,
    scorecard,
    workbook,
)


def test_sales_cases_have_distinct_ids_and_saved_numeric_results():
    suite = cases()
    assert len({c["id"] for c in suite}) == len(suite) >= 38
    for case in suite:
        assert case["rule"] == ("ERR002" if "subtotal" in case else "ERR001")
        snapshot = read_workbook(build(Model(*workbook(case))))
        assert snapshot.cells[TARGET].formula == case["formula"]
        assert snapshot.cells[TARGET].value == case["value"]


def test_precision_requires_the_expected_rule_severity_and_cell():
    broken = {"id": "shift", "rule": "ERR001", "value": 250}
    control = {**broken, "id": "aligned", "value": 100}
    correct = ("ERR001", KINDS["ERR001"], "blocking")
    hit = score(broken, "FAIL", {TARGET: {correct}})
    miss = score(broken, "PASS", {})
    alarm = score(control, "FAIL", {TARGET: {correct}})
    clean = score(control, "PASS", {})
    off = score(broken, "FAIL", {"Sales!B6": {correct}})
    assert off["status"] == "off-target"
    for other in [("ERR002", KINDS["ERR002"], "blocking"), (*correct[:2], "review")]:
        assert score(broken, "FAIL", {TARGET: {other}})["status"] == "off-target"
    rows = [hit, miss, alarm, clean, off, score(control, "INCOMPLETE", {}), score(broken, "ERROR", {}, "crash")]
    assert measures(rows) == {
        "Correct": (2, 7), "Recall": (1, 4), "Precision": (1, 3),
        "False alarm rate": (1, 3), "Undecided": (2, 7),
    }
    assert ratio(0, 0) == "—"
    assert "`shift` — miss (Python)" in scorecard({"Python": [miss], "JavaScript": [hit]}, "test")
