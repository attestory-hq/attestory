"""Metamorphic properties of lint and compare (docs/METAMORPHIC.md).

Generated workbooks, transformed in ways whose effect on the findings is
known, checked in Python and JavaScript. A bounded set of seeds runs here;
scripts/metamorphic.py runs many more. ATTESTORY_METAMORPHIC_SEEDS=N sets
how many seeds run here (default 5).
"""

import os

import pytest
from metamorphic.engine import node_available
from metamorphic.properties import PROPERTIES
from metamorphic.regressions import BY_KEY, FIXTURES, known
from metamorphic.runner import run

SEEDS = range(int(os.environ.get("ATTESTORY_METAMORPHIC_SEEDS", "5")))


@pytest.fixture(scope="module")
def failures():
    found, count = run(PROPERTIES, SEEDS, javascript=True)
    assert count >= len(PROPERTIES), "too few cases generated"
    return found


@pytest.mark.parametrize("prop", [p.name for p in PROPERTIES])
def test_property_holds(prop, failures):
    """Every failure of this property is a known defect (regressions.py)."""
    unknown = [f for f in failures if f.prop == prop and not known(prop, f.problems)]
    assert not unknown, "\n".join(
        f"seed {f.seed} ({f.engine}): {f.case.layout.literal()} {f.case.choice}\n  " + "\n  ".join(f.problems[:5])
        for f in unknown
    )


def test_both_engines_ran(failures):
    if not node_available():  # as the other JavaScript tests: skipped without node
        pytest.skip("node is not installed: the properties ran in Python only")


@pytest.mark.parametrize("key", sorted(FIXTURES))
@pytest.mark.parametrize("javascript", [False, True], ids=["python", "javascript"])
def test_regression_fixture(key, javascript):
    if javascript and not node_available():
        pytest.skip("node is not installed")
    problems = FIXTURES[key](javascript=javascript)
    if key in BY_KEY:
        defect = BY_KEY[key]
        if problems:
            pytest.xfail(f"{defect.issue}: {defect.summary}")
        pytest.fail(f"{key} now passes: remove its known-defect entry and keep the fixture")
    assert not problems, problems
