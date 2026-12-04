import hashlib
import json
import os
import stat
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from openpyxl.utils import column_index_from_string

from attestory.core.align import (
    align_snapshots,
    ranges_not_extended,
    remap_old_rows,
    split_cell_id,
    structural_changes,
)
from attestory.core.audit import audit as core_audit
from attestory.core.audit import compare as core_compare
from attestory.core.audit import groups_of
from attestory.core.changelist import marked_sheets
from attestory.core.formulas import added_constants
from attestory.core.messages import show
from attestory.core.values import looks_numeric
from attestory.parsers.csv_extract import (
    diff_csv_snapshots,
    extract_csv_to_parquet,
)
from attestory.parsers.excel import (
    core_snapshot,
    extract_xlsx_to_parquet,
    recalculate_xlsx_with_metadata,
)
from attestory.parsers.html import diff_html_snapshots, extract_html_to_parquet
from attestory.parsers.pptx import diff_pptx_snapshots, extract_pptx_to_parquet
from attestory.rules import _resolve_excel_location, evaluate_rules, rule_entries
from attestory.signing import ensure_signing_keypair, sign_manifest

ATTESTORY_DIR = ".attestory"


class CommitPublishedError(RuntimeError):
    """The snapshot and history were written, but a later step failed.

    Retrying the commit is wrong: the audit is already recorded.
    """
AUDIT_MANIFEST_SCHEMA_VERSION = 1


