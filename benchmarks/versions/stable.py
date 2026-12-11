"""Saving workbooks byte for byte the same every time: openpyxl stamps the
current time in the document properties and the zip entries."""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile

FIXED = dt.datetime(2026, 1, 1)


def save(workbook) -> bytes:
    workbook.properties.created = FIXED
    buffer = io.BytesIO()
    workbook.save(buffer)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            fixed = zipfile.ZipInfo(item.filename, date_time=(1980, 1, 1, 0, 0, 0))
            fixed.compress_type = zipfile.ZIP_DEFLATED
            fixed.external_attr = item.external_attr
            data = source.read(item.filename)
            if item.filename == "docProps/core.xml":  # openpyxl sets "modified" to now while saving
                data = re.sub(
                    rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)",
                    rb"\g<1>2026-01-01T00:00:00Z\g<2>", data,
                )
            target.writestr(fixed, data)
    return out.getvalue()
