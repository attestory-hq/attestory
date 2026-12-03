import datetime
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula

from attestory.core.evaluate import calculate_missing
from attestory.core.formulas import added_constants  # noqa: F401  (re-exported)
from attestory.core.workbook import WorkbookReadError, WorkbookSnapshot, read_workbook

# Parquet metadata key holding attestory.core's snapshot of the workbook.
CORE_SNAPSHOT_KEY = b"attestory.core.snapshot"


def core_snapshot(parquet_path: Path) -> WorkbookSnapshot | None:
    """The core snapshot stored in an Excel snapshot, or None for older ones."""
    metadata = pq.read_schema(parquet_path).metadata or {}
    raw = metadata.get(CORE_SNAPSHOT_KEY)
    if raw is None:
        return None
    return WorkbookSnapshot.from_dict(json.loads(raw))

EXCEL_ERRORS = {
    "#NULL!",
    "#DIV/0!",
    "#VALUE!",
    "#REF!",
    "#NAME?",
    "#NUM!",
    "#N/A",
    "#GETTING_DATA",
    "#SPILL!",
    "#CALC!",
    "#FIELD!",
    "#DATA!",
    "#BLOCKED!",
    "#UNKNOWN!",
    "#CONNECT!",
    "#BUSY!",
}

# An external reference names another workbook in brackets before a sheet or
# defined name and a "!": [1]Sheet1!A1, '[Book.xlsx]Q4 Plan'!B4, [1]!Rate.
# Sheet names cannot contain brackets, so structured references such as
# Table1[Amount] or Table1[[#This Row],[Amount]] never match.
_EXTERNAL_REFERENCE = re.compile(r"\[[^\[\]]+\][^!\[\]]*!")


def formula_text(raw: object) -> str | None:
    """Return the formula text of an openpyxl cell value, or None.

    openpyxl returns ordinary formulas as strings, array (CSE) formulas as
    ArrayFormula objects and what-if data tables as DataTableFormula objects.
    """
    if isinstance(raw, str):
        return raw if raw.startswith("=") else None
    if isinstance(raw, ArrayFormula):
        text = raw.text or ""
        return text if text.startswith("=") else f"={text}"
    if isinstance(raw, DataTableFormula):
        inputs = ",".join(value for value in (raw.r1, raw.r2) if value)
        return f"=TABLE({inputs})"
    return None


def _formula_kind(raw: object) -> str:
    if isinstance(raw, ArrayFormula):
        return "array"
    if isinstance(raw, DataTableFormula):
        return "data_table"
    return "normal"


def has_external_reference(formula: str) -> bool:
    """Return whether a formula refers to another workbook."""
    try:
        operands = [
            token.value
            for token in Tokenizer(formula).items
            if token.type == "OPERAND" and token.subtype == "RANGE"
        ]
    except TokenizerError:
        operands = [formula]
    return any(_EXTERNAL_REFERENCE.search(operand) for operand in operands)


def _worksheets(workbook) -> list[tuple[str, object]]:
    """Return (name, worksheet) pairs, skipping chartsheets.

    Read-only worksheets trust the <dimension> tag written by the producing
    application, which can be wrong (for example "A1" on a populated sheet).
    Resetting it makes openpyxl read every stored row and column.
    """
    sheets = []
    for sheet_name in workbook.sheetnames:
        worksheet = workbook[sheet_name]
        if not hasattr(worksheet, "iter_rows"):
            continue
        if hasattr(worksheet, "reset_dimensions"):
            worksheet.reset_dimensions()
        sheets.append((sheet_name, worksheet))
    return sheets


