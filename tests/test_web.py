"""The in-browser checker page (web/index.template.html, scripts/build_web.py)."""

import base64
import importlib.util
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import openpyxl
import pytest

from attestory.core import audit_files, lint, read_workbook
from attestory.samples import sales_workbook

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


def test_page_is_complete_and_makes_no_network_request(page: str):
    assert not re.findall(r"__[A-Z_]+__", page)
    assert "pyodide" not in page.lower()
    # The browser itself refuses any request: nothing loaded, nothing sent.
    policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert "default-src 'none'" in policy and "connect-src 'none'" in policy
    assert "form-action 'none'" in policy
    # Images and media only from the page's own site (the demo video and its
    # poster), never from another one.
    assert "img-src data: 'self';" in policy and "media-src 'self';" in policy
    assert not re.search(r"(img|media)-src[^;]*(https?:|\*)", policy)
    # Nothing else to load: no style sheet, script, frame or image from a URL.
    assert not re.search(r"<(iframe|img|object|embed|audio)\b", page, re.IGNORECASE)
    [video] = re.findall(r"<video\b.*?</video>", page, re.IGNORECASE | re.DOTALL)
    assert 'preload="none"' in video and "autoplay" not in video
    assert re.findall(r'(?:src|poster)="([^"]+)"', video) == ["./board-forecast-poster.jpg", "./board-forecast.mp4"]
    # The icon is inline; the canonical link only names the page's address and loads nothing.
    links = re.findall(r"<link\b[^>]*>", page, re.IGNORECASE)
    assert links[1:] == ['<link rel="canonical" href="https://getattestory.com/">']
    assert re.match(r'<link rel="icon" href="data:image/svg\+xml', links[0])
    assert not re.search(r"<script[^>]*\bsrc=", page, re.IGNORECASE)
    assert not re.search(r"@import|url\(\s*['\"]?(https?:)?//", page, re.IGNORECASE)
    # Nothing to send.
    script = _module_script(page)
    for call in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource", "import("):
        assert call not in script, call
    # The only address is a link people can follow.
    addresses = re.findall(r"https?://[^\s\"'<>]+", page)
    assert "https://github.com/attestory-hq/attestory" in addresses
    assert all(address in (
        "https://github.com/attestory-hq/attestory",
        "https://getattestory.com/",
        "https://getattestory.com/?challenge=sumifs-misaligned",
        # Labels in the structured data for search engines, not requests.
        "https://schema.org",
        "https://www.apache.org/licenses/LICENSE-2.0",
        "https://getattestory.com/social-preview.png",
        "https://github.com/attestory-hq/attestory#quick-start",
        "https://pypi.org/project/attestory/",
        "https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md",
        build_web.DESKTOP_RELEASE,
        build_web.DESKTOP_MAC,
        build_web.DESKTOP_WINDOWS,
        "http://www.w3.org/2000/svg",
        "http://www.w3.org/2000/svg%27",
    ) for address in addresses)
    assert '<a href="https://github.com/attestory-hq/attestory">' in page


def test_engine_is_inlined_without_module_syntax(page: str):
    script = _module_script(page)
    assert build_web.inline_core() in script
    assert not re.search(r"^\s*(export|import)\b", script, re.MULTILINE)


def _sample(page: str) -> dict:
    return json.loads(re.search(r'id="sample">(.*?)</script>', page, re.DOTALL).group(1))


def test_sample_workbooks_show_a_failed_check(page: str):
    files = {k: base64.b64decode(v) for k, v in _sample(page)["files"].items()}
    report = audit_files(files["original"], files["edited"])
    assert report.outcome == "FAIL"
    assert report.findings[0].kind == "formula_replaced"


def test_lint_sample_has_one_err001_and_its_fixed_version_passes(page: str):
    # attestory.core only: the Pages workflow runs this with just openpyxl.
    sample = _sample(page)["lint"]
    report = lint(read_workbook(base64.b64decode(sample["file"])), select=["ALL"])
    [finding] = report.findings
    assert (finding.code, finding.header, finding.direction) == ("ERR001", "Region", "above")
    assert report.outcome == "FAIL"
    fixed = lint(read_workbook(base64.b64decode(sample["fixed"])), select=["ALL"])
    assert fixed.outcome == "PASS" and fixed.findings == []
    # The same workbooks as `attestory demo`.
    assert base64.b64decode(sample["file"]) == sales_workbook()


def test_first_visit_controls(page: str):
    script = _module_script(page)
    assert 'id="check" disabled' in page
    assert "Choose an Excel workbook" in page
    assert "See it fixed" in script and "Check again" in script
    # Re-reading a file needs a handle: from the file picker or the drop, in
    # Chrome and Edge. Elsewhere the page asks for the file again.
    assert "window.showOpenFilePicker" in script and "getAsFileSystemHandle" in script
    assert "drop it here again" in script
    # The sample is shown, already checked, on the first visit.
    assert "lintFile(sampleBytes(sample.lint.file))" in script


def test_issue_228_browser_onboarding(page: str):
    assert "Choose an Excel workbook" in page
    assert "Your workbook stays on this device" in page
    assert 'id="compare-toggle"' in page
    assert "Bundled Sales.xlsx SUMIFS puzzle" in page
    # The game is the way to challenge someone; links to the public example still open it.
    assert "Challenge a colleague" not in page
    assert 'const PUBLIC_CHALLENGE_ID = "sumifs-misaligned"' in _module_script(page)
    assert '<meta name="description"' in page
    assert 'property="og:image"' in page
    assert "social-preview.png" in page
    assert 'og:url" content="https://getattestory.com/?challenge=sumifs-misaligned"' in page
    assert 'og:image" content="https://getattestory.com/social-preview.png"' in page


def test_social_preview_is_published_as_a_1200_by_630_png():
    root = Path(__file__).resolve().parents[1]
    asset = root / "web" / "social-preview.png"
    data = asset.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    assert (width, height) == (1200, 630)


def test_issue_234_sales_puzzle_matches_the_workbook(page: str):
    assert "B3:B10" in page
    assert "B2:B9" in page
    assert "A2:A9" in page
    assert 'id="b10"' in page and "B10 empty" in page
    assert '>9</span><span class="region-range range-a-bottom"' in page
    assert "D/E" not in page
    assert "2,400" in page
    assert "5,600" in page
    script = _module_script(page)
    assert 'if (challengeId === PUBLIC_CHALLENGE_ID)' in script
    assert 'trySample();\n } else {' not in script


def test_issue_241_puzzle_states_match_bundled_sales_fixture():
    misaligned = openpyxl.load_workbook(io.BytesIO(sales_workbook()), data_only=False)
    misaligned_values = openpyxl.load_workbook(io.BytesIO(sales_workbook()), data_only=True)
    assert misaligned["Sales"]["E2"].value == '=SUMIFS(B3:B10,A2:A9,"North")'
    assert misaligned_values["Sales"]["E2"].value == 2400
    assert misaligned["Sales"]["A9"].value == "North"
    assert misaligned["Sales"]["B9"].value == 1600
    assert misaligned["Sales"]["B10"].value is None

    fixed = openpyxl.load_workbook(io.BytesIO(sales_workbook(fixed=True)), data_only=False)
    fixed_values = openpyxl.load_workbook(io.BytesIO(sales_workbook(fixed=True)), data_only=True)
    assert fixed["Sales"]["E2"].value == '=SUMIFS(B2:B9,A2:A9,"North")'
    assert fixed_values["Sales"]["E2"].value == 5600


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_err001_is_highlighted_with_its_offset(page: str, tmp_path: Path):
    """The page's highlight, run on the bundled sample by the JavaScript core."""
    script = _module_script(page)
    parts = [
        re.search(pattern, script, re.DOTALL).group(0)
        for pattern in (r"const esc = [^\n]*\n", r"const SIDE = [^\n]*\n",
                        r"function markRanges\(.*?\n}\n", r"function offsets\(.*?\n}\n")
    ]
    sample = _sample(page)["lint"]
    (tmp_path / "check.mjs").write_text(
        f"import {{lintFile}} from {json.dumps((ROOT / 'web' / 'attestory-core.mjs').as_uri())};\n"
        + "".join(parts)
        + "const bytes = (b64) => Uint8Array.from(Buffer.from(b64, 'base64'));\n"
        + f"console.log(offsets(await lintFile(bytes({json.dumps(sample['file'])}))));\n"
        + f"console.log(JSON.stringify(offsets(await lintFile(bytes({json.dumps(sample['fixed'])})))));\n",
        encoding="utf-8",
    )
    result = subprocess.run(["node", str(tmp_path / "check.mjs")], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    highlight, fixed = result.stdout.strip().split("\n")
    assert '<mark class="r1">B3:B10</mark>,<mark class="r2">A2:A9</mark>' in highlight
    assert '<span class="r2">A2:A9</span> (Region) starts one row above <span class="r1">B3:B10</span>' in highlight
    assert fixed == '""'  # fixed: nothing to highlight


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
    """The sample shown on load is checked by the JavaScript engine in the page."""
    path = tmp_path / "index.html"
    # Measure layout in Chromium so breakpoints cannot scramble the sales rows.
    probe = """<script>
    const grid = document.getElementById("puzzle-grid");
    const cells = [...grid.children];
    document.body.dataset.aligned = cells.every((cell, i) =>
      cell.offsetTop === cells[i - i % 3].offsetTop &&
      cell.offsetLeft === cells[i % 3].offsetLeft);
    document.body.dataset.collapsed = !document.getElementById("tray-original").offsetWidth;
    </script>"""
    before, _, after = page.rpartition("</body>")
    path.write_text(before + probe + "</body>" + after, encoding="utf-8")
    result = subprocess.run(
        [
            CHROME,
            "--headless=new",
            "--window-size=390,844",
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
    assert 'class="pill FAIL"' in dom, dom[-2000:]
    assert 'data-aligned="true"' in dom
    assert 'data-collapsed="true"' in dom
    assert "SUMIFS ranges don" in dom
    assert '<mark class="r1">B3:B10</mark>' in dom
    assert "Each value is matched with the Region one row above it." in dom
    assert 'id="fixed"' in dom  # See it fixed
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


def test_homepage_offers_the_same_desktop_preview_as_the_readme(page: str):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for address in (build_web.DESKTOP_MAC, build_web.DESKTOP_WINDOWS, build_web.DESKTOP_RELEASE):
        assert f'href="{address}"' in page
        assert f"]({address})" in readme
    for command in ("pip install attestory", "uv tool install attestory"):
        assert f'data-copy="{command}"' in page


def test_demo_video_ships_with_the_page(tmp_path):
    # Small enough for a phone on a slow connection; the poster shows first.
    assert (ROOT / "web" / "board-forecast.mp4").stat().st_size < 5_000_000
    assert (ROOT / "web" / "board-forecast-poster.jpg").stat().st_size < 200_000
    build_web.main(["--out", str(tmp_path / "index.html")])
    for name in ("board-forecast.mp4", "board-forecast-poster.jpg"):
        assert (tmp_path / name).read_bytes() == (ROOT / "web" / name).read_bytes()


def test_search_engines_get_a_title_canonical_sitemap_and_description(tmp_path):
    import json

    build_web.main(["--out", str(tmp_path / "index.html")])
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "<title>Attestory — free, open-source Excel formula checker</title>" in page
    assert '<link rel="canonical" href="https://getattestory.com/">' in page
    # Structured data is a data block, not code: the policy still forbids loading or sending anything.
    [data] = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.DOTALL)
    app = json.loads(data)
    assert app["@type"] == "SoftwareApplication" and app["offers"]["price"] == "0"
    assert app["softwareVersion"] == build_web._attestory_version()
    sitemap = (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    assert re.findall(r"<loc>(.*?)</loc>", sitemap) == ["https://getattestory.com/", "https://getattestory.com/quiz/"]
    robots = (tmp_path / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://getattestory.com/sitemap.xml" in robots and "Disallow" not in robots


def test_text_on_the_dark_background_is_light_in_dark_mode():
    # In dark mode the page turns dark; text sitting directly on it must turn light.
    page = (ROOT / "web" / "index.template.html").read_text(encoding="utf-8")
    dark = re.search(r"@media\(prefers-color-scheme:dark\)\{(.*?)\n\}", page, re.DOTALL).group(1)
    assert ".report .status,.report .error,.film figcaption{color:#f6f6ef}" in dark
