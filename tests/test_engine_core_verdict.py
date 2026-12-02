"""`attestory commit` and attestory.core must reach the same verdict.

The engine adds history, recalculation and rules.yaml around the core, but
for a workbook edit with no rules the CLI's outcome must be the core's: the
same edit can't PASS in the browser checker and be INCOMPLETE in the CLI.
Every case of the labelled corpus is committed twice (original, then edit).
A first capture that fails is approved with --force, as a person accepting a
workbook that was already broken would.
"""

from pathlib import Path

import pytest
from test_corpus import CASES, build

from attestory.core import audit, read_workbook
from attestory.engine import approve_baseline, commit_file, init_workspace


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_engine_verdict_matches_the_core(case, tmp_path: Path):
    original, edited = build(case["baseline"]), build(case["candidate"])
    expected = audit(read_workbook(original), read_workbook(edited)).outcome

    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    workbook.write_bytes(original)
    first = commit_file(tmp_path, workbook)["record"]
    if first["audit_status"] == "FAIL":
        approve_baseline(tmp_path, workbook, force=True)
    workbook.write_bytes(edited)
    record = commit_file(tmp_path, workbook)["record"]

    reasons = [(v["rule"], v["location"]) for v in record["rule_violations"]] + [
        (f["rule"], f["location"]) for f in record["incomplete_findings"]
    ]
    assert record["audit_status"] == expected, reasons
