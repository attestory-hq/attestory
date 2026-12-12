"""The change list check (docs/CHANGE_LIST.md, #125)."""

import io
import re
import zipfile
from pathlib import Path

import openpyxl
import pytest

from attestory.core import audit_files
from attestory.core.changelist import ChangeListError

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "docs" / "examples" / "change-list"
HEADERS = ["ID", "Batch", "Request", "Covers", "Check", "Check cell", "Expected", "Status", "Note"]


def workbook(sheets: dict[str, dict[str, object]]) -> bytes:
    """Build a workbook. A value ("=formula", result) is a formula saved with its result."""
    book = openpyxl.Workbook()
    book.remove(book.active)
    results: dict[int, dict[str, object]] = {}
    for index, (name, cells) in enumerate(sheets.items(), start=1):
        sheet = book.create_sheet(name)
        for ref, value in cells.items():
            if isinstance(value, tuple):
                sheet[ref] = value[0]
                results.setdefault(index, {})[ref] = value[1]
            else:
                sheet[ref] = value
    buffer = io.BytesIO()
    book.save(buffer)
    source = zipfile.ZipFile(io.BytesIO(buffer.getvalue()))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            match = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
            if match and int(match.group(1)) in results:
                text = contents.decode("utf-8")
                for ref, value in results[int(match.group(1))].items():
                    text, count = re.subn(
                        rf'<c r="{ref}"([^>]*)>(<f>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                        rf'<c r="{ref}"\1>\2<v>{value}</v></c>',
                        text,
                    )
                    assert count == 1, ref
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def change_list(rows: list[list[object]], marker: str = "change-list v1", headers=HEADERS):
    cells: dict[str, object] = {"A1": marker, "B1": "Requests from an AI tool."}
    for col, header in enumerate(headers):
        cells[f"{chr(65 + col)}2"] = header
    for r, row in enumerate(rows, start=3):
        for col, value in enumerate(row):
            if value is not None:
                cells[f"{chr(65 + col)}{r}"] = value
    return cells


def model(**changes) -> dict[str, object]:
    cells = {
        "A1": "Units",
        "B1": 2,
        "B2": 100,
        "B3": "draft",
        "B4": 7,
        "C4": ("=B1*B2", 200),
        "C5": 50,
        "C6": ("=SUM(C4:C5)", 250),
        "E1": 1,
    }
    cells.update(changes)
    return cells


SIX = [
    [1, "b1", "Set units to 3", "Model!B1", "equals", "Model!B1", 3, "done", None],
    [2, "b1", "Make C5 a formula", "Model!C5", "is formula", "Model!C5", None, "done", None],
    [3, "b1", "C4 uses the price", "Model!C4", "formula contains", "Model!C4", "B2", "done", None],
    [4, "b1", "Price to 150", "Model!B2", "equals", "Model!B2", 150, "done", None],
    [5, "b1", "Set E1 to 9", "Model!E1", "equals", "Model!E1", 9, "not done", "Later."],
    [6, "b1", "Mark as final", "Model!B3", None, None, None, "done", None],
]


def six_requests() -> tuple[bytes, bytes]:
    original = workbook({"Model": model()})
    edited = workbook(
        {
            "Model": model(
                B1=3,
                B2=140,
                B3="final",
                B4=8,  # nobody asked for this
                C4=("=B1*B2", 420),
                C5=("=B1*10", 30),
                C6=("=SUM(C4:C5)", 450),
            ),
            "AI change list": change_list(SIX),
        }
    )
    return original, edited


def _results(report) -> dict[str, str]:
    return {entry["id"]: entry["result"] for entry in report.change_list["requests"]}


