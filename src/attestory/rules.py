import json
import math
import re
from pathlib import Path

import duckdb
import yaml


def _latest_snapshot(history: dict, filename: str) -> Path | None:
    commits = [
        commit
        for commit in history.get("commits", [])
        if commit.get("artifact_key") == filename
    ]
    if not commits and Path(filename).name == filename:
        commits = [
            commit
            for commit in history.get("commits", [])
            if not commit.get("artifact_key") and commit.get("file") == filename
        ]
    return Path(commits[-1]["snapshot"]) if commits else None


def _resolve_snapshot(root: Path, snapshot: Path | None) -> Path | None:
    if snapshot is None or snapshot.is_absolute():
        return snapshot
    return root / snapshot


_CELL_REFERENCE = re.compile(r"^\$?([A-Za-z]{1,3})\$?([1-9][0-9]*)$")


def _split_sheet(reference: str) -> tuple[str | None, str]:
    """Split "Sheet!Ref" or "'My Sheet'!Ref" into (sheet, ref)."""
    if "!" not in reference:
        return None, reference.strip()
    sheet, rest = reference.rsplit("!", 1)
    sheet = sheet.strip()
    if len(sheet) >= 2 and sheet[0] == sheet[-1] == "'":
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, rest.strip()


def normalize_cell_location(location: str) -> str | None:
    """Return "Sheet!A1" for an Excel cell reference, or None if it isn't one.

    Accepts quoted sheet names, absolute references and lowercase columns:
    "'Q4 Plan'!$b$4" -> "Q4 Plan!B4".
    """
    sheet, reference = _split_sheet(location)
    match = _CELL_REFERENCE.match(reference)
    if sheet is None or match is None:
        return None
    return f"{sheet}!{match.group(1).upper()}{match.group(2)}"


def _cell_value(snapshot: Path, location: str) -> tuple[bool, str, bool]:
    normalized = normalize_cell_location(location)
    if normalized is None:
        raise ValueError(f"Invalid Excel cell location {location!r}; expected Sheet!A1")
    sheet_name, cell_id = normalized.rsplit("!", 1)
    con = duckdb.connect(":memory:")
    # Excel sheet names are case-insensitive.
    row = con.execute(
        "SELECT val_str, is_formula FROM read_parquet(?) "
        "WHERE lower(sheet_name) = lower(?) AND cell_id = ?",
        [snapshot.as_posix(), sheet_name, cell_id],
    ).fetchone()
    con.close()
    return (row is not None, row[0] if row else "", bool(row[1]) if row else False)


def _cell_type(snapshot: Path, location: str) -> str | None:
    """The stored value type, or None for snapshots written before types were recorded."""
    normalized = normalize_cell_location(location)
    if normalized is None:
        return None
    sheet_name, cell_id = normalized.rsplit("!", 1)
    con = duckdb.connect(":memory:")
    try:
        # Matched like _cell_value: Excel sheet names are case-insensitive.
        row = con.execute(
            "SELECT val_type FROM read_parquet(?) "
            "WHERE lower(sheet_name) = lower(?) AND cell_id = ?",
            [snapshot.as_posix(), sheet_name, cell_id],
        ).fetchone()
    except duckdb.BinderException:
        return None
    finally:
        con.close()
    return row[0] if row else None


def _numeric_cell(snapshot: Path, location: str) -> tuple[bool, float | None]:
    """A cell's number, or None when it doesn't hold one.

    Text such as "412000", "NaN" or "inf" is not a number: Excel's arithmetic
    skips it, so it must not satisfy a numeric assertion.
    """
    exists, value, _ = _cell_value(snapshot, location)
    if not exists or value == "":
        return exists, None
    if _cell_type(snapshot, location) not in (None, "number"):
        return exists, None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return exists, None
    return exists, number if math.isfinite(number) else None


def _named_ranges(snapshot: Path) -> tuple[dict | None, str | None]:
    con = duckdb.connect(":memory:")
    try:
        columns = {
            row[0]
            for row in con.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)",
                [snapshot.as_posix()],
            ).fetchall()
        }
        if "named_ranges" not in columns:
            return None, "unavailable in this legacy snapshot"
        row = con.execute(
            "SELECT named_ranges FROM read_parquet(?) LIMIT 1",
            [snapshot.as_posix()],
        ).fetchone()
    finally:
        con.close()
    if row is None or not row[0]:
        return {}, None
    try:
        metadata = json.loads(row[0])
    except (TypeError, json.JSONDecodeError):
        return None, "metadata is unsupported"
    return (metadata if isinstance(metadata, dict) else None), None