def engine_version() -> str:
    """Return the installed engine version without creating a circular import."""
    try:
        from importlib.metadata import PackageNotFoundError, version

        return version("attestory")
    except PackageNotFoundError:
        from attestory import __version__

        return __version__


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@contextmanager
def _workspace_lock(meta_dir: Path) -> Iterator[None]:
    """Serialize local snapshot and history writes across processes."""
    meta_dir.mkdir(parents=True, exist_ok=True)
    lock_path = meta_dir / "commit.lock"
    with lock_path.open("a+b") as lock_file:
        try:
            if os.name == "nt":
                import msvcrt

                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b"\0")
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        except OSError as error:
            raise RuntimeError(
                f"Could not acquire Attestory workspace lock at {lock_path}: {error}"
            ) from error

        try:
            yield
        finally:
            if os.name == "nt":
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _atomic_write_text(path: Path, content: str) -> None:
    """Write and fsync a sibling temporary file before atomically replacing path."""
    temporary_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = None
    descriptor = os.open(
        temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as temporary_file:
            if mode is not None:
                os.chmod(temporary_path, mode)
            temporary_file.write(content)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def _verify_parquet_snapshot(path: Path) -> None:
    """Read the staged Parquet data so truncated or invalid snapshots are rejected."""
    connection = duckdb.connect(":memory:")
    try:
        connection.execute(
            "SELECT COUNT(*) FROM read_parquet(?)", [str(path)]
        ).fetchone()
    except duckdb.Error as error:
        raise RuntimeError(
            f"Staged snapshot is not a complete Parquet file: {path}"
        ) from error
    finally:
        connection.close()


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hash of a file without loading the entire file into RAM."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def artifact_key(root: Path, target_file: Path) -> str:
    """Return a normalized workspace-relative key for a tracked artifact."""
    workspace = root.expanduser().resolve()
    target = target_file.expanduser()
    if not target.is_absolute():
        target = workspace / target
    try:
        return target.resolve().relative_to(workspace).as_posix()
    except ValueError as error:
        raise ValueError(
            f"Artifact must be inside workspace {workspace}: {target}"
        ) from error


def commits_for_artifact(
    history: dict, key: str, *, include_legacy: bool = True
) -> list[dict]:
    """Find commits for an artifact, falling back to basename-only legacy history."""
    commits = history.get("commits", [])
    identified = [commit for commit in commits if commit.get("artifact_key") == key]
    if identified or not include_legacy or Path(key).name != key:
        return identified
    return [
        commit
        for commit in commits
        if not commit.get("artifact_key") and commit.get("file") == key
    ]


def is_baseline_eligible(commit: dict) -> bool:
    """Return whether a recorded audit may serve as the baseline for later audits.

    A FAIL audit never becomes a baseline on its own; otherwise re-committing a
    broken file would compare it against itself and report PASS. Audits without
    the ``baseline_eligible`` field predate this rule and are eligible unless
    they failed. An explicit approval always makes an audit eligible.
    """
    if commit.get("approved_baseline"):
        return True
    if "baseline_eligible" in commit:
        return bool(commit["baseline_eligible"])
    return commit.get("audit_status") != "FAIL"


def latest_baseline(commits: list[dict]) -> dict | None:
    """Return the most recent baseline-eligible audit among ``commits``."""
    for commit in reversed(commits):
        if is_baseline_eligible(commit):
            return commit
    return None


def audited_baseline(commits: list[dict], record: dict) -> dict | None:
    """Return the audit that ``record`` was compared against, if any.

    ``commits`` must be the audit history of the record's artifact. Records
    without baseline metadata predate it and were compared with the
    immediately preceding audit.
    """
    if "baseline_version" in record or "baseline_audit_id" in record:
        audit_id = record.get("baseline_audit_id")
        version = record.get("baseline_version")
        if audit_id is None and version is None:
            return None
        for commit in commits:
            if audit_id is not None and commit.get("audit_id") == audit_id:
                return commit
        for commit in commits:
            if audit_id is None and commit.get("version") == version:
                return commit
        return None
    index = next(
        (position for position, commit in enumerate(commits) if commit is record),
        None,
    )
    if index is None:
        index = commits.index(record)
    return commits[index - 1] if index > 0 else None


def init_workspace(root: Path) -> Path:
    """Initialize a local .attestory/ directory safely alongside concurrent commits."""
    root = root.expanduser().resolve()
    meta_dir = root / ATTESTORY_DIR
    with _workspace_lock(meta_dir):
        return _init_workspace_locked(root)


def _init_workspace_locked(root: Path) -> Path:
    """Initialize a workspace while its commit lock is held."""
    meta_dir = root / ATTESTORY_DIR
    (meta_dir / "snapshots").mkdir(parents=True, exist_ok=True)
    ensure_signing_keypair(meta_dir)

    rules_path = meta_dir / "rules.yaml"
    if not rules_path.exists():
        _atomic_write_text(
            rules_path,
            yaml.safe_dump(
                {
                    "version": 1,
                    "must_be_formula": [],
                    "assertions": [],
                    "cross_file_checks": [],
                    "business_rules": [
                        "Add recurring metric definitions or exclusions here so later edits keep them."
                    ],
                },
                sort_keys=False,
            ),
        )

    manifest_path = meta_dir / "history.json"
    if not manifest_path.exists():
        _atomic_write_text(manifest_path, json.dumps({"commits": []}, indent=2))

    changelog_path = meta_dir / "changelog.md"
    if not changelog_path.exists():
        _atomic_write_text(changelog_path, "# Attestory Changelog\n\n")

    return meta_dir


def _has_value_types(*snapshots: Path) -> bool:
    return all("val_type" in pq.read_schema(path).names for path in snapshots)


def _align_previous_snapshot(prev_pq: Path, curr_pq: Path, workdir: Path) -> tuple[Path, dict]:
    """Move baseline cells past inserted/deleted rows and columns.

    Returns the snapshot to compare against (the baseline itself when nothing
    moved) and the structural findings.
    """
    old_rows = pq.read_table(prev_pq).to_pylist()
    new_rows = pq.read_table(curr_pq).to_pylist()
    alignments = align_snapshots(old_rows, new_rows)
    if not alignments:
        return prev_pq, {}
    remapped, moved = remap_old_rows(old_rows, alignments)
    aligned_pq = workdir / "baseline-aligned.parquet"
    pq.write_table(
        pa.Table.from_pylist(remapped, schema=pq.read_schema(prev_pq)),
        aligned_pq,
    )
    sheet_names = {}
    new_values = {}
    for row in new_rows:
        sheet = row.get("sheet_name") or ""
        sheet_names[sheet.upper()] = sheet
        position = split_cell_id(row.get("cell_id") or "")
        if position and row.get("val_str"):
            new_values[(sheet.upper(), *position)] = row["val_str"]
    return aligned_pq, {
        "moved": moved,
        "structural_changes": structural_changes(alignments, sheet_names),
        "ranges_not_extended": ranges_not_extended(new_rows, alignments, new_values),
    }


def _span_count(location: str) -> int:
    """'Revenue!4:5' -> 2, 'S!B:D' -> 3."""
    start, _, end = location.rpartition("!")[2].partition(":")
    end = end or start
    if start.isdigit():
        return int(end) - int(start) + 1
    return column_index_from_string(end) - column_index_from_string(start) + 1


def _core_value(state: dict | None) -> str:
    """A core cell state's value as the engine's string form."""
    if not state or state.get("value") is None:
        return ""
    return str(state["value"])


def _diff_with_core(baseline, candidate, stored_cells: set[str]) -> dict:
    """The engine's Excel diff categories, computed by attestory.core.

    ``stored_cells`` lists the candidate's stored cells, empty ones included,
    which tells a cleared formula cell from one removed entirely.
    """
    report = {
        "total_changes": 0,
        "hardcode_overrides": [],
        "formula_changes": [],
        "formula_to_blanks": [],
        "missing_formula_cells": [],
        "value_changes": [],
        "numbers_stored_as_text": [],
        "formula_constants_added": [],
        "references_not_updated": [],
        "ranges_narrowed": [],
        "references_replaced": [],
        "limits_added": [],
        "formulas_inconsistent": [],
        "partially_applied": [],
        "names_changed": [],
        "structural_changes": [],
        "ranges_not_extended": [],
        "groups": [],
    }
    # Change list sheets (docs/CHANGE_LIST.md) are never compared as edits.
    list_sheets = {
        sheet.upper()
        for snapshot in (baseline, candidate)
        for sheet, _ in marked_sheets(snapshot)
    }
    findings = [
        finding
        for finding in core_compare(baseline, candidate)
        if finding.location.rpartition("!")[0].upper() not in list_sheets
    ]
    # Identical changes side by side are shown once; each entry keeps its
    # group id. Blocking findings are never grouped.
    report["groups"] = [asdict(group) for group in groups_of(findings)]
    for finding in findings:
        before, after = finding.before or {}, finding.after or {}
        location = finding.location
        moved = {"old_location": finding.moved_from} if finding.moved_from else {}
        old_val, new_val = _core_value(before), _core_value(after)
        kind = finding.kind
        if kind.startswith(("rows_", "columns_")) or kind == "sheet_renamed":
            report["structural_changes"].append(
                {
                    "location": location,
                    "change": kind,
                    "count": 1 if kind == "sheet_renamed" else _span_count(location),
                    "old_val": "",
                    "new_val": (
                        f"Sheet renamed from {finding.moved_from}"
                        if kind == "sheet_renamed"
                        else finding.title
                    ),
                }
            )
            continue
        if kind == "range_not_extended":
            report["ranges_not_extended"].append(
                {
                    "location": location,
                    "formula": after.get("formula", ""),
                    "range": finding.range,
                    "inserted": finding.inserted,
                    "old_val": "",
                    "new_val": finding.title,
                    "reason": finding.explanation,
                }
            )
            continue
        report["total_changes"] += 1
        if kind == "partially_applied":
            report["partially_applied"].append(
                {
                    "location": location,
                    "changed": finding.range,
                    "old_formula": before.get("formula", ""),
                    "new_formula": after.get("formula", ""),
                    "old_val": before.get("formula", ""),
                    "new_val": after.get("formula", ""),
                    "reason": finding.explanation,
                }
            )
            continue
        if kind == "inconsistent_with_neighbours":
            report["formulas_inconsistent"].append(
                {
                    "location": location,
                    "formula": after.get("formula", ""),
                    "expected_formula": finding.expected,
                    "neighbours": finding.range,
                    "old_val": finding.expected,
                    "new_val": after.get("formula", ""),
                    "blocking": finding.severity == "blocking",
                    "reason": finding.explanation,
                    **moved,
                }
            )
            continue
        if kind in {"name_redirected", "name_removed", "name_added"}:
            report["names_changed"].append(
                {
                    "location": location,
                    "change": kind,
                    "old_val": before.get("refers_to", ""),
                    "new_val": after.get("refers_to", ""),
                    "blocking": finding.severity == "blocking",
                    "reason": finding.explanation,
                }
            )
            continue
        if kind == "formula_replaced":
            report["hardcode_overrides"].append(
                {
                    "location": location,
                    "old_formula": before.get("formula", ""),
                    "old_val": old_val,
                    "new_hardcoded_val": new_val,
                    **moved,
                }
            )
        elif kind == "formula_removed":
            report[
                "formula_to_blanks" if location in stored_cells else "missing_formula_cells"
            ].append(
                {
                    "location": location,
                    "formula": before.get("formula", ""),
                    "old_val": old_val,
                    **moved,
                }
            )
        elif kind in {
            "formula_changed",
            "formula_added",
            "constant_added",
            "references_not_updated",
            "range_narrowed",
            "reference_replaced",
            "limit_added",
        }:
            change = {
                "location": location,
                "old_formula": before.get("formula", ""),
                "new_formula": after.get("formula", ""),
                "old_val": old_val,
                "new_val": new_val,
                **moved,
            }
            if finding.group:
                change["group"] = finding.group
            # A formula left pointing at moved cells has the same text; listing
            # it as a formula edit would show "=B14-B15 -> =B14-B15".
            if kind != "references_not_updated":
                report["formula_changes"].append(change)
            if kind == "constant_added":
                constants = list(finding.constants or [])
                change["added_constants"] = constants
                report["formula_constants_added"].append(
                    {
                        "location": location,
                        "old_formula": change["old_formula"],
                        "new_formula": change["new_formula"],
                        "constants": constants,
                        "old_val": change["old_formula"],
                        "new_val": change["new_formula"],
                        "reason": finding.explanation,
                        **moved,
                    }
                )
            elif kind == "references_not_updated":
                report["references_not_updated"].append(
                    {
                        "location": location,
                        "formula": change["new_formula"],
                        "expected_formula": finding.expected,
                        "old_val": change["old_formula"],
                        "new_val": change["new_formula"],
                        "reason": finding.explanation,
                        **moved,
                    }
                )
            elif kind == "range_narrowed":
                report["ranges_narrowed"].append(
                    {
                        "location": location,
                        "old_formula": change["old_formula"],
                        "new_formula": change["new_formula"],
                        "range": finding.range,
                        "narrowed_to": finding.narrowed_to,
                        "old_val": change["old_formula"],
                        "new_val": change["new_formula"],
                        "reason": finding.explanation,
                        **moved,
                    }
                )
            elif kind == "limit_added":
                report["limits_added"].append(
                    {
                        "location": location,
                        "old_formula": change["old_formula"],
                        "new_formula": change["new_formula"],
                        "constants": list(finding.constants or []),
                        "old_val": change["old_formula"],
                        "new_val": change["new_formula"],
                        "reason": finding.explanation,
                        **moved,
                    }
                )
            elif kind == "reference_replaced":
                report["references_replaced"].append(
                    {
                        "location": location,
                        "old_formula": change["old_formula"],
                        "new_formula": change["new_formula"],
                        "references": list(finding.references or []),
                        "constants": list(finding.constants or []),
                        "old_val": change["old_formula"],
                        "new_val": change["new_formula"],
                        "reason": finding.explanation,
                        **moved,
                    }
                )
        elif kind == "formula_deleted":
            # Deleted with its row or column: listed with the formula it had.
            report["value_changes"].append(
                {"location": location, "old_val": before.get("formula", ""), "new_val": "", **moved}
            )
        elif kind in {"value_changed", "number_stored_as_text"}:
            change = {"location": location, "old_val": old_val, "new_val": new_val, **moved}
            old_type, new_type = before.get("value_type"), after.get("value_type")
            if old_type != new_type and old_type != "empty" and new_type != "empty":
                change["old_type"], change["new_type"] = old_type, new_type
            report["value_changes"].append(change)
            if kind == "number_stored_as_text":
                report["numbers_stored_as_text"].append(
                    {"location": location, "old_val": old_val, "new_val": new_val}
                )
    return report


def diff_snapshots(prev_pq: Path, curr_pq: Path) -> dict:
    """Use DuckDB FULL OUTER JOIN over Parquet snapshots to detect hardcode overrides, formula edits, and value changes.

    Cells are matched by address after accounting for inserted and deleted
    rows and columns, so a cell that moved is compared with where it went.
    Snapshots that carry attestory.core's snapshot are compared by the core;
    older ones use the DuckDB comparison below.
    """
    baseline, candidate = core_snapshot(prev_pq), core_snapshot(curr_pq)
    if baseline is not None and candidate is not None:
        cells = pq.read_table(curr_pq, columns=["sheet_name", "cell_id"]).to_pylist()
        stored = {f"{row['sheet_name']}!{row['cell_id']}" for row in cells}
        return _diff_with_core(baseline, candidate, stored)
    with tempfile.TemporaryDirectory(prefix="attestory-align-") as workdir:
        compare_pq, layout = _align_previous_snapshot(prev_pq, curr_pq, Path(workdir))
        result = _diff_cell_snapshots(compare_pq, curr_pq)
    moved = layout.get("moved", {})
    for key in (
        "hardcode_overrides",
        "formula_changes",
        "formula_to_blanks",
        "missing_formula_cells",
        "value_changes",
    ):
        for entry in result[key]:
            old_location = moved.get(entry["location"])
            if old_location:
                entry["old_location"] = old_location
    result["structural_changes"] = layout.get("structural_changes", [])
    result["ranges_not_extended"] = layout.get("ranges_not_extended", [])
    return result


def _diff_cell_snapshots(prev_pq: Path, curr_pq: Path) -> dict:
    typed = _has_value_types(prev_pq, curr_pq)
    type_columns = (
        "p.val_type AS old_type, c.val_type AS new_type"
        if typed
        else "NULL AS old_type, NULL AS new_type"
    )
    type_changed = "OR p.val_type IS DISTINCT FROM c.val_type" if typed else ""
    con = duckdb.connect(":memory:")
    query = f"""
        SELECT
            COALESCE(p.sheet_name, c.sheet_name) AS sheet_name,
            COALESCE(p.cell_id, c.cell_id) AS cell_id,
            p.is_formula AS was_formula,
            c.is_formula AS is_formula,
            c.cell_id IS NOT NULL AS is_present,
            p.formula AS old_formula,
            c.formula AS new_formula,
            p.val_str AS old_val,
            c.val_str AS new_val,
            p.norm_formula AS old_norm,
            c.norm_formula AS new_norm,
            {type_columns}
        FROM read_parquet(?) p
        FULL OUTER JOIN read_parquet(?) c
            ON p.sheet_name = c.sheet_name AND p.cell_id = c.cell_id
        WHERE (
            p.norm_formula IS DISTINCT FROM c.norm_formula
            OR p.val_str IS DISTINCT FROM c.val_str
            {type_changed}
        )
          AND (
              COALESCE(p.norm_formula, '') != ''
              OR COALESCE(c.norm_formula, '') != ''
              OR COALESCE(p.val_str, '') != ''
              OR COALESCE(c.val_str, '') != ''
          )
        ORDER BY sheet_name, cell_id
    """
    changes = con.execute(query, [prev_pq.as_posix(), curr_pq.as_posix()]).fetchall()
    con.close()

    hardcode_overrides = []
    formula_changes = []
    formula_to_blanks = []
    missing_formula_cells = []
    value_changes = []
    numbers_stored_as_text = []

    for (
        sheet,
        cell,
        was_f,
        is_f,
        is_present,
        old_f,
        new_f,
        old_v,
        new_v,
        old_norm,
        new_norm,
        old_type,
        new_type,
    ) in changes:
        loc = f"{sheet}!{cell}"
        if was_f and not is_present:
            missing_formula_cells.append(
                {"location": loc, "formula": old_f, "old_val": old_v}
            )
        elif was_f and not is_f and new_v == "":
            formula_to_blanks.append(
                {"location": loc, "formula": old_f, "old_val": old_v}
            )
        elif was_f and not is_f and new_v != "":
            hardcode_overrides.append(
                {
                    "location": loc,
                    "old_formula": old_f,
                    "old_val": old_v,
                    "new_hardcoded_val": new_v,
                }
            )
        elif (old_norm or "") != (new_norm or ""):
            formula_changes.append(
                {
                    "location": loc,
                    "old_formula": old_f,
                    "new_formula": new_f,
                    "old_val": old_v,
                    "new_val": new_v,
                }
            )
        else:
            change = {"location": loc, "old_val": old_v, "new_val": new_v}
            if old_type and new_type and old_type != new_type:
                change["old_type"] = old_type
                change["new_type"] = new_type
            value_changes.append(change)
            if (
                not was_f
                and not is_f
                and old_type == "number"
                and new_type == "text"
                and looks_numeric(new_v)
            ):
                numbers_stored_as_text.append(
                    {"location": loc, "old_val": old_v, "new_val": new_v}
                )

    # A typed number added to an otherwise unchanged calculation is a common
    # way to force a total. It isn't a failure, but it's worth a look.
    formula_constants_added = []
    for change in formula_changes:
        constants = added_constants(change["old_formula"], change["new_formula"])
        if constants:
            change["added_constants"] = constants
            listed = ", ".join(constants)
            formula_constants_added.append(
                {
                    "location": change["location"],
                    "old_formula": change["old_formula"],
                    "new_formula": change["new_formula"],
                    "constants": constants,
                    "old_val": change["old_formula"],
                    "new_val": change["new_formula"],
                    "reason": (
                        f"The formula still uses the same cells but now also adds "
                        f"the typed number {listed}. Check that it isn't a manual "
                        "adjustment to force the result."
                    ),
                }
            )

    return {
        "total_changes": len(changes),
        "hardcode_overrides": hardcode_overrides,
        "formula_changes": formula_changes,
        "formula_to_blanks": formula_to_blanks,
        "missing_formula_cells": missing_formula_cells,
        "value_changes": value_changes,
        "numbers_stored_as_text": numbers_stored_as_text,
        "formula_constants_added": formula_constants_added,
    }


def diff_file_snapshots(prev_pq: Path, curr_pq: Path, file_name: str) -> dict:
    extension = Path(file_name).suffix.lower()
    if extension == ".pptx":
        return diff_pptx_snapshots(prev_pq, curr_pq)
    if extension == ".xlsx":
        return diff_snapshots(prev_pq, curr_pq)
    if extension == ".html":
        return diff_html_snapshots(prev_pq, curr_pq)
    if extension == ".csv":
        return diff_csv_snapshots(prev_pq, curr_pq)
    raise ValueError(f"Unsupported file type: {file_name}")


# Blocking core findings the engine reports in its own way: a missing
# baseline and formulas without results are incomplete findings here.
_ENGINE_REPORTED = {"no_baseline", "not_calculated"}
# Blocking core findings shown as changes and formula errors rather than as
# rule violations; they still fail the audit.
_SHOWN_AS_CHANGES = {"formula_replaced", "formula_removed", "new_error"}
# The engine's names for core finding kinds, where they differ.
_RULE_NAMES = {"constant_added": "formula_constant_added"}
_CHECK_REASONS = {
    "number_stored_as_text": "A number was replaced by text.",
    "inconsistent_with_neighbours": (
        "A new or changed formula has a typed number where its neighbours use a cell."
    ),
    "name_redirected": "A name now refers to different cells.",
    "name_removed": "A name used by formulas was deleted.",
    "result_out_of_date": "A saved result doesn't match its inputs.",
    "missing_sheet": "A formula refers to a sheet that doesn't exist.",
    "references_not_updated": "A formula still points at cells that moved.",
    "range_narrowed": "A formula's range lost cells.",
    "subtotal_counted_twice": "A total adds up a subtotal and the cells it already adds up.",
    "error_hidden": "A formula now shows a value where it would show an error.",
    "total_misses_inserted": "A total leaves out lines inserted between its range and itself.",
    "lookup_made_approximate": "A lookup changed from an exact to an approximate match.",
    "reference_replaced": "A formula's cell reference was replaced by a typed number.",
    "limit_added": "A formula was given a typed floor or cap with MAX or MIN.",
    "formula_constant_added": "A typed number was added to a formula.",
}


def _core_violation(finding) -> dict:
    """A blocking attestory.core finding as an engine rule violation."""
    before, after = finding.before or {}, finding.after or {}
    rule = _RULE_NAMES.get(finding.kind, finding.kind)
    description = finding.explanation
    if rule == "number_stored_as_text":
        expected = f"a number (was {_core_value(before)})"
        actual = f"text {_core_value(after)!r}"
        description = (
            "This cell held a number and now holds text that looks like a "
            "number. Excel's SUM and most formulas skip text, so totals that "
            "depend on it change. Enter it as a number."
        )
    elif rule == "result_out_of_date":
        calculated, saved = show(finding.calculated), show(after.get("value"), "number")
        expected = f"{calculated} (calculated from the saved inputs)"
        actual = f"{saved} (saved result)"
        description = (
            f"The formula {after.get('formula')} calculates to {calculated} from "
            f"the values saved in the file, but its saved result is {saved}. "
            "Its inputs were changed without recalculating. Open the workbook "
            "in Excel or LibreOffice, save it, and check again."
        )
    elif rule == "missing_sheet":
        expected = f"a sheet called {finding.sheet}"
        actual = f"no sheet called {finding.sheet} (formula {after.get('formula')})"
        description = f"{finding.explanation} {finding.next_step}"
    elif rule == "request_done_wrong":
        expected = f"request {finding.request} in the change list done as asked"
        actual = "its check doesn't pass"
    elif rule in {"name_redirected", "name_removed"}:
        expected, actual = before.get("refers_to", ""), after.get("refers_to", "")
    elif rule == "total_misses_inserted":
        expected = f"a range that includes the inserted {finding.inserted}"
        actual = f"{finding.range} ({after.get('formula')})"
    elif rule in {"inconsistent_with_neighbours", "references_not_updated"}:
        expected, actual = finding.expected or "", after.get("formula", "")
    elif rule == "ranges_misaligned":
        expected = f"{finding.range} and {(finding.references or [''])[0]} starting on the same row"
        actual = after.get("formula", "")
    elif rule == "lookup_on_unsorted_data":
        expected = f"{finding.range} sorted in {finding.detail} order, or an exact match"
        actual = after.get("formula", "")
    elif before.get("formula") or after.get("formula"):
        expected, actual = before.get("formula", ""), after.get("formula", "")
    else:
        expected, actual = _core_value(before), _core_value(after)
    violation = {
        "rule": rule,
        "location": finding.location,
        "expected": expected,
        "actual": actual,
        "description": description,
    }
    if finding.code:
        # A lint rule's code (docs/LINT.md), as attestory lint reports it.
        violation["code"] = finding.code
    return violation


def commit_file(
    root: Path,
    target_file: Path,
    message: str = "",
    *,
    recalculate: bool = False,
    artifact_path: str | Path | None = None,
    change_list: dict | None = None,
) -> dict:
    """Create and publish one snapshot while holding the workspace commit lock.

    ``change_list`` is a change list given outside the workbook (the YAML form
    in docs/CHANGE_LIST.md); without it, the workbook's own list is read.
    """
    root = root.expanduser().resolve()
    with _workspace_lock(root / ATTESTORY_DIR):
        _init_workspace_locked(root)
        return _commit_file_locked(
            root,
            target_file,
            message,
            recalculate=recalculate,
            artifact_path=artifact_path,
            change_list=change_list,
        )


def _commit_file_locked(
    root: Path,
    target_file: Path,
    message: str = "",
    *,
    recalculate: bool = False,
    artifact_path: str | Path | None = None,
    change_list: dict | None = None,
) -> dict:
    """Create a new Parquet snapshot for target_file, diff against prior version, and append to changelog.md."""
    root = root.expanduser().resolve()
    target_file = target_file.expanduser()
    if not target_file.is_absolute():
        target_file = root / target_file
    target_file = target_file.resolve()
    meta_dir = root / ATTESTORY_DIR

    target_key = (
        Path(str(artifact_path).replace("\\", "/")).as_posix()
        if artifact_path is not None
        else artifact_key(root, target_file)
    )
    if (
        Path(target_key).is_absolute()
        or ".." in Path(target_key).parts
        or target_key in {"", "."}
    ):
        raise ValueError(f"Invalid workspace-relative artifact path: {target_key}")
    artifact_path = Path(target_key)
    if target_file != root and not target_file.is_relative_to(root):
        raise ValueError(f"Artifact must be inside workspace {root}: {target_file}")

    extension = target_file.suffix.lower()
    if extension not in {".xlsx", ".pptx", ".html", ".csv"}:
        raise ValueError("Attestory supports .xlsx, .pptx, .html, and .csv files.")
    if recalculate and extension != ".xlsx":
        raise ValueError("--recalculate is only supported for .xlsx workbooks.")

    submitted_sha256 = sha256_file(target_file)
    recalculation = None
    audited_file = target_file
    if recalculate:
        recalculation = recalculate_xlsx_with_metadata(target_file)
        if recalculation["status"] == "success":
            audited_file = recalculation["audit_path"]
        else:
            audited_file = target_file
    recalculation_warnings = (
        recalculation["changed_cached_values"] if recalculation else []
    )

    manifest_path = meta_dir / "history.json"
    history = json.loads(manifest_path.read_text(encoding="utf-8"))

    for commit in history["commits"]:
        if not commit.get("artifact_key"):
            commit.setdefault("identity_ambiguous", True)
            commit.setdefault(
                "identity_warning",
                "Legacy history stores only a basename; verify the artifact path.",
            )

    file_commits = commits_for_artifact(history, target_key, include_legacy=False)
    next_ver = len(file_commits) + 1
    identity_hash = hashlib.sha256(target_key.encode("utf-8")).hexdigest()
    stem = target_file.stem.replace(" ", "_")
    curr_pq = meta_dir / "snapshots" / f"{stem}_{identity_hash}_v{next_ver}.parquet"
    extractors = {
        ".xlsx": extract_xlsx_to_parquet,
        ".pptx": extract_pptx_to_parquet,
        ".html": extract_html_to_parquet,
        ".csv": extract_csv_to_parquet,
    }
    staged_pq = meta_dir / "snapshots" / f".attestory-stage-{uuid.uuid4().hex}.parquet"
    file_hash = submitted_sha256
    try:
        stats = extractors[extension](audited_file, staged_pq)
        if sha256_file(target_file) != file_hash:
            raise RuntimeError(
                f"Artifact changed while creating its snapshot: {target_key}. "
                "Retry the commit after the file stops changing."
            )
        snapshot_hash = sha256_file(staged_pq)
        _verify_parquet_snapshot(staged_pq)
        if sha256_file(staged_pq) != snapshot_hash:
            raise RuntimeError(
                f"Staged snapshot changed during verification: {staged_pq}"
            )
        with staged_pq.open("rb+") as snapshot_file:
            os.fsync(snapshot_file.fileno())
        os.replace(staged_pq, curr_pq)
        if sha256_file(curr_pq) != snapshot_hash:
            raise RuntimeError(f"Published snapshot digest mismatch: {curr_pq}")
    finally:
        staged_pq.unlink(missing_ok=True)
        if recalculation and recalculation.get("audit_path"):
            Path(recalculation["audit_path"]).unlink(missing_ok=True)

    # Values are unavailable only when the audited file (the recalculated copy
    # after a successful recalculation) has no result for a formula.
    unavailable_values = [
        warning
        for warning in stats.get("formula_cache_warnings", [])
        if warning["warning"] == "uncached"
    ]
    engine_unsupported = (
        recalculation.get("unsupported_formulas", []) if recalculation else []
    )
    unsupported_locations = {item["location"] for item in engine_unsupported}
    if unsupported_locations:
        stats["errors"] = [
            error
            for error in stats.get("errors", [])
            if error["location"] not in unsupported_locations
        ]
        stats["unsupported_formulas"] = engine_unsupported

    if recalculation_warnings:
        warnings_by_location = {
            warning["location"]: warning
            for warning in stats.get("formula_cache_warnings", [])
        }
        warnings_by_location.update(
            {warning["location"]: warning for warning in recalculation_warnings}
        )
        stats["formula_cache_warnings"] = list(warnings_by_location.values())

    baseline_commit = latest_baseline(file_commits)
    diff_report = None
    if baseline_commit:
        prev_pq = root / baseline_commit["snapshot"]
        diff_report = diff_file_snapshots(prev_pq, curr_pq, target_key)

    rule_results = evaluate_rules(
        root, target_file, curr_pq, history, artifact_key=target_key
    )
    rule_violations = rule_results["violations"]
    incomplete_findings = rule_results["incomplete_findings"]
    required_checks = list(rule_results.get("check_statuses", []))
    # The verdict on the workbook itself comes from attestory.core, the same
    # audit the browser checker runs; the engine adds rules.yaml, history and
    # recalculation around it. Snapshots taken before the core existed can't
    # be compared by it, so their edits are judged by the older diff below.
    candidate_core = core_snapshot(curr_pq) if extension == ".xlsx" else None
    baseline_core = (
        core_snapshot(root / baseline_commit["snapshot"])
        if candidate_core is not None and baseline_commit
        else None
    )
    legacy_baseline = baseline_commit is not None and baseline_core is None
    core_failed = False
    # The core's report, kept with the snapshot: the receipt is drawn from it
    # (attestory.core.receipt, the same receipt as the browser and desktop app).
    core_record = None
    change_list_report = None
    if change_list is not None and candidate_core is None:
        raise ValueError("A change list can only be checked for an .xlsx workbook.")
    if candidate_core is not None:
        core_report = core_audit(baseline_core, candidate_core, change_list=change_list)
        core_record = {
            "report": core_report.to_dict(),
            "formulas": sum(1 for cell in candidate_core.cells.values() if cell.formula),
        }
        change_list_report = core_report.change_list
        if baseline_core is not None:
            # Only formulas the edit can reach can hold a new error; the core
            # lists them in its not_calculated finding.
            reached = {
                location
                for finding in core_report.findings
                if finding.kind == "not_calculated"
                for location in finding.locations or [finding.location]
            }
            unavailable_values = [
                warning
                for warning in unavailable_values
                if warning["location"] in reached
            ]
        for finding in core_report.findings:
            if finding.severity != "blocking" or finding.kind in _ENGINE_REPORTED:
                continue
            # LibreOffice can't evaluate these; reported as incomplete below.
            if finding.kind == "new_error" and finding.location in unsupported_locations:
                continue
            core_failed = True
            if finding.kind in _SHOWN_AS_CHANGES:
                continue
            violation = _core_violation(finding)
            violation["source"] = "core"
            rule_violations.append(violation)
            required_checks.append({
                "check": violation["rule"],
                "location": finding.location,
                "status": "failed",
                "required": True,
                "reason": _CHECK_REASONS.get(violation["rule"], finding.title + "."),
            })
    if unsupported_locations:
        retained = []
        for violation in rule_violations:
            resolved = violation.get("location")
            if violation.get("rule") == "numeric_assertion":
                resolved, _ = _resolve_excel_location(curr_pq, resolved)
            if (
                violation.get("rule") == "numeric_assertion"
                and resolved in unsupported_locations
            ):
                incomplete_findings.append(
                    {
                        "rule": "numeric_assertion",
                        "location": violation["location"],
                        "reason": (
                            "LibreOffice could not evaluate the formula this "
                            "assertion depends on."
                        ),
                    }
                )
            else:
                retained.append(violation)
        rule_violations = retained
    if recalculation and recalculation["status"] == "failed":
        # Only checks that read calculated values depend on recalculation.
        # must_be_formula inspects formula structure, so its failures stand.
        required_rules = {"numeric_assertion", "cross_file_check"}
        retained_violations = []
        for violation in rule_violations:
            if violation.get("rule") in required_rules:
                incomplete_findings.append(
                    {
                        "rule": "recalculation",
                        "location": violation.get("location", target_key),
                        "reason": (
                            "LibreOffice recalculation failed; "
                            f"{recalculation['error']} Required inputs are unavailable."
                        ),
                    }
                )
            else:
                retained_violations.append(violation)
        rule_violations = retained_violations
        if not any(
            finding["rule"] == "recalculation"
            for finding in incomplete_findings
        ):
            incomplete_findings.append(
                {
                    "rule": "recalculation",
                    "location": target_key,
                    "reason": (
                        "LibreOffice recalculation failed; "
                        f"{recalculation['error']} Required inputs are unavailable."
                    ),
                }
            )
        required_checks.append({
            "check": "recalculation",
            "location": target_key,
            "status": "skipped",
            "required": True,
            "reason": recalculation["error"],
        })
    evaluated_rules = rule_entries(root)
    # Compared with the baseline, not the previous audit: an audit with a
    # removed rule doesn't become the baseline, so re-committing can't clear
    # the finding. A person accepts the new rules with `attestory approve`.
    previous_rules = baseline_commit.get("evaluated_rules") if baseline_commit else None
    if previous_rules is not None:
        removed = sorted(set(previous_rules) - set(evaluated_rules))
        if removed:
            listed = "; ".join(removed[:5]) + (
                f"; and {len(removed) - 5} more" if len(removed) > 5 else ""
            )
            reason = (
                f"{len(removed)} rule(s) checked for the baseline audit "
                f"(v{baseline_commit['version']}) were removed or changed in "
                f".attestory/rules.yaml: {listed}. Run `attestory approve` to "
                "accept the new rules."
            )
            incomplete_findings.append(
                {
                    "rule": "ruleset_change",
                    "location": ".attestory/rules.yaml",
                    "reason": reason,
                }
            )
            required_checks.append({
                "check": "ruleset_change",
                "location": ".attestory/rules.yaml",
                "status": "skipped",
                "required": True,
                "reason": reason,
            })
    if extension == ".xlsx" and baseline_commit is None:
        if file_commits:
            reason = (
                "Earlier snapshots exist, but every earlier audit failed, so none "
                "can serve as a baseline; comparative checks cannot run. Approve a "
                "known-good version with `attestory approve`."
            )
            check_reason = "No earlier audit is eligible to serve as a baseline."
        else:
            reason = (
                "No prior snapshot exists for this workbook; comparative checks "
                "cannot run."
            )
            check_reason = "No prior snapshot exists for this workbook."
        incomplete_findings.append(
            {
                "rule": "missing_baseline",
                "location": target_key,
                "reason": reason,
            }
        )
        required_checks.append({
            "check": "baseline",
            "location": target_key,
            "status": "skipped",
            "required": True,
            "reason": check_reason,
        })
    for warning in unavailable_values:
        incomplete_findings.append(
            {
                "rule": "formula_cache",
                "location": warning["location"],
                "reason": "The formula has no cached result, so checks that depend on its value cannot run.",
            }
        )
        required_checks.append({
            "check": "formula_cache",
            "location": warning["location"],
            "status": "skipped",
            "required": True,
            "reason": "Formula cache is unavailable.",
        })
    for item in engine_unsupported:
        incomplete_findings.append(
            {
                "rule": "recalculation",
                "location": item["location"],
                "reason": item["reason"],
            }
        )
        required_checks.append({
            "check": "recalculation",
            "location": item["location"],
            "status": "unsupported",
            "required": True,
            "reason": item["reason"],
        })
    # Without the core's audit (other formats, or an Excel baseline from before
    # the core), formula errors and the older diff's lost formulas fail.
    judged_by_diff = candidate_core is None or legacy_baseline
    failed_checks = bool(
        core_failed
        or rule_violations
        or (candidate_core is None and stats.get("errors"))
        or (
            judged_by_diff
            and diff_report
            and (
                diff_report.get("hardcode_overrides")
                or diff_report.get("formula_to_blanks")
                or diff_report.get("missing_formula_cells")
            )
        )
    )
    audit_status = (
        "FAIL"
        if failed_checks
        else "INCOMPLETE"
        if incomplete_findings
        else "PASS"
    )
    recalculation_record = None
    if recalculation:
        recalculation_record = {
            "status": recalculation["status"],
            "submitted_sha256": recalculation["submitted_sha256"],
            "recalculated_sha256": recalculation["recalculated_sha256"],
            "calculation_engine": recalculation["calculation_engine"],
            "calculation_engine_version": recalculation[
                "calculation_engine_version"
            ],
            "changed_cached_values": recalculation["changed_cached_values"],
            "unsupported_formulas": recalculation.get("unsupported_formulas", []),
            "audit_artifact": recalculation["audit_artifact"],
            "audit_artifact_sha256": recalculation["audit_artifact_sha256"],
            "error": recalculation["error"],
        }
    # Only a PASS advances the baseline. When no baseline exists yet, the first
    # audit that did not fail becomes it (for example a first capture, which is
    # INCOMPLETE only because it has nothing to compare against).
    baseline_eligible = audit_status == "PASS" or (
        baseline_commit is None and audit_status != "FAIL"
    )
    rules_path = meta_dir / "rules.yaml"
    ruleset_digest = (
        _sha256_bytes(rules_path.read_bytes())
        if rules_path.is_file()
        else None
    )
    audit_id = f"aud_{uuid.uuid4().hex}"
    findings = []
    for finding in incomplete_findings:
        findings.append({"kind": "incomplete", **finding})
    for violation in rule_violations:
        findings.append({"kind": "rule_violation", **violation})
    for error in stats.get("errors", []):
        findings.append({"kind": "formula_error", **error})
    if diff_report:
        for kind, entries in (
            ("hardcode_override", diff_report.get("hardcode_overrides", [])),
            ("formula_change", diff_report.get("formula_changes", [])),
            ("formula_to_blank", diff_report.get("formula_to_blanks", [])),
            ("missing_formula_cell", diff_report.get("missing_formula_cells", [])),
            ("value_change", diff_report.get("value_changes", [])),
            ("structural_change", diff_report.get("structural_changes", [])),
            ("range_not_extended", diff_report.get("ranges_not_extended", [])),
            ("formula_constant_added", diff_report.get("formula_constants_added", [])),
            ("references_not_updated", diff_report.get("references_not_updated", [])),
            ("range_narrowed", diff_report.get("ranges_narrowed", [])),
            ("reference_replaced", diff_report.get("references_replaced", [])),
            ("limit_added", diff_report.get("limits_added", [])),
            ("inconsistent_with_neighbours", diff_report.get("formulas_inconsistent", [])),
            ("partially_applied", diff_report.get("partially_applied", [])),
            ("name_changed", diff_report.get("names_changed", [])),
        ):
            for finding in entries:
                findings.append({"kind": kind, **finding})
    audit_manifest = {
        "schema_version": AUDIT_MANIFEST_SCHEMA_VERSION,
        "audit_id": audit_id,
        "baseline_sha256": baseline_commit.get("sha256") if baseline_commit else None,
        "candidate_sha256": file_hash,
        "baseline_hash": baseline_commit.get("sha256") if baseline_commit else None,
        "candidate_hash": file_hash,
        "baseline": {
            "status": "available" if baseline_commit else "missing",
            "version": baseline_commit.get("version") if baseline_commit else None,
            "audit_id": baseline_commit.get("audit_id") if baseline_commit else None,
            "sha256": baseline_commit.get("sha256") if baseline_commit else None,
            "snapshot_sha256": (
                baseline_commit.get("snapshot_sha256") if baseline_commit else None
            ),
        },
        "candidate": {
            "sha256": file_hash,
            "snapshot_sha256": snapshot_hash,
        },
        "baseline_snapshot_sha256": (
            baseline_commit.get("snapshot_sha256") if baseline_commit else None
        ),
        "candidate_snapshot_sha256": snapshot_hash,
        "snapshot_digests": {
            "baseline": baseline_commit.get("snapshot_sha256") if baseline_commit else None,
            "candidate": snapshot_hash,
        },
        "evaluated_ruleset_digest": ruleset_digest,
        "ruleset_digest": ruleset_digest,
        "ruleset_sha256": ruleset_digest,
        "engine_version": engine_version(),
        "outcome": audit_status,
        "findings": findings,
        "recalculation": recalculation_record,
        "required_checks": required_checks,
    }
    private_key, _ = ensure_signing_keypair(meta_dir)
    audit_signature = sign_manifest(
        audit_manifest,
        private_key,
    )
    core_report_path = None
    if core_record is not None:
        core_report_path = curr_pq.with_name(curr_pq.stem + ".audit.json")
        core_report_path.write_text(json.dumps(core_record, default=str), encoding="utf-8")
    record = {
        "version": next_ver,
        "file": target_key,
        "artifact_key": target_key,
        "sha256": file_hash,
        "snapshot_sha256": snapshot_hash,
        "timestamp": datetime.now(UTC).isoformat(),
        "message": message or f"Snapshot v{next_ver}",
        "snapshot": str(curr_pq.relative_to(root)),
        "stats": stats,
        "rule_violations": rule_violations,
        "incomplete_findings": incomplete_findings,
        "audit_status": audit_status,
        "core_report": str(core_report_path.relative_to(root)) if core_report_path else None,
        "baseline_eligible": baseline_eligible,
        "baseline_version": baseline_commit.get("version") if baseline_commit else None,
        "baseline_audit_id": (
            baseline_commit.get("audit_id") if baseline_commit else None
        ),
        "evaluated_rules": evaluated_rules,
        "submitted_workbook_sha256": submitted_sha256,
        "recalculated_workbook_sha256": (
            recalculation["recalculated_sha256"] if recalculation else None
        ),
        "audited_artifact": (
            recalculation["audit_artifact"]
            if recalculation
            else "submitted_workbook"
        ),
        "audited_artifact_sha256": (
            recalculation["audit_artifact_sha256"]
            if recalculation
            else submitted_sha256
        ),
        "calculation_engine": (
            recalculation["calculation_engine"] if recalculation else None
        ),
        "calculation_engine_version": (
            recalculation["calculation_engine_version"] if recalculation else None
        ),
        "changed_cached_values": (
            recalculation["changed_cached_values"] if recalculation else []
        ),
        "recalculation": recalculation_record,
        # The change list read or given for this check, kept so the record
        # survives if the sheet is later deleted (docs/CHANGE_LIST.md).
        "change_list": change_list_report,
        "audit_id": audit_id,
        "manifest_schema_version": AUDIT_MANIFEST_SCHEMA_VERSION,
        "schema_version": AUDIT_MANIFEST_SCHEMA_VERSION,
        "baseline_sha256": audit_manifest["baseline_sha256"],
        "candidate_sha256": file_hash,
        "baseline_hash": audit_manifest["baseline_hash"],
        "candidate_hash": audit_manifest["candidate_hash"],
        "baseline_snapshot_sha256": audit_manifest["baseline_snapshot_sha256"],
        "candidate_snapshot_sha256": snapshot_hash,
        "snapshot_digests": audit_manifest["snapshot_digests"],
        "evaluated_ruleset_digest": ruleset_digest,
        "ruleset_digest": ruleset_digest,
        "ruleset_sha256": ruleset_digest,
        "engine_version": audit_manifest["engine_version"],
        "outcome": audit_status,
        "findings": findings,
        "audit_manifest": audit_manifest,
        "signature": audit_signature,
        "required_checks": required_checks,
        "diff_summary": {
            "total_changes": diff_report["total_changes"] if diff_report else 0,
            "hardcode_overrides": len(diff_report.get("hardcode_overrides", []))
            if diff_report
            else 0,
            "formula_changes": len(diff_report["formula_changes"])
            if diff_report and "formula_changes" in diff_report
            else 0,
            "formula_to_blanks": len(diff_report.get("formula_to_blanks", []))
            if diff_report
            else 0,
            "missing_formula_cells": len(
                diff_report.get("missing_formula_cells", [])
            )
            if diff_report
            else 0,
        },
    }
    history["commits"].append(record)
    _atomic_write_text(manifest_path, json.dumps(history, indent=2))

    lines = [
        f"## `{target_key}` — v{next_ver} ({record['timestamp']})",
        f"- **SHA-256:** `{file_hash[:16]}...` | **Note:** {record['message']}",
        f"- **Audit status:** {audit_status}",
    ]
    if not baseline_eligible:
        lines.append(
            "- **Baseline:** not advanced; the next audit is compared against "
            + (
                f"v{baseline_commit['version']}"
                if baseline_commit
                else "an approved version (none yet)"
            )
            + "."
        )
    for finding in incomplete_findings:
        lines.append(
            f"- **INCOMPLETE** ({finding['rule']}) at `{finding['location']}`: "
            f"{finding['reason']}"
        )
    if extension == ".xlsx":
        lines.append(
            f"- **Cells:** {stats['populated_cells']} | **Excel Errors:** {len(stats['errors'])}"
        )
        for warning in stats.get("formula_cache_warnings", []):
            lines.append(
                f"- ⚠️ **{warning['warning'].upper()} FORMULA CACHE** at "
                f"`{warning['location']}`: `{warning['formula']}`"
            )
    elif extension == ".pptx":
        lines.append(
            f"- **Slides:** {stats['slides']} | **Elements:** {stats['elements']}"
        )
    elif extension == ".html":
        lines.append(
            f"- **HTML elements:** {stats['elements']} | "
            f"**External references:** {stats['external_references']}"
        )
    else:
        lines.append(
            f"- **CSV rows:** {stats['rows']} | **Columns:** {stats['columns']}"
        )
    if diff_report:
        if extension == ".xlsx":
            lines.append(
                f"- **Diff vs v{baseline_commit['version']}:** {diff_report['total_changes']} changes "
                f"({len(diff_report['hardcode_overrides'])} hardcoded formula overrides, "
                f"{len(diff_report['formula_changes'])} formula edits, "
                f"{len(diff_report['formula_to_blanks'])} formulas cleared, "
                f"{len(diff_report['missing_formula_cells'])} formula cells removed)"
            )
            for ov in diff_report["hardcode_overrides"][:10]:
                lines.append(
                    f"  - ⚠️ **HARDCODE OVERRIDE** at `{ov['location']}`: `{ov['old_formula']}` -> `{ov['new_hardcoded_val']}`"
                )
            for change in diff_report.get("structural_changes", []):
                lines.append(f"  - **Layout:** {change['new_val']} at `{change['location']}`")
            for finding in diff_report.get("ranges_not_extended", []):
                lines.append(
                    f"  - **Range not extended** at `{finding['location']}`: {finding['reason']}"
                )
        elif extension == ".pptx":
            lines.append(
                f"- **Diff vs v{baseline_commit['version']}:** {diff_report['total_changes']} presentation changes"
            )
        else:
            lines.append(
                f"- **Diff vs v{baseline_commit['version']}:** {diff_report['total_changes']} "
                f"{'HTML' if extension == '.html' else 'CSV'} changes"
            )
    if rule_violations:
        lines.append(f"- **Rule violations:** {len(rule_violations)}")
        for violation in rule_violations:
            lines.append(
                f"  - ⚠️ **RULE VIOLATION** ({violation['rule']}) at "
                f"`{violation['location']}`: "
                f"{violation.get('description') or violation['expected']} "
                f"(expected: {violation.get('expected')}, actual: {violation.get('actual')})"
            )
    lines.append("\n")

    changelog_path = meta_dir / "changelog.md"
    try:
        changelog = changelog_path.read_text(encoding="utf-8")
        _atomic_write_text(changelog_path, changelog + "\n".join(lines))
    except OSError as error:
        raise CommitPublishedError(
            f"Snapshot {target_key} v{next_ver} was committed, but its changelog "
            f"could not be updated: {error}"
        ) from error

    return {"record": record, "diff": diff_report}


def snapshot_before(root: Path, target_file: Path, message: str = "") -> dict:
    """Capture a file before editing, avoiding duplicate snapshots of unchanged content."""
    root = root.expanduser().resolve()
    target_file = target_file.expanduser()
    if not target_file.is_absolute():
        target_file = root / target_file
    target_file = target_file.resolve()
    if not target_file.is_file():
        raise FileNotFoundError(f"Baseline target does not exist: {target_file}")

    target_key = artifact_key(root, target_file)
    if target_file.suffix.lower() not in {".xlsx", ".pptx", ".html", ".csv"}:
        raise ValueError("Attestory supports .xlsx, .pptx, .html, and .csv files.")

    with _workspace_lock(root / ATTESTORY_DIR):
        _init_workspace_locked(root)
        manifest_path = root / ATTESTORY_DIR / "history.json"
        history = json.loads(manifest_path.read_text(encoding="utf-8"))
        commits = commits_for_artifact(history, target_key, include_legacy=False)
        if commits and commits[-1].get("sha256") == sha256_file(target_file):
            return {"captured": False, "record": commits[-1], "diff": None}

        result = _commit_file_locked(
            root, target_file, message=message or "Pre-edit baseline"
        )
        return {"captured": True, **result}


def approve_baseline(
    root: Path,
    target_file: Path,
    *,
    version: int | None = None,
    audit_id: str | None = None,
    force: bool = False,
    note: str = "",
) -> dict:
    """Mark one recorded audit as an approved baseline for later audits.

    Defaults to the latest audit of the artifact. Approving a FAIL audit
    requires ``force=True``. The approval is recorded in ``history.json`` and
    ``changelog.md``; it does not change the signed audit manifest.
    """
    root = root.expanduser().resolve()
    key = artifact_key(root, target_file)
    with _workspace_lock(root / ATTESTORY_DIR):
        manifest_path = root / ATTESTORY_DIR / "history.json"
        if not manifest_path.exists():
            raise FileNotFoundError(
                "No .attestory/ history found. Run `attestory commit` first."
            )
        history = json.loads(manifest_path.read_text(encoding="utf-8"))
        commits = commits_for_artifact(history, key)
        if not commits:
            raise FileNotFoundError(f"No audits recorded for {key}.")
        if audit_id is not None:
            matches = [c for c in commits if c.get("audit_id") == audit_id]
        elif version is not None:
            matches = [c for c in commits if c.get("version") == version]
        else:
            matches = [commits[-1]]
        if not matches:
            selector = f"audit {audit_id}" if audit_id else f"version {version}"
            raise FileNotFoundError(f"No {selector} recorded for {key}.")
        record = matches[-1]
        status = record.get("audit_status")
        if status == "FAIL" and not force:
            raise ValueError(
                f"{key} v{record['version']} failed its audit. Re-run with --force "
                "only if a person has reviewed and accepted its findings."
            )
        approval = {
            "approved_at": datetime.now(UTC).isoformat(),
            "audit_status_at_approval": status,
            "forced": status == "FAIL",
            "note": note,
        }
        record["approved_baseline"] = approval
        _atomic_write_text(manifest_path, json.dumps(history, indent=2))

        changelog_path = root / ATTESTORY_DIR / "changelog.md"
        line = (
            f"## `{key}` — v{record['version']} approved as baseline "
            f"({approval['approved_at']})\n"
            f"- **Audit status at approval:** {status}"
            + (" (forced)" if approval["forced"] else "")
            + (f" | **Note:** {note}" if note else "")
            + "\n\n"
        )
        try:
            changelog = (
                changelog_path.read_text(encoding="utf-8")
                if changelog_path.exists()
                else "# Attestory Changelog\n\n"
            )
            _atomic_write_text(changelog_path, changelog + line)
        except OSError as error:
            raise RuntimeError(
                f"{key} v{record['version']} was approved, but its changelog "
                f"could not be updated: {error}"
            ) from error
        return record


def workspace_status(root: Path) -> list[dict]:
    """Return a latest-commit overview for each file tracked in this workspace."""
    manifest_path = root / ATTESTORY_DIR / "history.json"
    if not manifest_path.exists():
        return []

    history = json.loads(manifest_path.read_text(encoding="utf-8"))
    latest_by_file = {}
    for commit in history.get("commits", []):
        identity = commit.get("artifact_key") or f"legacy:{commit['file']}"
        latest_by_file[identity] = commit

    status = []
    for _, commit in sorted(latest_by_file.items()):
        filename = commit.get("artifact_key") or commit["file"]
        stats = commit.get("stats", {})
        violations = commit.get("rule_violations", [])
        diff_summary = commit.get("diff_summary", {})
        errors_and_violations = (
            len(stats.get("errors", []))
            + len(violations)
            + diff_summary.get("formula_to_blanks", 0)
            + diff_summary.get("missing_formula_cells", 0)
        )
        audit_status = commit.get("audit_status")
        if audit_status is None:
            audit_status = (
                "FAIL"
                if errors_and_violations
                or diff_summary.get("hardcode_overrides")
                or diff_summary.get("formula_to_blanks")
                or diff_summary.get("missing_formula_cells")
                else "INCOMPLETE"
                if (
                    filename.lower().endswith(".xlsx") and commit["version"] == 1
                )
                or commit.get("identity_ambiguous")
                or not commit.get("artifact_key")
                else "PASS"
            )
        updated = datetime.fromisoformat(commit["timestamp"]).astimezone(UTC)
        status.append(
            {
                "file": filename,
                "version": commit["version"],
                "timestamp": updated.strftime("%Y-%m-%d %H:%M:%S"),
                "sha256": commit["sha256"],
                "open_issues": errors_and_violations,
                "status": audit_status,
            }
        )
    return status
