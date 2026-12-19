"""Read an .xlsx workbook into a plain, JSON-serializable snapshot.

Uses only openpyxl and the standard library, so it can run in the CLI, the
Python API and a browser alike.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import posixpath
import re
import warnings
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import BinaryIO

import openpyxl
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils import range_boundaries
from openpyxl.utils.cell import column_index_from_string, coordinate_from_string
from openpyxl.utils.datetime import CALENDAR_MAC_1904
from openpyxl.utils.exceptions import CellCoordinatesException
from openpyxl.xml.functions import fromstring

from attestory.core.formulas import (
    EXTERNAL_REFERENCE,
    formula_kind,
    formula_text,
    has_external_reference,
    link_name,
    name_links,
    normalize_formula,
)
from attestory.core.locations import describe_boxes

SNAPSHOT_FORMAT = "attestory.workbook/2"


# Package parts that hold content this snapshot does not inspect.
_UNINSPECTED_PARTS = {
    "xl/externalLinks/": "links to other workbooks",
    "xl/pivotTables/": "pivot tables",
    "xl/vbaProject.bin": "macros (VBA)",
    "xl/connections.xml": "data connections or queries",
}


class WorkbookReadError(ValueError):
    """The file could not be read as an .xlsx workbook."""


@dataclass(frozen=True)
class Cell:
    """One stored cell.

    ``value_type`` is one of number, text, bool, date, error or empty. For a
    formula cell, ``value`` is the result Excel last saved (its cache); an
    ``empty`` value there means the formula has not been calculated.
    """

    formula: str | None
    formula_kind: str | None
    normalized_formula: str | None
    value: object
    value_type: str

    @property
    def is_formula(self) -> bool:
        return self.formula is not None

    @property
    def uncalculated(self) -> bool:
        return self.is_formula and self.value_type == "empty"


@dataclass
class WorkbookSnapshot:
    sha256: str
    sheets: list[str]
    cells: dict[str, Cell]
    defined_names: dict[str, dict] = field(default_factory=dict)
    external_references: list[str] = field(default_factory=list)
    uninspected: list[str] = field(default_factory=list)
    # Excel's "Enable iterative calculation": circular references are meant.
    iterative_calculation: bool = False
    # The 1904 date system (Excel for Mac's old default): a date-formatted
    # number N is N days after 1904-01-01 rather than 1899-12-30.
    date1904: bool = False
    format: str = SNAPSHOT_FORMAT

    def to_dict(self) -> dict:
        return {
            "format": self.format,
            "sha256": self.sha256,
            "sheets": self.sheets,
            "cells": {key: asdict(cell) for key, cell in self.cells.items()},
            "defined_names": self.defined_names,
            "external_references": self.external_references,
            "uninspected": self.uninspected,
            "iterative_calculation": self.iterative_calculation,
            "date1904": self.date1904,
        }

    @classmethod
    def from_dict(cls, data: dict) -> WorkbookSnapshot:
        if data.get("format") != SNAPSHOT_FORMAT:
            raise ValueError(f"Unsupported snapshot format: {data.get('format')!r}")
        return cls(
            sha256=data["sha256"],
            sheets=list(data["sheets"]),
            cells={key: Cell(**cell) for key, cell in data["cells"].items()},
            defined_names=dict(data.get("defined_names", {})),
            external_references=list(data.get("external_references", [])),
            uninspected=list(data.get("uninspected", [])),
            iterative_calculation=bool(data.get("iterative_calculation", False)),
            date1904=bool(data.get("date1904", False)),
        )


def _value(cell) -> tuple[object, str]:
    raw = cell.value
    if raw is None:
        return None, "empty"
    # Only the stored type makes an error: text that reads "#REF!", typed in
    # or returned by a formula, is text.
    if getattr(cell, "data_type", None) == "e":
        return str(raw), "error"
    if isinstance(raw, bool):
        return raw, "bool"
    if isinstance(raw, int | float):
        return raw, "number"
    if isinstance(raw, dt.datetime | dt.date | dt.time):
        return raw.isoformat(), "date"
    return str(raw), "text"


def _worksheets(workbook) -> dict[str, object]:
    """Worksheets by name, skipping chartsheets.

    Read-only worksheets trust the <dimension> tag written by the producing
    application, which can be wrong (for example "A1" on a populated sheet).
    Resetting it makes openpyxl read every stored row and column.
    """
    sheets = {}
    for name in workbook.sheetnames:
        sheet = workbook[name]
        if not hasattr(sheet, "iter_rows"):
            continue
        if hasattr(sheet, "reset_dimensions"):
            sheet.reset_dimensions()
        sheets[name] = sheet
    return sheets


def _external_links(data: bytes) -> dict[str, str]:
    """Each external link's number ([1], [2]...) -> the workbook it points to:
    the target of the first relationship of each link part, in the order of
    <externalReferences>, as openpyxl numbers them, without reading the parts
    (whose cached values some apps write as invalid XML)."""
    links: dict[str, str] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            book = next(
                (_resolve("", target, mode) for _, kind, target, mode in _relations(package, "_rels/.rels")
                 if kind.endswith("/officeDocument")),
                "xl/workbook.xml",
            )
            folder, _, name = book.rpartition("/")
            parts = {
                rel_id: _resolve(folder, target, mode)
                for rel_id, _, target, mode in _relations(package, f"{folder}/_rels/{name}.rels")
            }
            references = fromstring(package.read(book)).find(f"{{{_MAIN}}}externalReferences")
            for index, reference in enumerate([] if references is None else references, start=1):
                part = parts.get(reference.get(f"{{{_REL}}}id"))
                if part is None:
                    continue
                link_folder, _, link_part = part.rpartition("/")
                rels = _relations(package, f"{link_folder}/_rels/{link_part}.rels")
                if rels and rels[0][2]:
                    links[str(index)] = link_name(rels[0][2])
    except (KeyError, ValueError, SyntaxError, zipfile.BadZipFile):
        pass
    return links


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def _relations(package, path: str) -> list[tuple[str, str, str, str | None]]:
    """(id, type, target as written, target mode) of each relationship in a .rels part."""
    try:
        root = fromstring(package.read(path))
    except KeyError:
        return []
    return [
        (rel.get("Id"), rel.get("Type") or "", rel.get("Target") or "", rel.get("TargetMode"))
        for rel in root.findall(f"{{{_PKG}}}Relationship")
    ]


def _resolve(folder: str, target: str, mode: str | None) -> str:
    """A relationship's target as a path in the package."""
    if mode == "External":
        return target
    if target.startswith("/"):
        return target[1:]
    return posixpath.normpath(posixpath.join(folder, target))


