"""scripts/compare_benchmarks.py: a change fails the version benchmark when a
case got worse than on the base branch, never when it only got better."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_benchmarks import changes


def _record(case, truth, outcome, kinds=()):
    findings = [{"kind": kind, "severity": "blocking"} for kind in kinds]
    return case, {"id": case, "truth": truth, "outcome": outcome, "findings": findings}


def _run(*records):
    return dict(records)


def test_a_missed_regression_and_a_new_false_alarm_are_worse():
    base = _run(_record("a/regression", "regression", "FAIL"), _record("b/legit", "legitimate", "PASS"),
                _record("c/crash", "regression", "FAIL"))
    head = _run(_record("a/regression", "regression", "PASS"),
                _record("b/legit", "legitimate", "FAIL", ["formula_removed"]),
                ("c/crash", {"id": "c/crash", "truth": "regression", "outcome": "CRASH", "error": "boom",
                             "findings": []}))
    found = changes(base, head)
    assert found["worse"] == [
        "a/regression: regression no longer fails (PASS)",
        "b/legit: legitimate edit now fails (formula_removed)",
        "c/crash: crashed (boom)",
    ]
    assert found["better"] == []


def test_improvements_and_new_cases_are_listed_but_not_worse():
    base = _run(_record("a/regression", "regression", "PASS"), _record("b/legit", "legitimate", "FAIL"),
                _record("gone", "legitimate", "PASS"))
    head = _run(_record("a/regression", "regression", "FAIL"), _record("b/legit", "legitimate", "PASS"),
                _record("new", "regression", "PASS"))
    found = changes(base, head)
    assert found["worse"] == []
    assert found["better"] == ["a/regression: regression now fails", "b/legit: legitimate edit now passes"]
    assert found["only_head"] == ["new"]
    assert found["only_base"] == ["gone"]


def test_the_script_exits_1_only_when_a_case_got_worse(tmp_path: Path):
    def write(name, *records):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps({"records": [record for _, record in records]}))
        return str(path)

    base = write("base", _record("a", "regression", "FAIL"))
    worse = write("worse", _record("a", "regression", "PASS"))
    same = write("same", _record("a", "regression", "FAIL"))
    script = str(ROOT / "scripts" / "compare_benchmarks.py")
    assert subprocess.run([sys.executable, script, base, worse], capture_output=True, check=False).returncode == 1
    assert subprocess.run([sys.executable, script, base, same], capture_output=True, check=False).returncode == 0
