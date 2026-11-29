"""The in-browser checker page (web/index.template.html, scripts/build_web.py)."""

import base64
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "build_web", ROOT / "scripts" / "build_web.py"
)
build_web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_web)


@pytest.fixture(scope="module")
def page() -> str:
    return build_web.build_page()


def _script(page: str, element_id: str) -> str:
    return re.search(rf'id="{element_id}">(.*?)</script>', page, re.DOTALL).group(1)


def test_page_is_complete_and_loads_only_pyodide(page: str):
    assert not re.findall(r"__[A-Z_]+__", page)
    hosts = set(re.findall(r"https://([a-z0-9.-]+)/", page))
    assert hosts <= {
        "cdn.jsdelivr.net",
        "fonts.googleapis.com",
        "fonts.gstatic.com",
        "github.com",
    }
    assert "cdn.jsdelivr.net/pyodide/v${version}/full/pyodide.mjs" in page
    assert (
        f'["{build_web.PYODIDE_VERSION}", "{build_web.PYODIDE_FALLBACK_VERSION}"]'
        in page
    )


def test_bundle_holds_the_core_its_dependencies_and_licences(page: str):
    bundle = zipfile.ZipFile(io.BytesIO(base64.b64decode(_script(page, "bundle"))))
    names = set(bundle.namelist())
    assert {
        "attestory/__init__.py",
        "attestory/core/audit.py",
        "openpyxl/__init__.py",
    } <= names
    assert any(name.startswith("et_xmlfile/") for name in names)
    assert {"licences/attestory/LICENSE", "licences/openpyxl/LICENCE.rst"} <= names
    assert not any(
        name.startswith(("attestory/engine", "attestory/cli")) for name in names
    )


def test_example_result_comes_from_the_core(page: str):
    sample = json.loads(_script(page, "sample"))
    assert sample["report"]["outcome"] == "FAIL"
    assert sample["report"]["findings"][0]["kind"] == "formula_replaced"
    assert set(sample["files"]) == {"original", "edited"}


def test_glue_runs_on_the_bundle_alone(page: str, tmp_path: Path):
    """Run the page's Python as the browser does: only the bundle, no site-packages."""
    bundle_dir = tmp_path / "bundle"
    zipfile.ZipFile(io.BytesIO(base64.b64decode(_script(page, "bundle")))).extractall(
        bundle_dir
    )
    sample = json.loads(_script(page, "sample"))
    (tmp_path / "glue.py").write_text(
        _script(page, "glue").replace("/home/pyodide/bundle", bundle_dir.as_posix()),
        encoding="utf-8",
    )
    (tmp_path / "inputs.json").write_text(json.dumps(sample["files"]), encoding="utf-8")
    driver = """
import base64, json, sys
sys.path.insert(0, sys.argv[1])
import glue

class JsBytes:  # stands in for a Pyodide proxy of a Uint8Array
    def __init__(self, data): self.data = data
    def to_py(self): return memoryview(self.data)

files = {k: base64.b64decode(v) for k, v in json.load(open(sys.argv[2])).items()}
both = json.loads(glue.run(JsBytes(files["original"]), JsBytes(files["edited"]), "Q4.xlsx"))
alone = json.loads(glue.run(JsBytes(b""), JsBytes(files["edited"]), "Q4.xlsx"))
broken = json.loads(glue.run(JsBytes(b""), JsBytes(b"not a workbook"), "x.xlsx"))
print(json.dumps([both["outcome"], alone["outcome"], broken["error"],
                  "openpyxl" in sys.modules and sys.modules["openpyxl"].__file__]))
"""
    (tmp_path / "driver.py").write_text(driver, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            str(tmp_path / "driver.py"),
            str(tmp_path),
            str(tmp_path / "inputs.json"),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    both, alone, broken, openpyxl_path = json.loads(result.stdout)
    assert (both, alone) == ("FAIL", "INCOMPLETE")
    assert "couldn't be read" in broken
    assert openpyxl_path.startswith(str(bundle_dir))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_page_script_is_valid_javascript(page: str, tmp_path: Path):
    script = re.search(r'<script type="module">(.*?)</script>', page, re.DOTALL).group(
        1
    )
    (tmp_path / "app.mjs").write_text(script, encoding="utf-8")
    result = subprocess.run(
        ["node", "--check", str(tmp_path / "app.mjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