def test_six_requests_report_exactly_what_happened():
    report = audit_files(*six_requests())
    assert _results(report) == {
        "1": "done",
        "2": "done",
        "3": "done",
        "4": "done_wrong",
        "5": "not_done",
        "6": "unverified",
    }
    assert report.change_list["unrequested"] == ["Model!B4"]
    assert report.change_list["summary"] == (
        "3 of 6 requests done, 1 done wrong, 1 not done, 1 unverified; "
        "1 edit nobody asked for."
    )
    assert report.outcome == "FAIL"
    check = next(c for c in report.checks if c.id == "requests")
    assert (check.status, check.detail) == ("failed", "1 request was done wrong.")
    kinds = {(f.kind, f.location, f.request) for f in report.findings if f.severity != "info"}
    assert kinds == {
        ("request_done_wrong", "Model!B2", "4"),
        ("request_not_done", "Model!E1", "5"),
        ("edit_not_requested", "Model!B4", None),
    }
    wrong = next(f for f in report.findings if f.kind == "request_done_wrong")
    assert wrong.explanation == (
        'Request 4 in the change list ("Price to 150") was edited, but its check '
        "doesn't pass: B2 is 140, not 150."
    )
    not_done = next(f for f in report.findings if f.kind == "request_not_done")
    assert not_done.explanation.endswith("The editor's note: Later.")


def test_change_list_sheet_is_not_an_edit():
    report = audit_files(*six_requests())
    assert not any(loc.startswith("AI change list!") for loc in report.direct_edits)
    assert not any(f.location.startswith("AI change list!") for f in report.findings)


def test_example_workbooks():
    report = audit_files(
        EXAMPLES / "Forecast - original.xlsx", EXAMPLES / "Forecast - edited.xlsx"
    )
    assert _results(report) == {"1": "done", "2": "done_wrong", "3": "not_done"}
    assert report.change_list["unrequested"] == ["Inputs!B5"]
    assert report.outcome == "FAIL"


def test_passing_requests_need_a_look_only_for_review_items():
    rows = [[1, "b1", "Set units to 3", "Model!B1", "equals", "Model!B1", 3, "done", None]]
    original = workbook({"Model": model()})
    edited = workbook(
        {
            "Model": model(B1=3, C4=("=B1*B2", 300), C6=("=SUM(C4:C5)", 350)),
            "AI change list": change_list(rows),
        }
    )
    report = audit_files(original, edited)
    assert report.outcome == "PASS"
    assert report.headline == "No finding reached the failure threshold; warnings or advisories may still appear."
    assert report.change_list["summary"] == "1 of 1 request done."


def test_requests_from_earlier_batches_get_no_result():
    earlier = [[1, "b0", "Set E1 to 1", "Model!E1", "equals", "Model!E1", 1, "done", None]]
    new = [[2, "b1", "Set units to 3", "Model!B1", "equals", "Model!B1", 3, "done", None]]
    original = workbook({"Model": model(), "AI change list": change_list(earlier)})
    edited = workbook(
        {
            "Model": model(B1=3, C4=("=B1*B2", 300), C6=("=SUM(C4:C5)", 350)),
            "AI change list": change_list(earlier + new),
        }
    )
    report = audit_files(original, edited)
    assert _results(report) == {"1": "earlier", "2": "done"}
    assert report.change_list["summary"] == "1 of 1 request done."


def test_no_new_requests_reports_no_unrequested_edits():
    rows = [[1, "b0", "Set E1 to 1", "Model!E1", "equals", "Model!E1", 1, "done", None]]
    original = workbook({"Model": model(), "AI change list": change_list(rows)})
    edited = workbook({"Model": model(B4=9), "AI change list": change_list(rows)})
    report = audit_files(original, edited)
    assert report.change_list["unrequested"] == []
    assert report.change_list["summary"] == "No new requests in the change list."
    assert not any(c.id == "requests" for c in report.checks)


def test_removed_change_list_is_reported():
    rows = [[1, "b0", "Set E1 to 1", "Model!E1", None, None, None, "done", None]]
    original = workbook({"Model": model(), "AI change list": change_list(rows)})
    report = audit_files(original, workbook({"Model": model()}))
    assert report.change_list["status"] == "removed"
    finding = next(f for f in report.findings if f.kind == "change_list_removed")
    assert finding.severity == "review"
    assert "(1 request)" in finding.explanation
    assert report.headline == (
        "No finding reached the failure threshold; 1 item needs a look before you "
        "share this workbook; warnings or advisories may still appear."
    )