def _lookup_name(metadata: dict, location: str) -> tuple[list[str], dict | None]:
    """Find a defined name the way Excel does: names are case-insensitive, and
    "Sheet!Name" refers to a name scoped to that sheet."""
    sheet, name = _split_sheet(location)
    folded = {key.casefold(): key for key in metadata}
    if sheet is not None:
        for candidate in (f"{sheet}!{name}", name):
            key = folded.get(candidate.casefold())
            if key is not None:
                return [key], metadata[key]
        return [], None
    key = folded.get(name.casefold())
    if key is not None:
        return [key], metadata[key]
    scoped = [
        original
        for folded_key, original in folded.items()
        if "!" in folded_key and folded_key.rsplit("!", 1)[1] == name.casefold()
    ]
    if len(scoped) == 1:
        return scoped, metadata[scoped[0]]
    return scoped, None


def _resolve_excel_location(snapshot: Path, location: str) -> tuple[str | None, str | None]:
    """Resolve a cell reference or a snapshot-specific defined name to one cell."""
    coordinate = normalize_cell_location(location)
    if coordinate is not None:
        return coordinate, None

    metadata, problem = _named_ranges(snapshot)
    if metadata is None:
        return None, f"Named range {location!r} is {problem}."
    matches, resolved = _lookup_name(metadata, location)
    if resolved is None:
        if len(matches) > 1:
            return None, (
                f"Named range {location!r} is defined on several sheets; "
                "qualify it as 'Sheet'!Name."
            )
        return None, f"Named range {location!r} was not found in the workbook."
    status = resolved.get("status")
    if status == "single":
        target = resolved.get("location")
        if isinstance(target, str) and "!" in target:
            return target, None
        return None, f"Named range {location!r} did not resolve to a valid cell."
    if status == "ambiguous":
        return None, (
            f"Named range {location!r} is ambiguous "
            f"(resolves to {len(resolved.get('locations', []))} cells)."
        )
    return None, f"Named range {location!r} is unsupported; use a single-cell range."


def _snapshot_knows(snapshot: Path, location: str) -> bool:
    """Whether the referenced sheet (for a cell) or defined name exists."""
    coordinate = normalize_cell_location(location)
    if coordinate is not None:
        sheet = coordinate.rsplit("!", 1)[0]
        con = duckdb.connect(":memory:")
        try:
            row = con.execute(
                "SELECT 1 FROM read_parquet(?) WHERE lower(sheet_name) = lower(?) LIMIT 1",
                [snapshot.as_posix(), sheet],
            ).fetchone()
        finally:
            con.close()
        return row is not None
    metadata, _ = _named_ranges(snapshot)
    return bool(metadata) and bool(_lookup_name(metadata, location)[0])


def _rule_targets(rule_file: object, target_key: str) -> bool:
    """Whether a rule's optional ``file`` names the artifact being audited."""
    if rule_file is None:
        return True
    rule_path = str(rule_file).replace("\\", "/").removeprefix("./")
    if rule_path == target_key:
        return True
    return "/" not in rule_path and Path(target_key).name == rule_path


def _pptx_metric(snapshot: Path, check: dict) -> tuple[bool, float | None]:
    clauses = ["slide_num = ?"]
    params: list[object] = [int(check["slide_num"])]
    if check.get("element_type"):
        clauses.append("element_type = ?")
        params.append(check["element_type"])
    selector = check.get("label") or check.get("metric")
    if selector:
        clauses.append("(label = ? OR contains(lower(val_str), lower(?)))")
        params.extend([selector, selector])
    if check.get("element_id"):
        clauses.append("element_id = ?")
        params.append(check["element_id"])
    if not selector and not check.get("element_id"):
        raise ValueError(
            "Each cross_file_checks entry requires a metric, label, or element_id selector."
        )
    con = duckdb.connect(":memory:")
    rows = con.execute(
        f"""
        SELECT numeric_val FROM read_parquet(?)
        WHERE {" AND ".join(clauses)}
        ORDER BY CASE WHEN label = ? THEN 0 ELSE 1 END
        """,
        [snapshot.as_posix(), *params, selector or ""],
    ).fetchall()
    con.close()
    values = [row[0] for row in rows if row[0] is not None]
    return (bool(values), float(values[0]) if values else None)


