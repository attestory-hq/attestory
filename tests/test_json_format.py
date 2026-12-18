"""`compare --json` and `lint --json` match docs/JSON.md: every field they print
is documented, with its type, and every field documented as always present is
there."""

import json
import re
from pathlib import Path

import pytest
from test_calculated_results import script_saved
from test_change_list import six_requests
from test_corpus import CASES, build
from test_grouping import _bva
from typer.testing import CliRunner

from attestory import compare_workbooks
from attestory.cli import app

ROOT = Path(__file__).resolve().parents[1]
DOC = (ROOT / "docs" / "JSON.md").read_text(encoding="utf-8")
runner = CliRunner()


def _tables() -> dict[str, dict[str, tuple[str, str]]]:
    """Each '### name' section's field table: field -> (type, present)."""
    tables: dict[str, dict[str, tuple[str, str]]] = {}
    heading = None
    rows = None
    for line in DOC.splitlines():
        if line.startswith("### "):
            heading, rows = line[4:].strip(), None
        elif line.startswith("| Field |"):
            rows = tables.setdefault(heading, {})
        elif rows is not None and line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if set(cells[0]) <= {"-"}:
                continue
            rows[cells[0].strip("`")] = (cells[1], cells[2])
        else:
            rows = None
    return tables


TABLES = _tables()
LINK = re.compile(r"\[([^\]]+)\]\(#[^)]+\)")
SCALARS = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict}


def _check_value(value, spec: str, where: str) -> None:
    nullable = spec.endswith(" or null")
    base = spec.removesuffix(" or null")
    if value is None:
        assert nullable or base in {"null", "any"}, f"{where}: null, documented as {spec}"
        return
    if base == "any":
        return
    assert base != "null", f"{where}: {value!r}, documented as null"
    linked = LINK.search(base)
    if base.startswith("array"):
        assert isinstance(value, list), f"{where}: not an array"
        for index, item in enumerate(value):
            if linked:
                _check_object(item, linked.group(1), f"{where}[{index}]")
            elif base == "array of strings":
                assert isinstance(item, str), f"{where}[{index}]: not a string"
    elif linked:
        _check_object(value, linked.group(1), where)
    else:
        expected = SCALARS[base]
        assert isinstance(value, expected) and not (
            base in {"integer", "number"} and isinstance(value, bool)
        ), f"{where}: {value!r} isn't {spec}"


def _check_object(data: dict, name: str, where: str) -> None:
    table = TABLES[name]
    assert isinstance(data, dict), f"{where}: not an object"
    undocumented = set(data) - set(table)
    assert not undocumented, f"{where} ({name}): undocumented fields {sorted(undocumented)}"
    for field, (spec, present) in table.items():
        if present == "always":
            assert field in data, f"{where} ({name}): missing {field}"
        if field in data:
            _check_value(data[field], spec, f"{where}.{field}")


def _documented_kinds() -> set[str]:
    section = DOC.split("## Finding kinds", 1)[1]
    return set(re.findall(r"`([a-z_]+)`", section))


def _compare(*args: str) -> tuple[int, dict]:
    result = runner.invoke(app, ["compare", *args, "--json"])
    return result.exit_code, json.loads(result.stdout)


def _lint(*args: str) -> tuple[int, dict]:
    result = runner.invoke(app, ["lint", *args, "--json"])
    return result.exit_code, json.loads(result.stdout)


def test_the_doc_has_every_table():
    assert set(TABLES) == {
        "compare", "recalculation", "compare error", "lint", "lint result", "finding", "cell state",
        "check", "group", "change list", "request", "request check",
        "notify", "desktop app request", "desktop app heartbeat", "coverage",
    }


@pytest.fixture
def pairs(tmp_path: Path) -> dict[str, tuple[Path, Path]]:
    def write(name: str, before: bytes, after: bytes) -> tuple[Path, Path]:
        folder = tmp_path / name
        folder.mkdir()
        (folder / "before.xlsx").write_bytes(before)
        (folder / "after.xlsx").write_bytes(after)
        return folder / "before.xlsx", folder / "after.xlsx"

    cases = {case["id"]: case for case in CASES}
    pairs = {
        "change_list": write("change_list", *six_requests()),
        "groups": write("groups", _bva(10), _bva(10, rolled=range(2, 12))),
        # ROUND isn't calculated, and the edit reaches it: INCOMPLETE.
        "incomplete": write(
            "incomplete",
            script_saved({"B2": 1, "C2": "=ROUND(B2,0)"}),
            script_saved({"B2": 2, "C2": "=ROUND(B2,0)"}),
        ),
    }
    for case_id in list(cases)[:40]:
        case = cases[case_id]
        pairs[case_id] = write(case_id, build(case["baseline"]), build(case["candidate"]))
    return pairs


