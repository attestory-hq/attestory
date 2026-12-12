"""A small, plain description of a workbook, and the .xlsx bytes it builds.

Generated cases are kept as this model (sheets, cells, saved results, styling
and properties), never as binary files: a failing case prints as a short
Python literal that can be pasted into regressions.py.
"""

from __future__ import annotations

import copy
import io
import re
import zipfile
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.styles import Font, PatternFill


@dataclass
class Model:
    # Sheet names in workbook order, each with its cells: "B3" -> a number,
    # text, bool, or a formula ("=...").
    sheets: dict[str, dict[str, object]] = field(default_factory=dict)
    # Saved results of formulas, "Sheet!B3" -> value, written as Excel saves
    # them (errors such as "#N/A" as error values). Typed error values are
    # cells holding "#N/A" etc. listed in ``errors``.
    results: dict[str, object] = field(default_factory=dict)
    errors: set[str] = field(default_factory=set)  # "Sheet!B3" typed as Excel errors
    bold: set[str] = field(default_factory=set)  # "Sheet!B3" in bold, with a fill
    properties: dict[str, str] = field(default_factory=dict)
    iterate: bool = False

    def copy(self) -> Model:
        return copy.deepcopy(self)

    def formulas(self):
        for sheet, cells in self.sheets.items():
            for ref, value in cells.items():
                if isinstance(value, str) and value.startswith("="):
                    yield sheet, ref, value

    def literal(self) -> str:
        """The model as a Python expression, for regressions.py."""
        parts = [f"sheets={self.sheets!r}"]
        for name in ("results", "errors", "bold", "properties"):
            if getattr(self, name):
                parts.append(f"{name}={getattr(self, name)!r}")
        if self.iterate:
            parts.append("iterate=True")
        return "Model(" + ", ".join(parts) + ")"


def build(model: Model) -> bytes:
    book = openpyxl.Workbook()
    book.remove(book.active)
    book.calculation.iterate = model.iterate
    for name, value in model.properties.items():
        setattr(book.properties, name, value)
    for sheet_name, cells in model.sheets.items():
        sheet = book.create_sheet(sheet_name)
        for ref, value in cells.items():
            sheet[ref] = value
            if f"{sheet_name}!{ref}" in model.errors:
                sheet[ref].data_type = "e"
            if f"{sheet_name}!{ref}" in model.bold:
                sheet[ref].font = Font(bold=True)
                sheet[ref].fill = PatternFill("solid", fgColor="FFF2CC")
        sheet.column_dimensions["A"].width = 14
    buffer = io.BytesIO()
    book.save(buffer)
    data = buffer.getvalue()
    return _with_results(data, list(model.sheets), model.results) if model.results else data


def _with_results(data: bytes, sheets: list[str], results: dict) -> bytes:
    """Write saved formula results into the sheet XML, as Excel does: numbers
    as they are, text as t="str", errors as t="e", TRUE/FALSE as t="b"."""
    by_part: dict[str, dict[str, object]] = {}
    for location, value in results.items():
        sheet, _, ref = location.rpartition("!")
        by_part.setdefault(f"xl/worksheets/sheet{sheets.index(sheet) + 1}.xml", {})[ref] = value
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            for ref, value in by_part.get(item.filename, {}).items():
                if isinstance(value, bool):
                    kind, text = ' t="b"', "1" if value else "0"
                elif isinstance(value, str) and value.startswith("#"):
                    kind, text = ' t="e"', value
                elif isinstance(value, str):
                    kind, text = ' t="str"', escape(value)
                else:
                    kind, text = "", repr(value)
                contents, found = re.subn(
                    rf'<c r="{ref}"([^>]*)>(<f>.*?</f>)(?:<v>.*?</v>|<v\s*/>)?</c>'.encode(),
                    lambda m, kind=kind, text=text, ref=ref: (
                        f'<c r="{ref}"'.encode() + re.sub(rb'\s*t="[^"]*"', b"", m.group(1))
                        + kind.encode() + b">" + m.group(2) + f"<v>{text}</v></c>".encode()
                    ),
                    contents,
                )
                assert found == 1, f"no formula at {ref} to give a result"
            target.writestr(item, contents)
    return out.getvalue()