def test_no_change_list_leaves_reports_unchanged():
    report = audit_files(workbook({"Model": model()}), workbook({"Model": model(B4=9)}))
    assert report.change_list is None
    assert "change_list" in report.to_dict()


@pytest.mark.parametrize(
    "sheets, reason",
    [
        (
            {"A": change_list([]), "B": change_list([])},
            "Several sheets are marked as change lists (A, B); keep only one.",
        ),
        (
            {"A": change_list([], marker="change-list v2")},
            (
                "The change list on the A sheet is version 2; this version of "
                "Attestory reads version 1."
            ),
        ),
        (
            {"A": change_list([], headers=["Batch", "Covers"])},
            "The change list on the A sheet has no Id or Request column in row 2.",
        ),
    ],
)
def test_unreadable_change_list(sheets, reason):
    edited = workbook({"Model": model(), **sheets})
    report = audit_files(workbook({"Model": model()}), edited)
    assert report.change_list == {
        "source": "workbook",
        "status": "unreadable",
        "reason": reason,
    }
    assert any(f.kind == "change_list_unreadable" for f in report.findings)


def test_headers_are_found_by_name_in_any_order():
    headers = ["Request", "Expected", "ID", "Check cell", "Check", "Covers"]
    rows = [["Set units to 3", 3, 1, "Model!B1", "equals", "Model!B1"]]
    edited = workbook(
        {
            "Model": model(B1=3, C4=("=B1*B2", 300), C6=("=SUM(C4:C5)", 350)),
            "Requests": change_list(rows, headers=headers),
        }
    )
    report = audit_files(workbook({"Model": model()}), edited)
    assert _results(report) == {"1": "done"}


def _check(row_check: list, **changes):
    rows = [[1, "b1", "Request", row_check[0], *row_check[1:], "done", None]]
    edited = workbook({"Model": model(**changes), "AI change list": change_list(rows)})
    report = audit_files(workbook({"Model": model()}), edited)
    return report.change_list["requests"][0]


@pytest.mark.parametrize(
    "row_check, changes, result",
    [
        (["Model!B1", "equals", "Model!B1", "2.5 ± 0.6"], {"B1": 3}, "passed"),
        (["Model!B1", "equals", "Model!B1", "2.5 +/- 0.1"], {"B1": 3}, "failed"),
        (["Model!B3", "equals", "Model!B3", "final"], {"B3": "final"}, "passed"),
        (["Model!B3", "equals", "Model!B3", "Final"], {"B3": "final"}, "failed"),
        (["Model!C6", "range covers", "Model!C6", "C5"], {"C5": 51}, "passed"),
        (["Model!C6", "range covers", "Model!C6", "Model!C7"], {"C5": 51}, "failed"),
        (["Model!C4", "formula contains", "Model!C4", "$b$1"], {"C5": 51}, "passed"),
        (["Model!B1", "is formula", "Model!B1:B2", None], {"B1": 3}, "failed"),
        (["Model!B1", "looks right", "Model!B1", None], {"B1": 3}, "unknown"),
        (["Model!B1", "equals", "Nowhere!B1", 3], {"B1": 3}, "unknown"),
        (["Model!B1", "equals", "B1", 3], {"B1": 3}, "unknown"),
        (["Model!B1", "is formula", "Model!A:A", None], {"B1": 3}, "unknown"),
    ],
)
def test_checks(row_check, changes, result):
    entry = _check(row_check, **changes)
    assert entry["checks"][0]["result"] == result, entry["checks"][0]


def test_unknown_check_makes_request_unverified():
    entry = _check(["Model!B1", "looks right", "Model!B1", None], B1=3)
    assert entry["result"] == "unverified"


