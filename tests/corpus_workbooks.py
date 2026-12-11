"""Building workbooks from the labelled corpus's spec format
(tests/fixtures/corpus/cases.yaml): shared by tests/test_corpus.py and the
version-pair benchmark (benchmarks/versions)."""

import copy
import io
import re
import zipfile

import openpyxl
from openpyxl.workbook.defined_name import DefinedName


def _spec(reference, workbooks: dict) -> dict:
    """A workbook spec from a name or a case's candidate description."""
    if isinstance(reference, str):
        reference = {"from": reference}
    base = copy.deepcopy(workbooks[reference["from"]]) if "from" in reference else {}
    ops = reference.get("ops", [])
    rename = reference.get("rename") or {}
    # Saved results are keyed by the final sheet names.
    cache = {} if ops else {rename.get(k, k): v for k, v in base.get("cache", {}).items()}
    for sheet, cells in (reference.get("cache") or {}).items():
        cache.setdefault(sheet, {}).update(cells)
    names = {**base.get("names", {}), **(reference.get("names") or {})}
    text = {**base.get("text", {}), **(reference.get("text") or {})}
    return {
        "sheets": base.get("sheets", {}),
        "ops": ops,
        "overrides": reference.get("sheets") or {},
        "rename": rename,
        "cache": cache,
        "names": {name: target for name, target in names.items() if target is not None},
        "text": text,
    }


def _cache(data: bytes, sheet_index: int, values: dict) -> bytes:
    """Set saved results of formula cells in one worksheet's XML."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            contents = source.read(item.filename)
            if item.filename == f"xl/worksheets/sheet{sheet_index}.xml":
                text = contents.decode("utf-8")
                for ref, value in values.items():
                    kind = ' t="e"' if isinstance(value, str) and value.startswith("#") else ""
                    text, count = re.subn(
                        rf'<c r="{ref}"([^>]*)>(<f[^>]*>.*?</f>)(<v>.*?</v>|<v\s*/>)?</c>',
                        lambda m, r=ref, k=kind, v=value: (
                            f'<c r="{r}"{m.group(1)}{k}>{m.group(2)}<v>{v}</v></c>'
                        ),
                        text,
                    )
                    assert count == 1, (item.filename, ref)
                contents = text.encode("utf-8")
            target.writestr(item, contents)
    return output.getvalue()


def build(reference, workbooks: dict) -> bytes:
    """The .xlsx bytes of a workbook name or candidate description, its
    base workbooks looked up in ``workbooks``."""
    spec = _spec(reference, workbooks)
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, cells in spec["sheets"].items():
        sheet = workbook.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    for operation, name, index in spec["ops"]:
        getattr(workbook[name], operation)(index)
    for name, cells in spec["overrides"].items():
        if cells is None:
            workbook.remove(workbook[name])
            continue
        sheet = workbook[name] if name in workbook.sheetnames else workbook.create_sheet(name)
        for ref, value in cells.items():
            sheet[ref] = value
    for name, cells in spec["text"].items():
        for ref in cells:
            workbook[name][ref].data_type = "s"
    for old, new in spec["rename"].items():
        workbook[old].title = new
    for name, target in spec["names"].items():
        workbook.defined_names[name] = DefinedName(name, attr_text=target)
    formulas = {
        sheet.title: {cell.coordinate for row in sheet.iter_rows() for cell in row if cell.data_type == "f"}
        for sheet in workbook.worksheets
    }
    buffer = io.BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    for index, name in enumerate(workbook.sheetnames, start=1):
        values = {
            ref: value
            for ref, value in spec["cache"].get(name, {}).items()
            if ref in formulas[name]
        }
        if values:
            data = _cache(data, index, values)
    return data
