"""Build the in-browser workbook checker (web/index.template.html -> one HTML file).

The page runs web/attestory-core.mjs, a JavaScript port of attestory.core
that tests/test_js_parity.py keeps identical to the Python engine. The engine
and the sample workbooks are inlined, so the page loads nothing from other
sites and never sends workbooks anywhere.

    python scripts/build_web.py --out site/index.html
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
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


def build_sample() -> dict:
    """The page's samples (attestory.samples, as `attestory demo` writes them):
    a workbook with one lint problem and its fixed version, and a forecast
    before and after an edit that hardcodes its total."""
    sys.path.insert(0, str(ROOT / "src"))
    from attestory.samples import forecast_workbook, sales_workbook

    encode = lambda data: base64.b64encode(data).decode("ascii")
    return {
        "lint": {
            "name": "Sales.xlsx",
            "fixed_name": "Sales (fixed).xlsx",
            "file": encode(sales_workbook()),
            "fixed": encode(sales_workbook(fixed=True)),
        },
        "meta": {
            "original": "Q4_Forecast.xlsx",
            "edited": "Q4_Forecast (AI edit).xlsx",
        },
        "files": {
            "original": encode(forecast_workbook()),
            "edited": encode(forecast_workbook(typed_total=True)),
        },
    }


# The desktop preview the homepage offers. The README links the same release.
# Windows and Mac are released separately (docs/DESKTOP_RELEASES.md), so each
# links to its own latest preview; the guide says how to open an unsigned build.
DESKTOP_RELEASE = "https://github.com/attestory-hq/attestory/blob/main/desktop/README.md#install-the-preview"
DESKTOP_MAC = "https://github.com/attestory-hq/attestory/releases/download/desktop-macos-v0.3.0/Attestory-macos-universal.dmg"
DESKTOP_WINDOWS = "https://github.com/attestory-hq/attestory/releases/download/desktop-windows-v0.3.0/attestory-windows-x64.exe"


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
        "__DESKTOP_RELEASE__": DESKTOP_RELEASE,
        "__DESKTOP_MAC__": DESKTOP_MAC,
        "__DESKTOP_WINDOWS__": DESKTOP_WINDOWS,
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
    shutil.copyfile(ROOT / "web" / "social-preview.svg", arguments.out.parent / "social-preview.svg")
    shutil.copyfile(ROOT / "web" / "social-preview.png", arguments.out.parent / "social-preview.png")
    # The demo video and its poster: the page's policy allows media and images from its own site only.
    for name in ("board-forecast.mp4", "board-forecast-poster.jpg"):
        shutil.copyfile(ROOT / "web" / name, arguments.out.parent / name)
    # For search engines: what to crawl, and where the sitemap is.
    for name in ("robots.txt", "sitemap.xml"):
        shutil.copyfile(ROOT / "web" / name, arguments.out.parent / name)
    print(f"Wrote {arguments.out} ({arguments.out.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