def test_check_cells_stand_in_for_missing_covers():
    rows = [[1, "b1", "Set units to 3", None, "equals", "Model!B1", 3, "done", None]]
    edited = workbook(
        {
            "Model": model(B1=3, C4=("=B1*B2", 300), C6=("=SUM(C4:C5)", 350)),
            "AI change list": change_list(rows),
        }
    )
    report = audit_files(workbook({"Model": model()}), edited)
    assert report.change_list["requests"][0]["edited"] == ["Model!B1"]
    assert report.change_list["unrequested"] == []


PROVIDED = {
    "version": 1,
    "requests": [
        {
            "id": 1,
            "batch": "b1",
            "request": "Set units to 3",
            "covers": ["Model!B1"],
            "checks": [{"check": "equals", "check_cell": "Model!B1", "expected": 3}],
            "status": "done",
        },
        {"request": "Price to 150", "covers": "Model!B2"},
    ],
}


def test_change_list_given_outside_the_workbook():
    from attestory.core import audit, read_workbook

    original = read_workbook(workbook({"Model": model()}))
    edited = read_workbook(
        workbook({"Model": model(B1=3, C4=("=B1*B2", 300), C6=("=SUM(C4:C5)", 350))})
    )
    report = audit(original, edited, change_list=PROVIDED)
    assert report.change_list["source"] == "provided"
    assert _results(report) == {"1": "done", "2": "not_done"}


@pytest.mark.parametrize(
    "data",
    [[], {"version": 2, "requests": []}, {"requests": "x"}, {"requests": [{"id": 1}]}],
)
def test_invalid_provided_change_list_raises(data):
    from attestory.core import audit, read_workbook

    snapshot = read_workbook(workbook({"Model": model()}))
    with pytest.raises(ChangeListError):
        audit(snapshot, snapshot, change_list=data)


# ------------------------------------------------------------------ CLI


def _compare(tmp_path, original: bytes, edited: bytes, *args):
    import json

    from typer.testing import CliRunner

    from attestory.cli import app

    (tmp_path / "before.xlsx").write_bytes(original)
    (tmp_path / "Model.xlsx").write_bytes(edited)
    result = CliRunner().invoke(
        app,
        ["compare", str(tmp_path / "before.xlsx"), str(tmp_path / "Model.xlsx"), *args],
    )
    return result, (json.loads(result.output) if "--json" in args else None)


def test_cli_checks_the_change_list(tmp_path):
    original, edited = six_requests()
    result, output = _compare(tmp_path, original, edited, "--json")
    assert result.exit_code == 1
    assert output["change_list"]["summary"].startswith("3 of 6 requests done")
    assert output["change_list"]["unrequested"] == ["Model!B4"]
    [wrong] = [f for f in output["findings"] if f["kind"] == "request_done_wrong"]
    assert wrong["location"] == "Model!B2"
    assert wrong["request"] == "4"


def test_change_list_sheet_is_not_a_value_change(tmp_path):
    from attestory import compare_workbooks

    original, edited = six_requests()
    report = compare_workbooks(original, edited)
    assert not any(f["location"].startswith("AI change list!") for f in report["findings"])
    assert not any(cell.startswith("AI change list!") for cell in report["direct_edits"])


def test_cli_change_list_file(tmp_path):
    import yaml

    (tmp_path / "requests.yaml").write_text(yaml.safe_dump(PROVIDED))
    result, output = _compare(
        tmp_path,
        workbook({"Model": model()}),
        workbook({"Model": model(B1=3, C4=("=B1*B2", 300), C6=("=SUM(C4:C5)", 350))}),
        "--json",
        "--change-list",
        str(tmp_path / "requests.yaml"),
    )
    assert result.exit_code == 0, result.output
    assert output["change_list"]["source"] == "provided"
    assert output["change_list"]["summary"] == "1 of 2 requests done, 1 not done."


