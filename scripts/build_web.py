"""Build the in-browser workbook checker (web/index.template.html -> one HTML file).

The page runs web/attestory-core.mjs, a JavaScript port of attestory.core
that tests/test_js_parity.py keeps identical to the Python engine. The engine
and two sample workbooks are inlined, so the page loads nothing from other
sites (apart from its web font) and never sends workbooks anywhere.

    python scripts/build_web.py --out site/index.html
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "web" / "index.template.html"
CORE = ROOT / "web" / "attestory-core.mjs"


def inline_core() -> str:
    """The engine module with its exports turned into plain declarations."""
    source = CORE.read_text(encoding="utf-8")
    if re.search(r"^\s*(import|export\s+default|export\s*\{)", source, re.MULTILINE):
        raise SystemExit(
            "attestory-core.mjs must only use `export function/class/const`."
        )
    return re.sub(
        r"^export (?=(async function|function|class|const) )",
        "",
        source,
        flags=re.MULTILINE,
    )


def _sample_workbook(total: object, b2: int) -> bytes:
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["A1"], sheet["B1"] = "Segment", "ARR"
    sheet["A2"], sheet["B2"] = "Enterprise", b2
    sheet["A3"], sheet["B3"] = "Mid-Market", 162000
    sheet["A4"], sheet["B4"] = "Total", total
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def build_sample() -> dict:
    """An approved forecast and an edit that hardcodes its total."""
    original = _sample_workbook("=SUM(B2:B3)", 250000)
    edited = _sample_workbook(412000, 250000)
    return {
        "meta": {
            "original": "Q4_Forecast.xlsx",
            "edited": "Q4_Forecast (AI edit).xlsx",
        },
        "files": {
            "original": base64.b64encode(original).decode("ascii"),
            "edited": base64.b64encode(edited).decode("ascii"),
        },
    }


def _attestory_version() -> str:
    text = (ROOT / "src" / "attestory" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE).group(1)


def build_page() -> str:
    page = TEMPLATE.read_text(encoding="utf-8")
    sample = json.dumps(build_sample(), separators=(",", ":")).replace("<", "\\u003c")
    replacements = {
        "/*__ATTESTORY_CORE__*/": inline_core().replace("</script", "<\\/script"),
        "__ATTESTORY_SAMPLE__": sample,
        "__ATTESTORY_VERSION__": _attestory_version(),
    }
    for placeholder, value in replacements.items():
        if placeholder not in page:
            raise SystemExit(f"Template is missing {placeholder}.")
        page = page.replace(placeholder, value)
    return page


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "index.html")
    arguments = parser.parse_args(argv)
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(build_page(), encoding="utf-8")
    print(f"Wrote {arguments.out} ({arguments.out.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
