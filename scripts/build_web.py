"""Build the in-browser workbook checker (web/index.template.html -> one HTML file).

The page runs Attestory's Excel core in the browser with Pyodide. Everything
Python it needs (attestory.core, openpyxl and et_xmlfile, all pure Python) is
packed into the page as a zip, so the page loads nothing but Pyodide itself
and never sends workbooks anywhere.

    python scripts/build_web.py --out site/index.html
"""

from __future__ import annotations

import argparse
import base64
import importlib.metadata
import importlib.util
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "web" / "index.template.html"
PYODIDE_VERSION = "314.0.8"
# Used if a browser can't start the current release.
PYODIDE_FALLBACK_VERSION = "0.28.2"
BUNDLED_PACKAGES = ("openpyxl", "et_xmlfile")


def _package_dir(name: str) -> Path:
    spec = importlib.util.find_spec(name)
    if spec is None or not spec.submodule_search_locations:
        raise SystemExit(f"{name} must be installed to build the page.")
    return Path(next(iter(spec.submodule_search_locations)))


def _licence_files(distribution: str) -> list[tuple[str, bytes]]:
    dist = importlib.metadata.distribution(distribution)
    found = []
    for item in dist.files or []:
        name = Path(str(item)).name.upper()
        if name.startswith(("LICEN", "COPYING", "AUTHORS")):
            found.append(
                (f"licences/{distribution}/{Path(str(item)).name}", item.read_binary())
            )
    return found


def build_bundle() -> bytes:
    """Zip attestory.core plus its pure-Python dependencies."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        source = ROOT / "src" / "attestory"
        bundle.write(source / "__init__.py", "attestory/__init__.py")
        for path in sorted((source / "core").glob("*.py")):
            bundle.write(path, f"attestory/core/{path.name}")
        bundle.write(ROOT / "LICENSE", "licences/attestory/LICENSE")
        for name in BUNDLED_PACKAGES:
            directory = _package_dir(name)
            for path in sorted(directory.rglob("*.py")):
                if "__pycache__" not in path.parts:
                    bundle.write(
                        path, f"{name}/{path.relative_to(directory).as_posix()}"
                    )
            for archive_name, data in _licence_files(name):
                bundle.writestr(archive_name, data)
    return buffer.getvalue()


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
    """The example shown before any files are dropped, computed by the core."""
    sys.path.insert(0, str(ROOT / "src"))
    from attestory.core import audit_files

    original = _sample_workbook("=SUM(B2:B3)", 250000)
    edited = _sample_workbook(412000, 250000)
    report = audit_files(original, edited, artifact="Q4_Forecast.xlsx")
    return {
        "meta": {
            "original": "Q4_Forecast.xlsx",
            "edited": "Q4_Forecast (AI edit).xlsx",
        },
        "report": report.to_dict(),
        "files": {
            "original": base64.b64encode(original).decode("ascii"),
            "edited": base64.b64encode(edited).decode("ascii"),
        },
    }


def _attestory_version() -> str:
    namespace: dict = {}
    for line in (
        (ROOT / "src" / "attestory" / "__init__.py")
        .read_text(encoding="utf-8")
        .splitlines()
    ):
        if line.startswith("__version__"):
            exec(line, namespace)  # noqa: S102 - a single literal assignment
    return namespace["__version__"]


def build_page() -> str:
    import openpyxl

    page = TEMPLATE.read_text(encoding="utf-8")
    sample = json.dumps(build_sample(), separators=(",", ":")).replace("<", "\\u003c")
    replacements = {
        "__ATTESTORY_BUNDLE__": base64.b64encode(build_bundle()).decode("ascii"),
        "__ATTESTORY_SAMPLE__": sample,
        "__ATTESTORY_VERSION__": _attestory_version(),
        "__OPENPYXL_VERSION__": openpyxl.__version__,
        "__PYODIDE_VERSION__": PYODIDE_VERSION,
        "__PYODIDE_FALLBACK_VERSION__": PYODIDE_FALLBACK_VERSION,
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