@pytest.mark.parametrize(
    "contents, message",
    [
        ("- just a list\n", "must be a YAML mapping"),
        ("requests: [\n", "isn't valid YAML"),
        ("version: 1\n", "has no requests list"),
    ],
)
def test_cli_rejects_an_invalid_change_list_file(tmp_path, contents, message):
    (tmp_path / "requests.yaml").write_text(contents)
    book = workbook({"Model": model()})
    result, _ = _compare(tmp_path, book, book, "--change-list", str(tmp_path / "requests.yaml"))
    assert result.exit_code == 2
    assert message in " ".join(result.output.split())


def test_cli_report_shows_the_change_list(tmp_path):
    original, edited = six_requests()
    receipt = tmp_path / "receipt.html"
    _compare(tmp_path, original, edited, "--html-report", str(receipt))
    html = receipt.read_text()
    assert "Requested changes (AI change list)" in html
    assert "4. Price to 150 <span class=\"st done_wrong\">Done wrong</span><br><span class=\"where\">B2 is 140, not 150.</span>" in html
    assert "<b>Edited without a request:</b> Model!B4" in html


def _totals(totals: dict[str, str]):
    """Model with Other income in row 11 and totals in row 12, saved with results."""
    cells = {**{f"{c}11": 5 for c in "CDE"}, **{f"{c}10": 10 for c in "CDE"}}
    for col, formula in totals.items():
        cells[f"{col}12"] = (formula, 15)
    return cells


@pytest.mark.parametrize(
    "check, expected, totals, result",
    [
        # References in Expected are relative to the first check cell, as Excel fills.
        ("formula contains", "C11", {"C": "=C10+C11", "D": "=D10+D11", "E": "=E10+E11"}, "passed"),
        ("formula contains", "C11", {"C": "=C10+C11", "D": "=D10+D11", "E": "=E10"}, "failed"),
        ("formula contains", "$C$11", {"C": "=C10+C11", "D": "=D10+C11", "E": "=E10+C11"}, "passed"),
        ("range covers", "C11", {"C": "=SUM(C10:C11)", "D": "=SUM(D10:D11)", "E": "=SUM(E10:E11)"}, "passed"),
        ("range covers", "C11", {"C": "=SUM(C10:C11)", "D": "=SUM(D10:D11)", "E": "=SUM(E10)"}, "failed"),
    ],
)
def test_references_shift_across_the_check_cells(check, expected, totals, result):
    rows = [[1, "b1", "Totals", "Model!C12:E12", check, "Model!C12:E12", expected, "done", None]]
    edited = workbook({"Model": _totals(totals), "AI change list": change_list(rows)})
    report = audit_files(workbook({"Model": _totals({})}), edited)
    entry = report.change_list["requests"][0]
    assert entry["checks"][0]["result"] == result, entry["checks"][0]
    if result == "failed":
        assert "E12" in entry["checks"][0]["detail"]
        assert "E11" in entry["checks"][0]["detail"]


def _requested_totals(covers: str):
    before = {"C": "=C10", "D": "=D10", "E": "=E10"}
    after = {"C": "=C10+C11", "D": "=D10+D11", "E": "=E10+E11"}
    rows = [[1, "b1", "Totals include C11", covers, "formula contains", covers, "C11", "done", None]]
    original = workbook({"Model": _totals(before)})
    edited = workbook({"Model": _totals(after), "AI change list": change_list(rows)})
    return audit_files(original, edited)


def test_requested_formula_changes_are_information():
    report = _requested_totals("Model!C12:E12")
    changed = [f for f in report.findings if f.kind == "formula_changed"]
    assert [(f.severity, f.request) for f in changed] == [("info", "1")] * 3
    assert changed[0].explanation.endswith(
        "Request 1 in the change list asked for this change, and its check passes."
    )
    assert [g.severity for g in report.groups] == ["info"]
    assert report.headline == "No finding reached the failure threshold; warnings or advisories may still appear."


def test_partly_requested_group_still_needs_a_look():
    report = _requested_totals("Model!C12:D12")
    changed = [f for f in report.findings if f.kind == "formula_changed"]
    assert {f.severity for f in changed} == {"review"}
    assert report.change_list["unrequested"] == ["Model!E12"]
