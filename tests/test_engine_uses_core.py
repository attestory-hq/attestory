"""The engine's Excel comparison runs on attestory.core.

New Excel snapshots carry the core's snapshot in their Parquet metadata, and
diff_snapshots compares those with attestory.core. Snapshots written before
that are still compared by the DuckDB path.
"""

from pathlib import Path

import openpyxl
import pyarrow.parquet as pq

from attestory.engine import commit_file, diff_snapshots, init_workspace
from attestory.parsers.excel import CORE_SNAPSHOT_KEY, core_snapshot


def _save(path: Path, cells: dict) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    for ref, value in cells.items():
        sheet[ref] = value
    book.save(path)


BASE = {"A2": "North", "B2": 200000, "A3": "South", "B3": 212000, "A4": "Total", "B4": "=SUM(B2:B3)"}


def _moved_total(total: str) -> dict:
    return {"A2": "North", "B2": 200000, "A3": "South", "B3": 212000,
            "A4": "East", "B4": 50000, "A5": "Total", "B5": total}


def _two_commits(tmp_path: Path, before: dict, after: dict) -> tuple[dict, dict]:
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _save(workbook, before)
    first = commit_file(tmp_path, workbook)["record"]
    _save(workbook, after)
    return first, commit_file(tmp_path, workbook)


def test_excel_snapshots_carry_the_core_snapshot(tmp_path: Path):
    first, _ = _two_commits(tmp_path, BASE, BASE)
    snapshot = tmp_path / first["snapshot"]
    assert CORE_SNAPSHOT_KEY in pq.read_schema(snapshot).metadata
    core = core_snapshot(snapshot)
    assert core.cells["Revenue!B4"].formula == "=SUM(B2:B3)"
    assert core.cells["Revenue!B2"].value_type == "number"


def test_constant_on_a_reference_to_a_moved_cell_is_found_through_the_core(tmp_path: Path):
    # A row is inserted, so the total moves from B4 to B5 and C1's =B4*2
    # becomes =B5*2. Someone also adds "+100". The raw formulas differ in
    # their references, so only a comparison that first moves the old
    # references (the core's) sees that the only real change is the constant.
    before = {**BASE, "C1": "=B4*2"}
    after = {**_moved_total("=SUM(B2:B4)"), "C1": "=B5*2+100"}
    _, result = _two_commits(tmp_path, before, after)
    [constant] = result["diff"]["formula_constants_added"]
    assert constant["location"] == "Revenue!C1"
    assert constant["constants"] == ["100"]
    assert "100" in constant["reason"]


def test_engine_categories_come_from_the_core(tmp_path: Path):
    _, result = _two_commits(tmp_path, BASE, {**BASE, "B4": 412000, "B2": "200000"})
    diff = result["diff"]
    [hardcode] = diff["hardcode_overrides"]
    assert hardcode == {
        "location": "Revenue!B4",
        "old_formula": "=SUM(B2:B3)",
        "old_val": "412000",
        "new_hardcoded_val": "412000",
    }
    assert diff["numbers_stored_as_text"] == [
        {"location": "Revenue!B2", "old_val": "200000", "new_val": "200000"}
    ]
    assert result["record"]["audit_status"] == "FAIL"


def test_baseline_without_a_core_snapshot_uses_the_duckdb_comparison(tmp_path: Path):
    first, _ = _two_commits(tmp_path, BASE, BASE)
    old = tmp_path / first["snapshot"]
    legacy = tmp_path / "legacy.parquet"
    pq.write_table(pq.read_table(old).replace_schema_metadata(None), legacy)
    assert core_snapshot(legacy) is None

    workbook = tmp_path / "Model.xlsx"
    _save(workbook, {**BASE, "B4": 412000})
    current = tmp_path / commit_file(tmp_path, workbook)["record"]["snapshot"]
    diff = diff_snapshots(legacy, current)
    assert [item["location"] for item in diff["hardcode_overrides"]] == ["Revenue!B4"]
    # The DuckDB path predates constant detection on moved formulas but still
    # returns every category the engine reads.
    assert {"structural_changes", "ranges_not_extended", "numbers_stored_as_text"} <= set(diff)


def _strip_core_snapshot(path: Path) -> None:
    pq.write_table(pq.read_table(path).replace_schema_metadata(None), path)


def test_verdict_against_a_baseline_without_a_core_snapshot(tmp_path: Path):
    # Histories from before the core (0.3.x) have no core snapshot to compare
    # with: the older comparison still fails a formula replaced by its value,
    # and the core still checks the edited workbook on its own.
    init_workspace(tmp_path)
    workbook = tmp_path / "Model.xlsx"
    _save(workbook, BASE)
    first = commit_file(tmp_path, workbook)["record"]
    _strip_core_snapshot(tmp_path / first["snapshot"])

    _save(workbook, BASE)
    unchanged = commit_file(tmp_path, workbook)["record"]
    assert unchanged["baseline_version"] == 1
    # The total's result is calculated (#75), so this passes and becomes the
    # baseline; strip its core snapshot too, so the next audit still compares
    # with a baseline from before the core.
    assert unchanged["audit_status"] == "PASS"
    _strip_core_snapshot(tmp_path / unchanged["snapshot"])

    _save(workbook, {**BASE, "B4": 412000})
    replaced = commit_file(tmp_path, workbook)["record"]
    assert replaced["baseline_version"] == 2
    assert replaced["audit_status"] == "FAIL"
    assert [f["location"] for f in replaced["findings"] if f["kind"] == "hardcode_override"] == [
        "Revenue!B4"
    ]