def _snapshot_metric(
    snapshot: Path, filename: str, selector: dict, check: dict
) -> tuple[bool, float | None]:
    extension = Path(filename).suffix.lower()
    if extension == ".xlsx":
        location = selector.get("location") or check.get("location")
        if not location:
            raise ValueError(f"Cross-file metric for {filename} requires a location.")
        resolved, resolution_error = _resolve_excel_location(snapshot, location)
        if resolution_error:
            raise ValueError(resolution_error)
        assert resolved is not None
        return _numeric_cell(snapshot, resolved)
    if extension == ".pptx":
        return _pptx_metric(snapshot, {**check, **selector})
    if extension == ".csv":
        column_name = selector.get("column_name") or selector.get("column")
        metric_type = selector.get("metric_type")
        label = selector.get("label")
        if not column_name:
            raise ValueError(f"Cross-file metric for {filename} requires column_name.")
        if metric_type is None:
            metric_type = "dataset" if column_name == "__all__" else "summary_stat"
        if label is None:
            label = "row_count" if metric_type == "dataset" else "SUM"
        con = duckdb.connect(":memory:")
        row = con.execute(
            """
            SELECT numeric_val FROM read_parquet(?)
            WHERE metric_type = ? AND column_name = ? AND label = ?
            """,
            [snapshot.as_posix(), metric_type, column_name, label],
        ).fetchone()
        con.close()
        return (row is not None and row[0] is not None, float(row[0]) if row else None)
    if extension == ".html":
        clauses = []
        params: list[object] = [snapshot.as_posix()]
        if selector.get("element_type"):
            clauses.append("element_type = ?")
            params.append(selector["element_type"])
        if selector.get("element_id"):
            clauses.append("element_id = ?")
            params.append(selector["element_id"])
        label = selector.get("label") or selector.get("metric")
        if label:
            clauses.append("(label = ? OR contains(lower(val_str), lower(?)))")
            params.extend([label, label])
        if not label and not selector.get("element_id"):
            raise ValueError(
                f"Cross-file metric for {filename} requires label or element_id."
            )
        con = duckdb.connect(":memory:")
        row = con.execute(
            f"""
            SELECT numeric_val FROM read_parquet(?)
            WHERE {" AND ".join(clauses)}
            ORDER BY CASE WHEN label = ? THEN 0 ELSE 1 END
            LIMIT 1
            """,
            [*params, label or ""],
        ).fetchone()
        con.close()
        return (row is not None and row[0] is not None, float(row[0]) if row else None)
    raise ValueError(f"Unsupported cross-file metric format: {filename}")


def _validate_metric(filename: str, selector: dict, check: dict) -> None:
    if not isinstance(filename, str):
        raise TypeError("Cross-file metric filenames must be strings.")
    if not isinstance(selector, dict):
        raise TypeError(
            f"Cross-file metric selector for {filename} must be a mapping."
        )
    extension = Path(filename).suffix.lower()
    if extension == ".xlsx":
        if not selector.get("location") and not check.get("location"):
            raise ValueError(f"Cross-file metric for {filename} requires a location.")
        return
    if extension == ".pptx":
        if not check.get("slide_num"):
            raise ValueError(f"Cross-file metric for {filename} requires slide_num.")
        if not (
            selector.get("label")
            or selector.get("metric")
            or check.get("label")
            or check.get("metric")
            or selector.get("element_id")
            or check.get("element_id")
        ):
            raise ValueError(
                f"Cross-file metric for {filename} requires label, metric, or element_id."
            )
        return
    if extension == ".csv":
        if not (selector.get("column_name") or selector.get("column")):
            raise ValueError(
                f"Cross-file metric for {filename} requires column_name."
            )
        return
    if extension == ".html":
        if not (
            selector.get("label")
            or selector.get("metric")
            or selector.get("element_id")
        ):
            raise ValueError(
                f"Cross-file metric for {filename} requires label or element_id."
            )
        return
    raise ValueError(f"Unsupported cross-file metric format: {filename}")


