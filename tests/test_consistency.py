"""The consistency harness must detect shared defects as well as product drift."""

import copy
import hashlib
import json

import pytest

from scripts.consistency.cases import generate
from scripts.consistency.compare import analyze, diff_findings
from scripts.consistency.runner import steps


def test_fixtures_are_repeatable_and_paired(tmp_path):
    cases = generate(tmp_path)
    assert len({c["id"] for c in cases}) == len(cases) >= 30
    assert cases == generate(tmp_path)
    jobs = list(steps(cases, tmp_path))
    assert len(jobs) == 5 * len(cases)
    for row, paths in jobs:
        for v, p in zip(row["versions"], paths, strict=True):
            assert hashlib.sha256(p.read_bytes()).hexdigest() == v["sha256"]
        spec = json.loads(
            (paths[0].parent / "expected-results.json").read_text(encoding="utf8")
        )
        assert spec["saves"][row["step"]] == row["versions"][-1]


def clean():
    report = {"candidate_sha256": "a", "outcome": "PASS", "checks": [], "findings": []}
    return {
        "mode": "lint",
        "versions": [{"blocking": [], "sha256": "a"}],
        "cli": {"report": copy.deepcopy(report), "exit": 0},
        "web": {"report": copy.deepcopy(report), "digests": ["a"], "visible": "PASS"},
        "desktop": {
            "report": copy.deepcopy(report),
            "status": {"outcome": "PASS"},
            "items": [],
            "sections": [],
        },
    }


def test_all_three_can_agree_and_be_wrong():
    row = clean()
    assert analyze(row)["state"] == "match"
    row["versions"][0]["blocking"] = ["ERR006 Sheet!C5"]
    assert analyze(row)["state"] == "difference"


@pytest.mark.parametrize(
    ("key", "change"),
    [
        ("cli", {"exit": 1}),
        ("web", {"visible": "FAIL"}),
        ("web", {"digests": ["other"]}),
        ("desktop", {"error": "timeout"}),
        ("desktop", {"status": {"outcome": "FAIL"}}),
    ],
)
def test_interface_drift_or_failure(key, change):
    row = clean()
    row[key].update(change)
    assert analyze(row)["issues"]


def test_order_is_irrelevant_but_multiplicity_and_advice_matter():
    a = {
        "kind": "error",
        "location": "A!B2",
        "severity": "blocking",
        "explanation": "broken",
        "next_step": "replace",
    }
    b = {**a, "location": "A!B3"}
    assert not diff_findings([a, b], [b, a])
    assert diff_findings([a, b], [a, a])
    assert diff_findings([a], [{**a, "next_step": "different"}])


def test_duplicate_active_desktop_finding_is_not_hidden_by_matching_reports():
    row = clean()
    row["mode"] = "compare"
    row["versions"].insert(0, {"blocking": [], "sha256": "b"})
    row["versions"][1].update(required=None, comparison={"blocking": [], "review": []})
    row["web"]["digests"] = ["b", "a"]
    for k in ("cli", "desktop", "web"):
        row[k]["report"]["baseline_sha256"] = "b"
    row["desktop"].update(
        sections=["new"],
        items=[
            {
                "code": "ERR004",
                "location": "Model!C5",
                "severity": "blocking",
                "section": "new",
            }
        ]
        * 2,
    )
    assert any("Active findings" in i for i in analyze(row)["issues"])
