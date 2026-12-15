"""The browser's JavaScript core must lint workbooks exactly like
attestory.core.lint: same findings, wording, checks and report shape."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import test_lint as cases

from attestory.core import read_workbook
from attestory.core.lint import lint

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "tests" / "js" / "parity_driver.mjs"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _book(build) -> bytes:
    return cases._bytes(build)  # with any saved results the build sets


def _errors(book, s):
    """Error values as Excel saves them, t="e" (openpyxl types only the classic
    seven codes as errors by itself, so #SPILL! is typed by hand)."""
    s["A1"], s["A2"], s["A3"], s["A4"] = "#DIV/0!", "#SPILL!", "#DIV/0!", "#N/A"
    s["A2"].data_type = "e"
    s["B1"] = "=A1*2"
    other = book.create_sheet("Other")
    other["C3"] = "#REF!"


def _recorded_builds() -> dict:
    """Every workbook test_lint.py's tests build, recorded while running them."""
    import inspect

    builds = {}
    original = cases._snapshot

    def recording(build):
        builds[f"{current}_{len([k for k in builds if k.startswith(current)])}"] = build
        return original(build)

    cases._snapshot = recording
    try:
        for name, test in sorted(vars(cases).items()):
            if name.startswith("test_") and callable(test) and not inspect.signature(test).parameters:
                current = name.removeprefix("test_")
                test()
    finally:
        cases._snapshot = original
    return builds


def _dated(keys, others, formula, calendar):
    def build(book, s):
        book.epoch = calendar
        for ref, (number, number_format) in keys.items():
            s[ref] = number
            s[ref].number_format = number_format
        for ref, value in others.items():
            s[ref] = value
        s["D1"] = formula

    return build


def _cases(tmp_path: Path) -> list[dict]:
    builds = _recorded_builds()
    builds["errors"] = _errors
    builds["double_count"] = cases._double_count
    builds["clean"] = cases._clean
    builds["fee_waived"] = cases._fees("=B4*0")
    builds["fee_fixed_rate"] = cases._fees("=B4*0.05")
    builds["fee_waived_beside_an_error"] = cases._fees("=B4*0", error=True)
    import test_lookup_date_systems as dates

    for epoch, calendar in dates.EPOCHS.items():
        for name, (keys, others, formula, _) in dates.CASES.items():
            builds[f"dates_{epoch}_{name}"] = _dated(keys, others, formula, calendar)
    for name, (formula, _) in cases.ERR001_EXAMPLES.items():
        builds[f"err001_example_{name}"] = cases._err001_example(formula)
    for name, (subtotal, total, _) in cases.ERR002_EXAMPLES.items():
        builds[f"err002_example_{name}"] = cases._err002_example(subtotal, total)
    # time_limit 0: every rule that looks at a cell stops at once, in both engines.
    options = [{"select": ["ALL"]}, {}, {"select": ["ERR", "STR001"], "ignore": ["ERR006"]},
               {"select": ["ALL"], "time_limit": 0}, {"select": ["ALL"], "fail_on": "warning"},
               {"select": ["ALL"], "fail_on": "advisory"}, {"select": ["ALL"], "time_limit": 0, "fail_on": "warning"}]
    out = []
    for name, build in sorted(builds.items()):
        path = tmp_path / f"{name}.xlsx"
        path.write_bytes(_book(build))
        for index, option in enumerate(options):
            out.append({"id": f"{name}#{index}", "edited": str(path), "lint": option})
    return out


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("lint-parity")
    manifest = {"cases": _cases(tmp_path)}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    run = subprocess.run(
        ["node", str(DRIVER), str(tmp_path / "manifest.json"), str(tmp_path / "js.json")],
        capture_output=True, text=True, check=False,
    )
    assert run.returncode == 0, run.stderr
    javascript = json.loads((tmp_path / "js.json").read_text(encoding="utf-8"))
    out = []
    for case in manifest["cases"]:
        snapshot = read_workbook(case["edited"])
        report = lint(snapshot, case["lint"].get("select"), case["lint"].get("ignore"),
                      time_limit=case["lint"].get("time_limit"), fail_on=case["lint"].get("fail_on", "error"))
        out.append((case, {"edited": snapshot.to_dict(), "report": report.to_dict()}, javascript[case["id"]]))
    return out


def test_cases_cover_every_rule(results):
    codes = {f["code"] for _, python, _ in results for f in python["report"]["findings"]}
    assert codes == set(cases.RULE_CODES)
    assert len(results) >= 30


def test_findings_have_a_severity_their_rule_declares(results):
    # lint.RULES says which severities each rule's findings can have; every
    # finding in both engines must keep to it.
    from attestory.core.lint import RULE_BY_CODE

    for case, python, javascript in results:
        for engine, report in (("python", python["report"]), ("javascript", javascript.get("report", {}))):
            for f in report.get("findings", []):
                assert f["severity"] in RULE_BY_CODE[f["code"]].severities, (case["id"], engine, f["code"], f["severity"])


def test_javascript_lints_like_python(results):
    from test_js_parity import _first_difference

    differences = []
    for case, python, javascript in results:
        if "error" in javascript:
            differences.append(f"{case['id']}: JavaScript failed: {javascript['error']}")
            continue
        found = _first_difference(python, javascript)
        if found:
            differences.append(f"{case['id']}: {found}")
    assert not differences, "\n".join(differences)


def test_reports_agree_with_themselves(results):
    """Outcome, check status, severity and headline tell one story, in both
    engines and at every failure threshold: a check counts toward the outcome
    when its rule is required or can produce findings that fail; it fails
    exactly when it has such a finding; blocking findings come only from
    required rules; the outcome is FAIL exactly when a counted check failed."""
    from attestory.core.lint import FAIL_ON, RULE_BY_CODE

    wrong = []
    for case, python, javascript in results:
        failing = FAIL_ON[case["lint"].get("fail_on", "error")]
        for engine, result in (("python", python), ("javascript", javascript)):
            report = result.get("report")
            if report is None:
                continue
            for check in report["checks"]:
                rule = RULE_BY_CODE[check["id"]]
                # Coverage rules (what couldn't be checked) never count and never fail.
                counts = rule.category != "coverage" and (rule.required or bool(failing & set(rule.severities)))
                own = [f for f in report["findings"]
                       if counts and f["code"] == check["id"] and f["severity"] in failing]
                if check["required"] != counts or (
                    check["status"] != "incomplete" and (check["status"] == "failed") != bool(own)
                ):
                    wrong.append(f"{case['id']} {engine}: {check}")
            blocking = [f for f in report["findings"] if f["severity"] == "blocking"]
            if any(not RULE_BY_CODE[f["code"]].required for f in blocking):
                wrong.append(f"{case['id']} {engine}: blocking finding from a rule that isn't required")
            failed = any(c["required"] and c["status"] == "failed" for c in report["checks"])
            if (report["outcome"] == "FAIL") != failed or (
                ("problem" in report["headline"] and "No problems" not in report["headline"])
                != bool(blocking)
            ):
                wrong.append(f"{case['id']} {engine}: {report['outcome']} / {report['headline']}")
            unfinished = any(c["required"] and c["status"] == "incomplete" for c in report["checks"])
            if unfinished and report["outcome"] not in ("FAIL", "INCOMPLETE"):  # never a PASS
                wrong.append(f"{case['id']} {engine}: {report['outcome']} with an unfinished required check")
    assert not wrong, "\n".join(wrong)


def test_unknown_rule_fails_in_both(tmp_path):
    path = tmp_path / "clean.xlsx"
    path.write_bytes(_book(cases._clean))
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"cases": [{"id": "x", "edited": str(path), "lint": {"select": ["NOPE"]}}]}))
    subprocess.run(["node", str(DRIVER), str(manifest), str(tmp_path / "o.json")], check=True)
    result = json.loads((tmp_path / "o.json").read_text())["x"]
    assert result["error"] == "UnknownRuleError: No rule matches 'NOPE'. Rules: ERR001, ERR002, ERR003, ERR004, ERR005, ERR006, ERR007, ERR008, ERR009, STR001, STR002, STR003, STR004, PERF001, PERF002, REF001, CALC001, COMP001."
