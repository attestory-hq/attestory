"""Every case of the labelled corpus, through the Python and the JS cores.

tests/fixtures/corpus/cases.yaml lists must-fail edits (pasted values,
narrowed ranges, plugs, formulas saved as text, redirected names, rows moved
by a script, new errors, numbers saved as text, deleted sheets) and must-pass
edits that resemble them (input changes, rows inserted, deleted or sorted in
Excel, extended ranges, renamed sheets, ROUND), and edits to a small finance
model (DCF, comps, GAAP bridge) saved by Excel and by a script; the finance
edits Attestory misses so far are marked known_issue. Each must get its labelled
outcome and blocking findings from attestory.core, and the browser's
JavaScript core must produce the same report.
"""

import json
import shutil
import subprocess
from pathlib import Path

import corpus_workbooks
import pytest
import yaml

from attestory.core import audit, read_workbook

ROOT = Path(__file__).resolve().parents[1]
CORPUS = yaml.safe_load(
    (ROOT / "tests" / "fixtures" / "corpus" / "cases.yaml").read_text(encoding="utf-8")
)
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"
CASES = CORPUS["cases"]


# ------------------------------------------------------------------ building


def build(reference) -> bytes:
    return corpus_workbooks.build(reference, CORPUS["workbooks"])


# ------------------------------------------------------------------ running


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("corpus")
    manifest = []
    for case in CASES:
        entry = {"id": case["id"], "rules": None, "artifact": None}
        for role, key in (("baseline", "original"), ("candidate", "edited")):
            path = tmp_path / f"{case['id']}_{role}.xlsx"
            path.write_bytes(build(case[role]))
            entry[key] = str(path)
        manifest.append(entry)
    python = {}
    for entry in manifest:
        original, edited = read_workbook(entry["original"]), read_workbook(entry["edited"])
        python[entry["id"]] = {
            "original": original.to_dict(),
            "edited": edited.to_dict(),
            "report": audit(original, edited).to_dict(),
        }
    javascript = None
    if shutil.which("node") is not None:
        (tmp_path / "manifest.json").write_text(json.dumps({"cases": manifest}), encoding="utf-8")
        run = subprocess.run(
            ["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr
        javascript = json.loads((tmp_path / "js.json").read_text(encoding="utf-8"))
    return python, javascript


def test_corpus_is_labelled_consistently():
    ids = [case["id"] for case in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        assert case["label"] in {"must-fail", "must-pass"}, case["id"]
        assert case["expected_outcome"] == ("FAIL" if case["label"] == "must-fail" else "PASS")
        if case["label"] == "must-pass" or not case.get("known_issue"):
            assert bool(case.get("expected_blocking")) == (case["label"] == "must-fail"), case["id"]
        assert case.get("description"), case["id"]
        assert set(case) <= {
            "id", "label", "description", "baseline", "candidate",
            "expected_outcome", "expected_blocking", "expected_review", "known_issue",
        }, case["id"]
    labels = {case["label"] for case in CASES}
    assert labels == {"must-fail", "must-pass"}


def _param(case: dict):
    # A known_issue case is labelled with the right answer, which the core
    # doesn't give yet; it fails here until the issue is fixed.
    marks = [pytest.mark.xfail(reason=case["known_issue"], strict=True)] if case.get(
        "known_issue"
    ) else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.mark.parametrize("case", [_param(case) for case in CASES])
def test_corpus_case(case, reports):
    python, javascript = reports
    report = python[case["id"]]["report"]
    found = [(f["kind"], f["location"]) for f in report["findings"]]

    assert report["outcome"] == case["expected_outcome"], found
    if case["label"] == "must-pass" or "expected_blocking" in case:
        blocking = sorted(f["kind"] for f in report["findings"] if f["severity"] == "blocking")
        assert blocking == sorted(case.get("expected_blocking") or []), found
    if "expected_review" in case:
        review = {f["kind"] for f in report["findings"] if f["severity"] == "review"}
        assert review == set(case["expected_review"]), found

    if javascript is None:
        pytest.skip("node is not installed; the JavaScript core wasn't run")
    assert "error" not in javascript[case["id"]], javascript[case["id"]]
    assert javascript[case["id"]] == python[case["id"]]
