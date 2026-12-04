"""The in-browser checker page (web/index.template.html, scripts/build_web.py)."""

import base64
import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from attestory.core import audit_files

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "build_web", ROOT / "scripts" / "build_web.py"
)
build_web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_web)
CHROME = next(
    (
        shutil.which(name)
        for name in ("google-chrome", "chromium", "chromium-browser")
        if shutil.which(name)
    ),
    None,
)


@pytest.fixture(scope="module")
def page() -> str:
    return build_web.build_page()


def _module_script(page: str) -> str:
    return re.search(r'<script type="module">(.*?)</script>', page, re.DOTALL).group(1)


def test_page_is_complete_and_loads_nothing_but_its_font(page: str):
    assert not re.findall(r"__[A-Z_]+__", page)
    assert "pyodide" not in page.lower()
    hosts = set(re.findall(r"https://([a-z0-9.-]+)/", page))
    assert hosts <= {"fonts.googleapis.com", "fonts.gstatic.com", "github.com"}


def test_engine_is_inlined_without_module_syntax(page: str):
    script = _module_script(page)
    assert build_web.inline_core() in script
    assert not re.search(r"^\s*(export|import)\b", script, re.MULTILINE)


def test_sample_workbooks_show_a_failed_check(page: str):
    sample = json.loads(
        re.search(r'id="sample">(.*?)</script>', page, re.DOTALL).group(1)
    )
    files = {k: base64.b64decode(v) for k, v in sample["files"].items()}
    report = audit_files(files["original"], files["edited"])
    assert report.outcome == "FAIL"
    assert report.findings[0].kind == "formula_replaced"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_page_script_is_valid_javascript(page: str, tmp_path: Path):
    (tmp_path / "app.mjs").write_text(_module_script(page), encoding="utf-8")
    result = subprocess.run(
        ["node", "--check", str(tmp_path / "app.mjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(CHROME is None, reason="Chrome is not installed")
def test_engine_runs_in_a_real_browser(page: str, tmp_path: Path):
    """The example shown on load is computed by the JavaScript engine in the page."""
    path = tmp_path / "index.html"
    path.write_text(page, encoding="utf-8")
    result = subprocess.run(
        [
            CHROME,
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--virtual-time-budget=5000",
            "--dump-dom",
            path.as_uri(),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    dom = result.stdout
    assert 'class="stamp FAIL"' in dom, dom[-2000:]
    assert "Formula replaced by a typed value" in dom
    assert (
        "Cell B4 on the Revenue sheet used to calculate its value with =SUM(B2:B3)"
        in dom
    )
    assert re.search(r"SHA-256 <code>[0-9a-f]{64}</code>", dom)
    assert "couldn't" not in re.search(
        r'id="error"[^>]*>(.*?)</div>', dom, re.DOTALL
    ).group(1)


def test_one_workbook_alone_is_linted(page: str):
    """With only the edited file, the page checks it on its own (attestory lint)."""
    script = _module_script(page)
    assert "export function lint(" not in script and "function lint(" in script
    assert "alone ? await lintFile(editedBytes)" in script
    assert "Check this workbook" in script