def _describe_name(defined_name, links: dict[str, str] | None = None) -> dict:
    text = getattr(defined_name, "attr_text", "") or ""
    if EXTERNAL_REFERENCE.search(text):
        return {"status": "external", "refers_to": name_links(text, links or {})}
    try:
        boxes = []
        for sheet, ref in defined_name.destinations:
            min_col, min_row, max_col, max_row = range_boundaries(ref)
            if None in (min_col, min_row, max_col, max_row):
                raise ValueError(ref)  # whole rows or columns
            boxes.append((sheet, min_col, min_row, max_col, max_row))
    except (AttributeError, TypeError, ValueError, TokenizerError):
        # TokenizerError: text another app garbled, such as ROWS(#NAME!CANADA).
        return {"status": "unsupported", "refers_to": text}
    if not boxes:
        return {"status": "unsupported", "refers_to": text}
    return describe_boxes(boxes)


def _read_bytes(source: str | Path | bytes | BinaryIO) -> bytes:
    if isinstance(source, str | Path):
        return Path(source).read_bytes()
    if isinstance(source, bytes | bytearray | memoryview):
        return bytes(source)
    return source.read()


def read_workbook(source: str | Path | bytes | BinaryIO) -> WorkbookSnapshot:
    """Read a workbook from a path, bytes or a binary file object."""
    data = _read_bytes(source)
    try:
        return _read(data, data)
    except ValueError as error:
        # openpyxl checks the autofilter of each sheet as it reads the rows
        # and rejects some Excel accepts, such as one on whole rows (3:1068),
        # failing the whole workbook. Filters change no cell or formula: read
        # once more without them.
        unfiltered = _without_filters(data)
        if unfiltered is None:
            raise
        try:
            return _read(unfiltered, data)
        except ValueError:
            raise error from None


# An autofilter and its sort state, written <autoFilter .../> or with filter
# columns inside, with or without a namespace prefix.
_FILTERS = re.compile(
    rb"<(?:\w+:)?(autoFilter|sortState)\b[^>]*?/>|<((?:\w+:)?)(autoFilter|sortState)\b[^>]*>.*?</\2\3>",
    re.DOTALL,
)


