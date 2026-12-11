"""The version-pair benchmark's own logic (docs/BENCHMARK.md): its measures,
splits and generated cases. Fast; LibreOffice isn't needed here."""

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.versions import generate, metrics, suites
from benchmarks.versions.mutations import BY_NAME, MUTATIONS


def _record(truth, outcome, findings=(), known=True):
    return {
        "truth": truth, "outcome": outcome, "findings": list(findings), "affected_known": known,
        "category": "c", "mutation": "m", "documented": "fail",
    }


def _finding(severity, on_target, consequence=None, incomplete=False):
    return {
        "severity": severity, "on_target": on_target, "on_consequence": on_target if consequence is None else consequence,
        "incomplete": incomplete, "kind": "k", "code": None,
    }


def test_incomplete_and_crashes_are_never_detections():
    records = [
        _record("regression", "FAIL"), _record("regression", "PASS"), _record("regression", "INCOMPLETE"),
        _record("regression", "CRASH"), _record("legitimate", "PASS"), _record("legitimate", "FAIL"),
    ]
    s = metrics.summary(records)
    assert (s["recall_decided"]["numerator"], s["recall_decided"]["denominator"]) == (1, 2)
    assert (s["recall_all"]["numerator"], s["recall_all"]["denominator"]) == (1, 4)
    assert (s["precision"]["numerator"], s["precision"]["denominator"]) == (1, 2)
    assert (s["false_pass_rate"]["numerator"], s["false_pass_rate"]["denominator"]) == (1, 4)
    assert (s["false_fail_rate"]["numerator"], s["false_fail_rate"]["denominator"]) == (1, 2)
    assert (s["incomplete_rate"]["numerator"], s["incomplete_rate"]["denominator"]) == (1, 6)
    assert s["crash_rate"]["numerator"] == 1
    for measure in s.values():
        if isinstance(measure, dict) and "definition" in measure:
            assert measure["definition"], "every measure says what it counts"


def test_finding_measures_leave_out_cases_whose_edited_cells_are_unknown():
    records = [
        _record("regression", "FAIL", [_finding("blocking", True), _finding("blocking", False, consequence=True)]),
        _record("legitimate", "FAIL", [_finding("blocking", False)]),
        _record("regression", "FAIL", [_finding("blocking", False)], known=False),  # the labelled corpus
        _record("regression", "INCOMPLETE", [_finding("blocking", False, incomplete=True)]),
    ]
    s = metrics.summary(records)
    assert (s["error_precision"]["numerator"], s["error_precision"]["denominator"]) == (1, 3)
    assert s["error_precision_with_consequences"]["numerator"] == 2


def test_a_family_never_straddles_splits():
    for family in (f"model-{n}" for n in range(200)):
        assert suites.split_of("synthetic", family) == suites.split_of("synthetic", family)
    shares = [suites.split_of("synthetic", f"model-{n}") for n in range(1000)]
    assert 0.2 < shares.count("heldout") / len(shares) < 0.4


def test_generation_and_mutations_are_deterministic():
    assert generate.model(7) == generate.model(7)
    assert generate.model(7) != generate.model(8)
    base = generate.model(3)
    for mutation in MUTATIONS:
        first = mutation.apply(base, random.Random(f"x:{mutation.name}"))
        second = mutation.apply(base, random.Random(f"x:{mutation.name}"))
        if first is None:
            assert second is None
            continue
        assert first.candidate == second.candidate and first.affected == second.affected, mutation.name


def test_most_mutations_find_a_site_in_a_generated_model():
    # Without recalculation there are no saved values: formula_to_constant and
    # the result checks need LibreOffice; the rest must apply.
    base = generate.model(5)
    applied = {m.name for m in MUTATIONS if m.apply(base, random.Random(m.name)) is not None}
    assert set(BY_NAME) - applied <= {"formula_to_constant", "reference_made_relative"}


def test_the_labelled_corpus_is_a_suite_as_labelled():
    cases = suites.fixtures()
    assert len(cases) >= 50
    assert {c.truth for c in cases} == {"regression", "legitimate"}
    assert all(c.split == "dev" for c in cases)