def test_compare_json_matches_the_doc(pairs, tmp_path: Path):
    outcomes, kinds = set(), set()
    for name, (before, after) in pairs.items():
        code, output = _compare(str(before), str(after))
        _check_object(output, "compare", name)
        assert output["format_version"] == 1
        assert code == {"PASS": 0, "FAIL": 1, "INCOMPLETE": 3}[output["outcome"]]
        outcomes.add(output["outcome"])
        kinds |= {finding["kind"] for finding in output["findings"]}
        assert output == compare_workbooks(before, after) | {
            "before": str(before), "after": str(after)
        }
    assert outcomes == {"PASS", "FAIL", "INCOMPLETE"}
    undocumented = kinds - _documented_kinds()
    assert not undocumented, f"finding kinds missing from docs/JSON.md: {sorted(undocumented)}"

    before, after = pairs["groups"]
    _, output = _compare(str(before), str(after), "--html-report", str(tmp_path / "r.html"))
    _check_object(output, "compare", "with --html-report")
    assert output["groups"] and output["html_report"] == str(tmp_path / "r.html")
    _, output = _compare(*map(str, pairs["change_list"]))
    assert output["change_list"]["requests"]


def test_compare_error_json_matches_the_doc(tmp_path: Path):
    (tmp_path / "notes.txt").write_text("not a workbook", encoding="utf-8")
    for before in ("missing.xlsx", "notes.txt"):
        code, output = _compare(str(tmp_path / before), str(tmp_path / "missing.xlsx"))
        assert code == 2
        _check_object(output, "compare error", before)
        assert set(output) == set(TABLES["compare error"])


def test_lint_json_matches_the_doc(pairs, tmp_path: Path):
    (tmp_path / "broken.xlsx").write_bytes(b"not a zip file")
    files = [str(after) for _, after in list(pairs.values())[:20]]
    code, output = _lint(*files, str(tmp_path / "broken.xlsx"), "--select", "ALL")
    assert code == 2
    _check_object(output, "lint", "lint")
    assert output["format_version"] == 1
    *reports, broken = output["results"]
    assert set(broken) == {"file", "error"}
    assert {report["outcome"] for report in reports} == {"PASS", "FAIL"}
    kinds = {finding["kind"] for report in reports for finding in report["findings"]}
    assert not kinds - _documented_kinds()

    code, output = _lint(files[0], "--html-report", str(tmp_path / "lint.html"))
    _check_object(output, "lint", "with --html-report")
    assert output["results"][0]["html_report"] == str(tmp_path / "lint.html")


def test_the_python_api_matches_the_doc(pairs, tmp_path: Path):
    from attestory import lint_workbook

    for name, (before, after) in list(pairs.items())[:10]:
        for source in ((before, after), (before.read_bytes(), after.read_bytes())):
            _check_object(compare_workbooks(*source), "compare", f"{name} (API)")
        report = lint_workbook(after.read_bytes(), select="ALL")
        _check_object(report, "lint result", f"{name} (lint_workbook)")
        assert report["format_version"] == 1 and report["file"] is None
    before, after = pairs["groups"]
    report = lint_workbook(after, html_report=tmp_path / "r.html")
    _check_object(report, "lint result", "lint_workbook with html_report")
    assert report["html_report"] == str(tmp_path / "r.html")


def test_err001_fields_match_the_doc():
    from attestory import lint_workbook
    from attestory.samples import sales_workbook

    report = lint_workbook(sales_workbook())
    _check_object(report, "lint result", "ERR001 sample")
    [finding] = report["findings"]
    assert (finding["header"], finding["direction"]) == ("Region", "above")


def test_notify_json_and_the_desktop_app_request_match_the_doc(pairs, tmp_path: Path, monkeypatch):
    from attestory.notify import build_request

    folder = tmp_path / "app"
    monkeypatch.setenv("ATTESTORY_APP_DIR", str(folder))
    before, after = pairs["change_list"]
    for args, table in (([str(after), "--before", str(before)], "compare"), ([str(after)], "lint result")):
        result = runner.invoke(app, ["notify", *args, "--json"])
        data = json.loads(result.stdout)
        sent = {k: data.pop(k) for k in list(TABLES["notify"])}
        _check_object(sent, "notify", "notify")
        _check_object(data, table, f"notify {args}")
    changes = tmp_path / "requests.yaml"
    changes.write_text("requests:\n  - id: 1\n    request: Raise B2\n    covers: Sheet!B2\n")
    for request in (build_request(after), build_request(after, before, changes, "claude")):
        _check_object(request, "desktop app request", "request")
    heartbeat = {"format_version": 1, "updated_at": "2026-12-08T10:15:30Z", "version": "0.1.0", "pid": 7}
    _check_object(heartbeat, "desktop app heartbeat", "heartbeat")

def test_optional_calc_coverage_schema(monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr("attestory.recalculate._install_places", list)
    model = script_saved({"A1": 1, "B1": "=ROUND(A1,0)"})
    report = compare_workbooks(model, model, recalculate=True)
    assert report["recalculation"]["status"] == "incomplete"
    _check_object(report, "compare", "recalculated comparison")