RULE_SECTIONS = (
    "must_be_formula",
    "assertions",
    "numeric_assertions",
    "cross_file_checks",
)


def rule_entries(root: Path) -> list[str]:
    """Canonical text of every configured check, for comparing rule sets."""
    rules_path = root / ".attestory" / "rules.yaml"
    if not rules_path.exists():
        return []
    config = yaml.safe_load(rules_path.read_text(encoding="utf-8")) or {}
    if not isinstance(config, dict):
        return []
    entries = []
    for section in RULE_SECTIONS:
        items = config.get(section) or []
        for item in items if isinstance(items, list) else [items]:
            entries.append(json.dumps({section: item}, sort_keys=True, default=str))
    return sorted(entries)


def evaluate_rules(
    root: Path,
    target_file: Path,
    curr_pq: Path,
    history: dict,
    *,
    artifact_key: str | None = None,
) -> dict[str, list[dict]]:
    """Evaluate configured formula, numeric, and cross-file assertions."""
    rules_path = root / ".attestory" / "rules.yaml"
    if not rules_path.exists():
        return {"violations": [], "incomplete_findings": [], "check_statuses": []}
    config = yaml.safe_load(rules_path.read_text(encoding="utf-8")) or {}
    violations = []
    incomplete_findings = []
    check_statuses = []
    target_is_excel = target_file.suffix.lower() == ".xlsx"
    if isinstance(config.get("guardrails"), dict):
        # Hardcoded formula overrides and new Excel errors always fail an audit;
        # these switches were never read, so say so instead of ignoring them.
        check_statuses.append({
            "check": "guardrails",
            "location": ".attestory/rules.yaml",
            "status": "unsupported",
            "required": False,
            "reason": (
                "The guardrails settings are not supported and have no effect; "
                "hardcoded formula overrides and new Excel errors always fail."
            ),
        })
    target_key = artifact_key or target_file.relative_to(root).as_posix()

    def incomplete(rule: str, location: str, reason: str) -> None:
        incomplete_findings.append(
            {"rule": rule, "location": location, "reason": reason}
        )
        check_statuses.append(
            {
                "check": rule,
                "location": location,
                "status": "skipped",
                "required": True,
                "reason": reason,
            }
        )

    prior_snapshots = [
        snapshot
        for snapshot in (
            _resolve_snapshot(root, Path(commit["snapshot"]))
            for commit in history.get("commits", [])
            if commit.get("artifact_key") == target_key and commit.get("snapshot")
        )
        if snapshot is not None and snapshot.is_file()
    ]

    other_workbooks: dict[str, Path] = {}
    for commit in history.get("commits", []):
        key = commit.get("artifact_key")
        if key and key != target_key and key.lower().endswith(".xlsx"):
            snapshot = _resolve_snapshot(root, Path(commit["snapshot"]))
            if snapshot is not None and snapshot.is_file():
                other_workbooks[key] = snapshot

    def applies(rule: str, location: str, rule_file: object) -> bool:
        """Decide whether a cell rule applies to this workbook.

        A rule with ``file`` applies only to that workbook. A rule without one
        is skipped only when the referenced sheet or defined name belongs to a
        different tracked workbook and this workbook has never had it.
        Otherwise it is checked, so a deleted sheet still fails and a typo in
        a rule is still reported.
        """
        if not _rule_targets(rule_file, target_key):
            return False
        if rule_file is not None:
            return True
        if any(
            _snapshot_knows(snapshot, location)
            for snapshot in (curr_pq, *reversed(prior_snapshots))
        ):
            return True
        owners = sorted(
            key
            for key, snapshot in other_workbooks.items()
            if _snapshot_knows(snapshot, location)
        )
        if not owners:
            return True
        check_statuses.append({
            "check": rule,
            "location": location,
            "status": "not_applicable",
            "required": False,
            "reason": (
                f"The referenced sheet or name belongs to {', '.join(owners)}; "
                "add file: to the rule to require it in this workbook."
            ),
        })
        return False

    if target_is_excel:
        for entry in config.get("must_be_formula", []):
            if isinstance(entry, dict):
                location = entry.get("location")
                rule_file = entry.get("file")
            else:
                location, rule_file = entry, None
            if not isinstance(location, str) or not location:
                incomplete(
                    "must_be_formula",
                    target_key,
                    "Each must_be_formula entry needs a location.",
                )
                continue
            if not applies("must_be_formula", location, rule_file):
                continue
            resolved, resolution_error = _resolve_excel_location(curr_pq, location)
            if resolution_error:
                incomplete(
                    "must_be_formula",
                    location,
                    resolution_error,
                )
                continue
            assert resolved is not None
            exists, value, is_formula = _cell_value(curr_pq, resolved)
            if not exists or not is_formula:
                violations.append(
                    {
                        "rule": "must_be_formula",
                        "location": location,
                        "expected": "Excel formula",
                        "actual": value if exists else "missing cell",
                        "description": f"{location} must remain a formula.",
                    }
                )
                check_statuses.append({
                    "check": "must_be_formula",
                    "location": location,
                    "status": "failed",
                    "required": True,
                    "reason": "Required formula check failed.",
                })
            else:
                check_statuses.append({
                    "check": "must_be_formula",
                    "location": location,
                    "status": "executed",
                    "required": True,
                    "reason": "",
                })

        for assertion in config.get("assertions", config.get("numeric_assertions", [])):
            location = assertion.get("location") if isinstance(assertion, dict) else None
            if not isinstance(location, str) or not location:
                incomplete(
                    "numeric_assertion",
                    target_key,
                    "Each assertion needs a location.",
                )
                continue
            if not applies("numeric_assertion", location, assertion.get("file")):
                continue
            resolved, resolution_error = _resolve_excel_location(curr_pq, location)
            if resolution_error:
                incomplete(
                    "numeric_assertion",
                    location,
                    resolution_error,
                )
                continue
            assert resolved is not None
            exists, value = _numeric_cell(curr_pq, resolved)
            expected = {
                key: assertion[key]
                for key in ("min_value", "max_value", "equals")
                if key in assertion
            }
            if exists and value is None:
                _, raw_value, is_formula = _cell_value(curr_pq, resolved)
                if is_formula and raw_value == "":
                    incomplete(
                        "numeric_assertion",
                        location,
                        "The formula has no cached result, so this assertion could not run.",
                    )
                    continue
            failed = not exists or value is None
            if value is not None:
                failed = (
                    ("min_value" in expected and value < expected["min_value"])
                    or ("max_value" in expected and value > expected["max_value"])
                    or ("equals" in expected and value != expected["equals"])
                )
            if failed:
                violations.append(
                    {
                        "rule": "numeric_assertion",
                        "location": location,
                        "expected": expected,
                        "actual": (
                            value
                            if value is not None
                            else f"not a number: {_cell_value(curr_pq, resolved)[1]!r}"
                            if exists
                            else "missing cell"
                        ),
                        "description": assertion.get("description", ""),
                    }
                )
                check_statuses.append({
                    "check": "numeric_assertion",
                    "location": location,
                    "status": "failed",
                    "required": True,
                    "reason": "Required numeric assertion failed.",
                })
            else:
                check_statuses.append({
                    "check": "numeric_assertion",
                    "location": location,
                    "status": "executed",
                    "required": True,
                    "reason": "",
                })

    for check in config.get("cross_file_checks", []):
        if not isinstance(check, dict):
            if target_is_excel:
                incomplete(
                    "cross_file_check",
                    target_key,
                    "Each cross_file_checks entry must be a mapping.",
                )
            continue
        first_file = check.get("file_a")
        second_file = check.get("file_b")
        if first_file and second_file:
            metric_a = check.get("metric_a", {})
            metric_b = check.get("metric_b", {})
            if not isinstance(metric_a, dict) or not isinstance(metric_b, dict):
                incomplete(
                    "cross_file_check",
                    f"{first_file} / {second_file}",
                    "metric_a and metric_b must be mappings.",
                )
                continue
            file_specs = (
                (first_file, metric_a),
                (second_file, metric_b),
            )
        else:
            pptx_file = check.get("pptx_file") or check.get("presentation")
            xlsx_file = check.get("xlsx_file") or check.get("workbook")
            if not pptx_file or not xlsx_file:
                if target_is_excel:
                    incomplete(
                        "cross_file_check",
                        target_key,
                        "Each cross_file_checks entry requires file_a/file_b or "
                        "pptx_file/xlsx_file.",
                    )
                continue
            file_specs = (
                (pptx_file, {**check, "slide_num": check.get("slide_num")}),
                (xlsx_file, {"location": check.get("location")}),
            )
        if not all(isinstance(filename, str) for filename, _ in file_specs):
            incomplete(
                "cross_file_check",
                target_key,
                "Cross-file metric filenames must be strings.",
            )
            continue
        if target_key not in {file_specs[0][0], file_specs[1][0]}:
            continue

        try:
            for filename, selector in file_specs:
                _validate_metric(filename, selector, {**check, **selector})
        except (TypeError, ValueError) as error:
            incomplete(
                "cross_file_check",
                f"{file_specs[0][0]} / {file_specs[1][0]}",
                str(error),
            )
            continue

        snapshots = []
        missing_snapshots = []
        for filename, selector in file_specs:
            if filename == target_key:
                snapshots.append(curr_pq)
            else:
                snapshot = _resolve_snapshot(root, _latest_snapshot(history, filename))
                snapshots.append(snapshot)
                if snapshot is None:
                    missing_snapshots.append(filename)
        if missing_snapshots:
            for filename in missing_snapshots:
                incomplete(
                    "cross_file_check",
                    f"{file_specs[0][0]} / {file_specs[1][0]}",
                    f"Missing baseline snapshot for {filename}.",
                )
            continue
        try:
            first_exists, first_value = _snapshot_metric(
                snapshots[0], file_specs[0][0], file_specs[0][1], check
            )
            second_exists, second_value = _snapshot_metric(
                snapshots[1], file_specs[1][0], file_specs[1][1], check
            )
        except (TypeError, ValueError) as error:
            incomplete(
                "cross_file_check",
                f"{file_specs[0][0]} / {file_specs[1][0]}",
                str(error),
            )
            continue

        unavailable_formula = None
        for index, (filename, selector) in enumerate(file_specs):
            exists, value = (
                (first_exists, first_value)
                if index == 0
                else (second_exists, second_value)
            )
            if exists and value is None and Path(filename).suffix.lower() == ".xlsx":
                location = selector.get("location") or check.get("location")
                cell_exists, raw_value, is_formula = _cell_value(
                    snapshots[index], location
                )
                if cell_exists and is_formula and raw_value == "":
                    unavailable_formula = (filename, location)
                    break
        if unavailable_formula:
            filename, location = unavailable_formula
            incomplete(
                "cross_file_check",
                f"{filename}:{location}",
                "The formula has no cached result, so this check could not run.",
            )
            continue

        try:
            tolerance = float(check.get("tolerance", 0.01))
        except (TypeError, ValueError) as error:
            incomplete(
                "cross_file_check",
                f"{file_specs[0][0]} / {file_specs[1][0]}",
                f"Invalid cross-file check tolerance: {error}",
            )
            continue
        if tolerance < 0:
            incomplete(
                "cross_file_check",
                f"{file_specs[0][0]} / {file_specs[1][0]}",
                "Cross-file check tolerance cannot be negative.",
            )
            continue
        if (
            not first_exists
            or not second_exists
            or first_value is None
            or second_value is None
            or abs(first_value - second_value) > tolerance
        ):
            location = f"{file_specs[0][0]} / {file_specs[1][0]}"
            violations.append(
                {
                    "rule": "cross_file_check",
                    "location": location,
                    "expected": second_value,
                    "actual": first_value,
                    "tolerance": tolerance,
                    "description": check.get("description", ""),
                }
            )
            check_statuses.append({
                "check": "cross_file_check",
                "location": f"{file_specs[0][0]} / {file_specs[1][0]}",
                "status": "failed",
                "required": True,
                "reason": "Required cross-file check failed.",
            })
        else:
            check_statuses.append({
                "check": "cross_file_check",
                "location": f"{file_specs[0][0]} / {file_specs[1][0]}",
                "status": "executed",
                "required": True,
                "reason": "",
            })
    return {
        "violations": violations,
        "incomplete_findings": incomplete_findings,
        "check_statuses": check_statuses,
    }
