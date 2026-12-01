"""Identical changes side by side are grouped; half-applied ones are flagged.

An FP&A model rolled from October to November changes every row's
=SUM(Actuals!C2:L2) to =SUM(Actuals!C2:M2): 40 identical review items that
nobody reads. Rolled on only half the rows, it gave 20 items and no warning.
"""

import io
import re
from pathlib import Path

import openpyxl
from test_core_layout import _set_cache

from attestory.cli import generate_report
from attestory.core import audit_files
from attestory.engine import commit_file, init_workspace


def _bva(rows: int, rolled=(), overrides: dict | None = None) -> bytes:
    """Actuals: 1 in C..M of each row. BvA!C: year-to-date actuals per line."""
    workbook = openpyxl.Workbook()
    actuals = workbook.active
    actuals.title = "Actuals"
    bva = workbook.create_sheet("BvA")
    bva["A1"], bva["C1"] = "Line", "YTD actual"
    cache = {}
    for row in range(2, rows + 2):
        for col in "CDEFGHIJKLM":
            actuals[f"{col}{row}"] = 1
        end = "M" if row in rolled else "L"
        bva[f"A{row}"] = f"Line {row}"
        bva[f"C{row}"] = f"=SUM(Actuals!C{row}:{end}{row})"
        cache[f"C{row}"] = 11 if end == "M" else 10
    for ref, (formula, value) in (overrides or {}).items():
        bva[ref] = formula
        cache[ref] = value
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for ref, value in cache.items():
        data = _set_cache(data, 2, ref, value)
    return data


def test_full_roll_forward_is_one_group_and_passes():
    report = audit_files(_bva(40), _bva(40, rolled=range(2, 42)))

    assert report.outcome == "PASS"
    [group] = report.groups
    assert (group.location, group.count, group.kind, group.severity) == (
        "BvA!C2:C41",
        40,
        "formula_changed",
        "review",
    )
    assert group.change == "range extended L to M"
    assert group.title == "The same change in 40 cells"
    assert "=SUM(Actuals!C2:L2) to =SUM(Actuals!C2:M2)" in group.explanation
    assert report.headline == (
        "Checks passed, but 1 formula change in 40 cells needs a look before you "
        "share this workbook."
    )
    # Every finding stays in the JSON, carrying its group id.
    data = report.to_dict()
    changed = [f for f in data["findings"] if f["kind"] == "formula_changed"]
    assert len(changed) == 40
    assert {f["group"] for f in changed} == {"g1"}
    assert data["groups"][0]["locations"][:2] == ["BvA!C2", "BvA!C3"]
    assert not [f for f in report.findings if f.kind == "partially_applied"]


def test_roll_forward_on_half_the_rows_is_partially_applied():
    report = audit_files(_bva(20), _bva(20, rolled=range(2, 12)))

    [partial] = [f for f in report.findings if f.kind == "partially_applied"]
    assert (partial.location, partial.range, partial.severity) == (
        "BvA!C12:C21",
        "C2:C11",
        "review",
    )
    assert "10 formulas in C2:C11 on the BvA sheet changed the same way" in partial.explanation
    assert "10 formulas next to them in C12:C21" in partial.explanation
    assert partial.next_step.startswith("Apply the same change to C12:C21")
    [group] = report.groups
    assert (group.location, group.count) == ("BvA!C2:C11", 10)
    assert report.outcome == "PASS"


def test_blocking_finding_inside_a_group_stays_listed_and_blocking():
    # Every row rolled forward, but C7 was also given a typed 500.
    after = _bva(20, rolled=range(2, 22), overrides={"C7": ("=SUM(Actuals!C7:M7)+500", 511)})

    report = audit_files(_bva(20), after)

    assert report.outcome == "FAIL"
    [blocking] = [f for f in report.findings if f.severity == "blocking"]
    assert (blocking.location, blocking.kind, blocking.group) == (
        "BvA!C7",
        "reference_replaced",
        None,
    )
    [group] = report.groups
    assert (group.location, group.count) == ("BvA!C2:C6, C8:C21", 19)
    assert "BvA!C7" not in group.locations
    assert report.headline == "1 problem found. Review it before sharing this workbook."


def test_new_formulas_with_one_pattern_are_one_group():
    before = _bva(10)
    workbook = openpyxl.load_workbook(io.BytesIO(before))
    for row in range(2, 12):
        workbook["BvA"][f"D{row}"] = f"=C{row}*2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    after = buffer.getvalue()
    for row in range(2, 12):
        after = _set_cache(after, 2, f"D{row}", 20)
        after = _set_cache(after, 2, f"C{row}", 10)

    report = audit_files(before, after)

    [group] = report.groups
    assert (group.kind, group.location, group.severity) == ("formula_added", "BvA!D2:D11", "info")
    assert group.title == "The same formula added in 10 cells"


def test_separate_runs_are_separate_groups():
    rolled = [*range(2, 6), *range(8, 12)]
    report = audit_files(_bva(10), _bva(10, rolled=rolled))

    assert [(g.location, g.count) for g in report.groups] == [("BvA!C2:C5", 4), ("BvA!C8:C11", 4)]


def test_engine_lists_a_group_once(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "BvA.xlsx"
    workbook.write_bytes(_bva(40))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_bva(40, rolled=range(2, 42)))

    result = commit_file(tmp_path, workbook)

    assert result["record"]["audit_status"] == "PASS"
    diff = result["diff"]
    assert len(diff["formula_changes"]) == 40
    assert {change["group"] for change in diff["formula_changes"]} == {"g1"}
    [group] = diff["groups"]
    assert (group["location"], group["count"]) == ("BvA!C2:C41", 40)

    receipt = (tmp_path / generate_report(tmp_path, "BvA.xlsx")["path"]).read_text(encoding="utf-8")
    assert receipt.count("same change in 40 cells") == 1
    assert not re.search(r">BvA!C(1[0-9]|2[0-9])<", receipt)


def test_engine_lists_a_partially_applied_change(tmp_path: Path):
    init_workspace(tmp_path)
    workbook = tmp_path / "BvA.xlsx"
    workbook.write_bytes(_bva(20))
    commit_file(tmp_path, workbook)
    workbook.write_bytes(_bva(20, rolled=range(2, 12)))

    diff = commit_file(tmp_path, workbook)["diff"]

    [partial] = diff["partially_applied"]
    assert (partial["location"], partial["changed"]) == ("BvA!C12:C21", "C2:C11")
