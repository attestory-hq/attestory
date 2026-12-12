"""There is one report page: the JavaScript core (browser checker, desktop
app) and attestory.core.receipt (compare, lint) must render the same page,
byte for byte, for every audit and lint case the parity tests use."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import test_js_lint_parity as lint_cases
import test_js_parity as audit_cases

from attestory.core import audit, read_workbook
from attestory.core.lint import lint
from attestory.core.receipt import receipt_page

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

METAS = [
    {"name": "Q4 <Forecast> & 'Plan'.xlsx"},
    {
        "name": "Model.xlsx",
        "path": "/Users/ana/OneDrive/Finance/Model.xlsx",
        "checked_at": "4 Dec 2026, 14:02",
        "compared_with": "Model (before).xlsx",
        "formulas": 142,
        "duration_ms": 6,
        "details": [["Rules", "rules.yaml"], ["Change list", "requests.yaml"]],
    },
    {"name": "Zero.xlsx", "formulas": 0, "duration_ms": 0},
]


def _python_receipt(case: dict) -> str:
    edited = read_workbook(case["edited"])
    if case.get("lint") is not None:
        report = lint(edited, case["lint"].get("select"), case["lint"].get("ignore"),
                      time_limit=case["lint"].get("time_limit"), fail_on=case["lint"].get("fail_on", "error"))
    else:
        original = read_workbook(case["original"]) if case.get("original") else None
        report = audit(original, edited, case.get("rules"), artifact=case.get("artifact"),
                       change_list=case.get("change_list"))
    return receipt_page(report, case["meta"])


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("receipts")
    cases = audit_cases._cases(tmp_path) + lint_cases._cases(tmp_path)
    for index, case in enumerate(cases):
        case["meta"] = METAS[index % len(METAS)]
    (tmp_path / "manifest.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")
    run = subprocess.run(
        ["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
        capture_output=True, text=True, check=False,
    )
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text(encoding="utf-8"))
    return [(case, _python_receipt(case), javascript[case["id"]]) for case in cases]


def test_every_case_renders_the_same_receipt_in_both(results):
    differences = []
    for case, python, javascript in results:
        if "error" in javascript:
            differences.append(f"{case['id']}: {javascript['error']}")
            continue
        theirs = javascript["receipt"]
        if python != theirs:
            at = next(i for i, (a, b) in enumerate(zip(python, theirs, strict=False)) if a != b) if python[:len(theirs)] != theirs[:len(python)] else min(len(python), len(theirs))
            differences.append(f"{case['id']}: python …{python[max(0, at - 80):at + 80]!r}\n   js …{theirs[max(0, at - 80):at + 80]!r}")
    assert not differences, "\n".join(differences[:10])
    assert len(results) > 100


def test_receipts_cover_every_section(results):
    pages = "".join(python for _, python, _ in results)
    for part in ['class="card blocking"', 'class="card review"', "Requested changes (AI change list)",
                 "Values changed as a result", "Audit details", 'class="compare"', "in 6 ms",
                 "ERR001 •", "Advisories (", "Other changes (", "cells from"]:
        assert part in pages, part


def test_receipt_loads_nothing(results):
    _, page, _ = results[0]
    assert "default-src 'none'" in page
    assert "http" not in page.replace("http-equiv", "")
    assert "<script" not in page