def _without_filters(data: bytes) -> bytes | None:
    """The package with every sheet's autofilter and sort state removed, or
    None if it has none (or isn't a zip package)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            parts = [(info, package.read(info)) for info in package.infolist()]
    except (zipfile.BadZipFile, OSError):
        return None
    out, changed = io.BytesIO(), False
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        for info, content in parts:
            if info.filename.startswith("xl/worksheets/") and info.filename.endswith(".xml"):
                content, count = _FILTERS.subn(b"", content)
                changed = changed or count > 0
            package.writestr(info, content)
    return out.getvalue() if changed else None


def _read(data: bytes, original: bytes) -> WorkbookSnapshot:
    """The snapshot of ``data``; its sha256 is that of ``original``, the file as given.

    openpyxl warns about parts it skips that attestory doesn't use (a header
    or footer it can't parse, a print area it can't set), on stderr, in
    about one real workbook in ten: noise in a report, so it's silenced."""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        return _read_workbook(data, original)


def _read_workbook(data: bytes, original: bytes) -> WorkbookSnapshot:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            names = package.namelist()
        # keep_links=False: openpyxl would parse each link part's cached
        # values, which some apps write as invalid XML, and fail the whole
        # workbook. The links' targets are read from their relationships.
        formulas = openpyxl.load_workbook(io.BytesIO(data), read_only=True, keep_links=False)
        values = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=True, keep_links=False
        )
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as error:
        raise WorkbookReadError(f"Not a readable .xlsx workbook: {error}") from error

    try:
        formula_sheets = _worksheets(formulas)
        links = _external_links(data)
        value_sheets = _worksheets(values)
        cells: dict[str, Cell] = {}
        external: set[str] = set()
        for name, sheet in formula_sheets.items():
            cached = {
                cell.coordinate: cell
                for row in value_sheets[name].iter_rows()
                for cell in row
                # A formula's empty text result is None of type "str": keep it.
                if getattr(cell, "value", None) is not None
                or getattr(cell, "data_type", None) == "str"
            }
            for row in sheet.iter_rows():
                for cell in row:
                    raw = getattr(cell, "value", None)
                    if raw is None:
                        continue
                    text = formula_text(raw, getattr(cell, "data_type", None))
                    value_cell = cached.get(cell.coordinate)
                    if text is not None:
                        value, value_type = (
                            _value(value_cell) if value_cell else (None, "empty")
                        )
                        if value is None and getattr(value_cell, "data_type", None) == "str":
                            # <c t="str"><f>..</f><v></v></c>: the formula's saved
                            # result is empty text (=IF(A1="","",...)), not missing.
                            value, value_type = "", "text"
                        kind = formula_kind(raw)
                        normalized = name_links(normalize_formula(text), links)
                        if kind != "normal" and normalized:
                            normalized = f"{{{normalized}}}"
                        if has_external_reference(text):
                            external.add(f"{name}!{cell.coordinate}")
                    else:
                        value, value_type = _value(cell)
                        kind = normalized = None
                    cells[f"{name}!{cell.coordinate}"] = Cell(
                        formula=text,
                        formula_kind=kind,
                        normalized_formula=normalized,
                        value=value,
                        value_type=value_type,
                    )

        defined_names = {
            name: _describe_name(item, links) for name, item in formulas.defined_names.items()
        }
        for sheet_name, sheet in formula_sheets.items():
            for name, item in (getattr(sheet, "defined_names", {}) or {}).items():
                defined_names[f"{sheet_name}!{name}"] = _describe_name(item, links)
        external.update(
            f"name:{name}"
            for name, info in defined_names.items()
            if info["status"] == "external"
        )
        uninspected = sorted(
            {
                label
                for prefix, label in _UNINSPECTED_PARTS.items()
                if any(part.startswith(prefix) for part in names)
            }
        )
        return WorkbookSnapshot(
            sha256=hashlib.sha256(original).hexdigest(),
            sheets=list(formula_sheets),
            cells=dict(
                sorted(
                    cells.items(), key=lambda item: _sort_key(item[0], formula_sheets)
                )
            ),
            defined_names=defined_names,
            external_references=sorted(
                external, key=lambda key: _sort_key(key, formula_sheets)
            ),
            uninspected=uninspected,
            iterative_calculation=bool(getattr(formulas.calculation, "iterate", False)),
            date1904=values.epoch == CALENDAR_MAC_1904,
        )
    finally:
        formulas.close()
        values.close()


def _sort_key(location: str, sheets) -> tuple:
    """Sheet order, then row, then column."""
    order = {name: index for index, name in enumerate(sheets)}
    sheet, _, ref = location.rpartition("!")
    try:
        column, row = coordinate_from_string(ref)
        return (
            order.get(sheet, len(order)),
            sheet,
            row,
            column_index_from_string(column),
        )
    except (CellCoordinatesException, ValueError):
        return (len(order) + 1, location, 0, 0)