# LibreOffice keeps the cached results stored in an Excel file by default and
# recalculates only cells without one, so stale caches survive conversion.
# Setting the load-time recalculation mode to 0 ("always") in the temporary
# profile forces a full recalculation.
_ALWAYS_RECALCULATE_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" \
xmlns:xs="http://www.w3.org/2001/XMLSchema" \
xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Calc/Formula/Load">\
<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load">\
<prop oor:name="ODFRecalcMode" oor:op="fuse"><value>0</value></prop></item>
</oor:items>
"""


def _write_recalculation_profile(profile_dir: Path) -> None:
    user_dir = profile_dir / "user"
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "registrymodifications.xcu").write_text(
        _ALWAYS_RECALCULATE_PROFILE, encoding="utf-8"
    )


def _formula_rows(worksheet):
    """Formula-view rows, with plain text replaced by None.

    openpyxl returns a formula and text that starts with "=" (such as
    "=D13/D2-1" typed as text) as the same string; only the cell's data type
    tells them apart. Text values come from the value view instead.
    """
    for row in worksheet.iter_rows():
        yield tuple(
            None
            if isinstance(cell.value, str) and getattr(cell, "data_type", None) != "f"
            else cell.value
            for cell in row
        )


def _formula_cache_values(xlsx_path: Path) -> dict[str, tuple[str, object]]:
    wb_formulas = openpyxl.load_workbook(xlsx_path, data_only=False, read_only=True)
    wb_values = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    value_sheets = dict(_worksheets(wb_values))
    formulas = {}
    for sheet_name, ws_formulas in _worksheets(wb_formulas):
        ws_values = value_sheets[sheet_name]
        for row_idx, (formula_row, value_row) in enumerate(
            zip(
                _formula_rows(ws_formulas),
                ws_values.iter_rows(values_only=True),
            ),
            start=1,
        ):
            for col_idx, (formula, value) in enumerate(
                zip(formula_row, value_row), start=1
            ):
                text = formula_text(formula)
                if text is not None:
                    cell = openpyxl.utils.get_column_letter(col_idx) + str(row_idx)
                    formulas[f"{sheet_name}!{cell}"] = (text, value)
    wb_formulas.close()
    wb_values.close()
    return formulas


def _stored_cell_ids(xlsx_path: Path) -> dict[str, set[str]]:
    """Return worksheet cell references physically stored in the workbook XML."""
    main_ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    document_rel_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    package_rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with ZipFile(xlsx_path) as workbook:
        workbook_xml = ET.fromstring(workbook.read("xl/workbook.xml"))
        relationships_xml = ET.fromstring(
            workbook.read("xl/_rels/workbook.xml.rels")
        )
        relationship_targets = {
            relationship.attrib["Id"]: relationship.attrib["Target"]
            for relationship in relationships_xml.findall(f"{package_rel_ns}Relationship")
        }
        cells_by_sheet = {}
        for sheet in workbook_xml.findall(f".//{main_ns}sheet"):
            target = relationship_targets[sheet.attrib[f"{document_rel_ns}id"]]
            worksheet_path = (
                target.lstrip("/")
                if target.startswith("/")
                else posixpath.normpath(posixpath.join("xl", target))
            )
            cell_ids = set()
            with workbook.open(worksheet_path) as worksheet_xml:
                for _, element in ET.iterparse(worksheet_xml, events=("end",)):
                    if element.tag == f"{main_ns}c":
                        cell_ids.add(element.attrib["r"])
                        element.clear()
                    elif element.tag == f"{main_ns}row":
                        element.clear()
            cells_by_sheet[sheet.attrib["name"]] = cell_ids
    return cells_by_sheet


def recalculate_xlsx(xlsx_path: Path) -> list[dict]:
    """Recalculate a working copy and return formula cache changes."""
    return recalculate_xlsx_with_metadata(xlsx_path)["changed_cached_values"]


def recalculate_xlsx_with_metadata(xlsx_path: Path) -> dict:
    """Recalculate a temporary copy and return success/failure provenance."""
    soffice = shutil.which("soffice")
    if soffice is None:
        raise RuntimeError(
            "LibreOffice (soffice) is required for --recalculate. "
            "Install LibreOffice or omit the option."
        )

    submitted_sha256 = hashlib.sha256(xlsx_path.read_bytes()).hexdigest()
    before = _formula_cache_values(xlsx_path)
    engine_version = "unknown"
    try:
        version_result = subprocess.run(
            [soffice, "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        engine_version = (version_result.stdout or version_result.stderr).strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        engine_version = "unknown"

    with tempfile.TemporaryDirectory(
        prefix=".attestory-recalc-", dir=xlsx_path.parent
    ) as temp_dir:
        working_copy = Path(temp_dir) / xlsx_path.name
        shutil.copy2(xlsx_path, working_copy)
        output_dir = Path(temp_dir) / "output"
        profile_dir = Path(temp_dir) / "profile"
        output_dir.mkdir()
        profile_dir.mkdir()
        _write_recalculation_profile(profile_dir)
        try:
            result = subprocess.run(
                [
                    soffice,
                    f"-env:UserInstallation={profile_dir.as_uri()}",
                    "--headless",
                    "--convert-to",
                    "xlsx",
                    "--outdir",
                    str(output_dir),
                    str(working_copy),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "failed",
                "submitted_sha256": submitted_sha256,
                "recalculated_sha256": None,
                "calculation_engine": "LibreOffice",
                "calculation_engine_version": engine_version,
                "changed_cached_values": [],
                "unsupported_formulas": [],
                "audit_artifact": "submitted_workbook",
                "audit_artifact_sha256": submitted_sha256,
                "error": "LibreOffice recalculation timed out after 120 seconds.",
            }

        recalculated = output_dir / working_copy.name
        if result.returncode != 0 or not recalculated.is_file():
            detail = (result.stderr or result.stdout).strip()
            message = "LibreOffice failed to recalculate the workbook."
            if detail:
                message += f" {detail}"
            return {
                "status": "failed",
                "submitted_sha256": submitted_sha256,
                "recalculated_sha256": None,
                "calculation_engine": "LibreOffice",
                "calculation_engine_version": engine_version,
                "changed_cached_values": [],
                "unsupported_formulas": [],
                "audit_artifact": "submitted_workbook",
                "audit_artifact_sha256": submitted_sha256,
                "error": message,
            }

        after = _formula_cache_values(recalculated)
        warnings = []
        unsupported = []
        for location, (formula, previous_value) in before.items():
            current = after.get(location)
            if current is None or formula != current[0]:
                continue
            recalculated_value = current[1]
            if previous_value == recalculated_value:
                continue
            if recalculated_value == "#NAME?":
                # LibreOffice does not know a function that the workbook
                # uses (for example XLOOKUP before LibreOffice 24.8). That
                # is a limit of the engine, not an error in the workbook.
                unsupported.append(
                    {
                        "location": location,
                        "formula": formula,
                        "previous_value": previous_value,
                        "reason": (
                            "LibreOffice could not evaluate this formula (#NAME?); "
                            "it may use a function this LibreOffice version "
                            "does not support."
                        ),
                    }
                )
                continue
            warnings.append(
                {
                    "location": location,
                    "formula": formula,
                    "warning": "uncached" if previous_value is None else "stale",
                    "previous_value": previous_value,
                    "recalculated_value": recalculated_value,
                }
            )
        recalculated_sha256 = hashlib.sha256(recalculated.read_bytes()).hexdigest()
        descriptor, persisted_copy = tempfile.mkstemp(
            prefix=".attestory-recalculated-", suffix=".xlsx"
        )
        os.close(descriptor)
        persisted_copy = Path(persisted_copy)
        shutil.copy2(recalculated, persisted_copy)
        return {
            "status": "success",
            "submitted_sha256": submitted_sha256,
            "recalculated_sha256": recalculated_sha256,
            "calculation_engine": "LibreOffice",
            "calculation_engine_version": engine_version,
            "changed_cached_values": warnings,
            "unsupported_formulas": unsupported,
            "audit_artifact": "recalculated_working_copy",
            "audit_artifact_sha256": recalculated_sha256,
            "audit_path": persisted_copy,
            "error": None,
        }


def normalize_formula(formula: str | None) -> str | None:
    """Normalize formula tokens without changing quoted literals or intersections."""
    if not formula or not isinstance(formula, str) or not formula.startswith("="):
        return None
    try:
        tokens = Tokenizer(formula).items
    except TokenizerError:
        return formula

    normalized = []
    for index, token in enumerate(tokens):
        if token.type == "WHITE-SPACE":
            previous = next(
                (item for item in reversed(tokens[:index]) if item.type != "WHITE-SPACE"),
                None,
            )
            following = next(
                (
                    item
                    for item in tokens[index + 1 :]
                    if item.type != "WHITE-SPACE"
                ),
                None,
            )
            if (
                previous
                and following
                and (
                    previous.type == "PAREN" and previous.subtype == "CLOSE"
                    or previous.type == "OPERAND"
                    and previous.subtype == "RANGE"
                )
                and (
                    following.type == "PAREN" and following.subtype == "OPEN"
                    or following.type == "OPERAND"
                    and following.subtype == "RANGE"
                )
            ):
                normalized.append(" ")
            continue
        if token.type == "OPERAND" and token.subtype == "TEXT":
            normalized.append(token.value)
        else:
            normalized.append(token.value.upper())
    return "".join(normalized)


def value_type(value: object) -> str:
    """Excel-level type of a cell value as openpyxl returns it."""
    if value is None:
        return "empty"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time, datetime.timedelta)):
        return "date"
    if isinstance(value, str) and value in EXCEL_ERRORS:
        return "error"
    return "text"


def _describe_defined_name(defined_name) -> dict:
    """Resolve a defined name to one cell, several cells, or unsupported."""
    try:
        cells = []
        for sheet_name, ref in defined_name.destinations:
            min_col, min_row, max_col, max_row = openpyxl.utils.range_boundaries(ref)
            for row in range(min_row, max_row + 1):
                for col in range(min_col, max_col + 1):
                    cell_id = openpyxl.utils.get_column_letter(col) + str(row)
                    cells.append(f"{sheet_name}!{cell_id}")
    except (AttributeError, TypeError, ValueError):
        return {"status": "unsupported"}
    if len(cells) == 1:
        return {"status": "single", "location": cells[0]}
    if len(cells) > 1:
        return {"status": "ambiguous", "locations": sorted(set(cells))}
    return {"status": "unsupported"}


def _describe_name(label: str, defined_name, external_references: list[dict]) -> dict:
    """Describe a defined name, recording it when it points to another workbook."""
    attr_text = getattr(defined_name, "attr_text", "") or ""
    if _EXTERNAL_REFERENCE.search(attr_text):
        external_references.append(
            {
                "location": f"name:{label}",
                "formula": attr_text,
                "reason": "Defined name refers to an external workbook.",
            }
        )
        return {"status": "unsupported"}
    return _describe_defined_name(defined_name)


def extract_xlsx_to_parquet(xlsx_path: Path, parquet_out: Path) -> dict:
    """Parse an .xlsx workbook in read-only mode and write a Zstandard-compressed Parquet fingerprint."""
    wb_formulas = openpyxl.load_workbook(xlsx_path, data_only=False, read_only=True)
    wb_values = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)

    rows = []
    errors = []
    formula_cache_warnings = []
    unresolved_external_references = []
    worksheets = _worksheets(wb_formulas)
    value_sheets = dict(_worksheets(wb_values))
    sheet_names = [sheet_name for sheet_name, _ in worksheets]
    stored_cells = _stored_cell_ids(xlsx_path)

    # Workbook-scoped names are keyed by name; names scoped to one worksheet
    # are keyed "Sheet!Name", the way Excel qualifies them.
    named_ranges: dict[str, dict] = {}
    for name, defined_name in wb_formulas.defined_names.items():
        named_ranges[name] = _describe_name(
            name, defined_name, unresolved_external_references
        )
    for sheet_name in sheet_names:
        sheet_names_scope = getattr(wb_formulas[sheet_name], "defined_names", {}) or {}
        for name, defined_name in sheet_names_scope.items():
            qualified = f"{sheet_name}!{name}"
            named_ranges[qualified] = _describe_name(
                qualified, defined_name, unresolved_external_references
            )

    named_ranges_json = json.dumps(named_ranges, sort_keys=True)

    for sheet_name, ws_f in worksheets:
        ws_v = value_sheets[sheet_name]

        for r_idx, (row_f, row_v) in enumerate(
            zip(_formula_rows(ws_f), ws_v.iter_rows(values_only=True)),
            start=1,
        ):
            for c_idx, (raw_f, raw_v) in enumerate(zip(row_f, row_v), start=1):
                col_letter = openpyxl.utils.get_column_letter(c_idx)
                cell_id = f"{col_letter}{r_idx}"
                if (
                    raw_f is None
                    and raw_v is None
                    and cell_id not in stored_cells.get(sheet_name, set())
                ):
                    continue

                text = formula_text(raw_f)
                is_formula = text is not None
                formula_str = text or ""
                norm_formula = normalize_formula(text) or ""
                kind = _formula_kind(raw_f)
                if norm_formula and kind != "normal":
                    # Keep array and data-table formulas distinct from an
                    # ordinary formula with the same text.
                    norm_formula = f"{{{norm_formula}}}"
                val_str = "" if raw_v is None else str(raw_v)

                if is_formula and has_external_reference(formula_str):
                    unresolved_external_references.append(
                        {
                            "location": f"{sheet_name}!{cell_id}",
                            "formula": formula_str,
                            "reason": "Formula contains an external workbook reference.",
                        }
                    )

                if is_formula and raw_v is None:
                    formula_cache_warnings.append(
                        {
                            "location": f"{sheet_name}!{cell_id}",
                            "formula": formula_str,
                            "warning": "uncached",
                        }
                    )

                if val_str in EXCEL_ERRORS:
                    errors.append(
                        {
                            "location": f"{sheet_name}!{cell_id}",
                            "error": val_str,
                            "formula": formula_str,
                        }
                    )

                rows.append(
                    {
                        "sheet_name": sheet_name,
                        "cell_id": cell_id,
                        "is_formula": is_formula,
                        "formula": formula_str,
                        "norm_formula": norm_formula,
                        "val_str": val_str,
                        "val_type": value_type(raw_v),
                        "named_ranges": named_ranges_json,
                    }
                )

    if not rows:
        rows.append(
            {
                "sheet_name": "",
                "cell_id": "",
                "is_formula": False,
                "formula": "",
                "norm_formula": "",
                "val_str": "",
                "val_type": "empty",
                "named_ranges": named_ranges_json,
            }
        )

    wb_formulas.close()
    wb_values.close()

    schema = pa.schema(
        [
            ("sheet_name", pa.string()),
            ("cell_id", pa.string()),
            ("is_formula", pa.bool_()),
            ("formula", pa.string()),
            ("norm_formula", pa.string()),
            ("val_str", pa.string()),
            ("val_type", pa.string()),
            ("named_ranges", pa.string()),
        ]
    )
    # The core's snapshot travels inside the Parquet file, so it's covered by
    # the snapshot hash that audits record and sign. It keeps the file as
    # saved; the results filled in below are recorded beside it.
    try:
        core = read_workbook(xlsx_path)
    except WorkbookReadError:
        core = None
    core_data = core.to_dict() if core is not None else None
    calculated_results = []
    if core is not None:
        # Files saved by scripts carry no formula results. Fill in the ones
        # that can be calculated, so values, rules and comparisons can use them.
        filled, locations = calculate_missing(core)
        values = {location: filled.cells[location].value for location in locations}
        for row in rows:
            location = f"{row['sheet_name']}!{row['cell_id']}"
            if location in values:
                row["val_str"] = str(values[location])
                row["val_type"] = "number"
        formula_cache_warnings = [
            warning
            for warning in formula_cache_warnings
            if warning["location"] not in values
        ]
        calculated_results = [
            {
                "location": location,
                "formula": filled.cells[location].formula,
                "value": values[location],
            }
            for location in locations
        ]
    if core_data is not None:
        schema = schema.with_metadata(
            {CORE_SNAPSHOT_KEY: json.dumps(core_data, sort_keys=True).encode("utf-8")}
        )
    table = pa.Table.from_pylist(rows, schema=schema)
    pq.write_table(table, parquet_out, compression="zstd")

    return {
        "sheets": len(sheet_names),
        "populated_cells": len(rows),
        "errors": errors,
        "formula_cache_warnings": formula_cache_warnings,
        "calculated_results": calculated_results,
        "external_references": len(unresolved_external_references),
        "unresolved_external_references": unresolved_external_references,
    }

