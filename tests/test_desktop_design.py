"""The desktop app's one design: tokens in brand.css only, every finding
reachable through Details, and no path the window could make up."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
UI = DESKTOP / "ui"

COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color)\(", re.IGNORECASE)
NAMED = re.compile(
    r"(?<![\w-])(?:white|black|red|green|blue|orange|yellow|gr[ae]y|silver|purple|pink|brown|navy|teal|maroon|olive)(?![\w-])",
    re.IGNORECASE,
)


def _sources():
    """The app's own files. The vendor folder holds the shared core and the
    HTML receipt's stylesheet, which stay as they are."""
    for path in sorted(UI.iterdir()):
        if path.suffix in {".css", ".html", ".js"} and path.name != "brand.css":
            yield path


def _css(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".css":
        return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    # Style in markup or scripts: attributes, <style> elements and .style.
    found = re.findall(r'style="([^"]*)"', text) + re.findall(r"<style[^>]*>(.*?)</style>", text, re.DOTALL)
    found += re.findall(r"\.style\.\w+\s*=\s*([^;\n]+)", text)
    return "\n".join(found)


def test_no_colour_or_text_size_comes_from_outside_brand_css():
    tokens = (UI / "brand.css").read_text(encoding="utf-8")
    assert "--page:" in tokens and "--size-title:" in tokens
    sizes = set(re.findall(r"--size-[\w-]+(?=:)", tokens))
    assert sizes == {"--size-title", "--size-body", "--size-small"}, "three text sizes"
    texts = re.findall(r"^\s*--(text|quiet):", tokens, re.MULTILINE)
    assert sorted(texts) == ["quiet", "text"], "two text colours"
    for path in _sources():
        css = _css(path)
        assert not COLOUR.search(css), f"{path.name}: {COLOUR.search(css).group(0)}"
        for declaration in re.findall(r"(?:^|[;{\s])(color|background(?:-color)?|border(?:-[a-z]+)*|outline|fill|stroke|accent-color)\s*:\s*([^;}]+)", css):
            assert not NAMED.search(declaration[1]), f"{path.name}: {declaration}"
        for prop, value in re.findall(r"(?:^|[;{\s])(font-size|font)\s*:\s*([^;}]+)", css):
            if prop == "font" and value.strip() in {"inherit"}:
                continue
            bare = re.sub(r"var\([^)]*\)", "", value)
            for size in re.findall(r"[\d.]+(?:px|pt|em|rem|%|vw|vh)|\b(?:small|medium|large|x-large|smaller|larger)\b", bare):
                pytest.fail(f"{path.name}: {prop}: {value.strip()} sets {size} outside brand.css")
            if prop == "font-size":
                assert value.strip().startswith("var(--size-"), f"{path.name}: {prop}: {value}"


def test_every_picture_drawn_in_ink_shows_on_the_dark_page():
    """A picture is an <img>, so the page's colours can't reach inside it.
    One drawn in ink (#121410) on the page needs a dark-mode rule; the setup
    screen's sits on its yellow panel and the logo is inverted."""
    page = (UI / "index.html").read_text(encoding="utf-8")
    style = _css(UI / "style.css")
    dark = "\n".join(re.findall(r"@media \(prefers-color-scheme: dark\) \{(.*?)\n\}", style, re.DOTALL))
    pictures = re.findall(r'<img id="([\w-]+)" src="([\w-]+\.svg)"', page)
    assert {name for _, name in pictures} >= {"caught-up.svg", "setup.svg"}
    for ident, name in pictures:
        if "#121410" in (UI / name).read_text(encoding="utf-8"):
            rule = re.search(r"([^{}]*#" + ident + r"\b[^{}]*)\{([^}]*)\}", dark)
            assert rule and "background" in rule.group(2), f"#{ident} ({name}) vanishes on the dark page"


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_every_finding_can_be_reached_through_details(tmp_path):
    """The file screen folds and groups; Details is the full report, as before.
    Every finding of a folder comparison and every item of an open
    spreadsheet's review appears there."""
    from test_core_layout import _book
    from test_desktop_folder import _assumptions, _revenue

    forecast = _revenue(typed=(12,))
    forecast["Revenue"]["B3"] = 40
    forecast["Revenue"]["C4"] = 11
    forecast["Revenue"]["F20"] = "=-B20*C20"
    pairs = {"forecast": (_revenue(), forecast), "assumptions": (_assumptions(), _assumptions(0.07))}
    files = {}
    for name, (before, after) in pairs.items():
        for suffix, cells in (("before", before), ("after", after)):
            path = tmp_path / f"{name}.{suffix}.xlsx"
            path.write_bytes(_book(cells))
            files[f"{name}.{suffix}"] = str(path)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True, capture_output=True)
    script = """
import {readFileSync} from 'node:fs';
import {compareFolder} from './ui/folder-report.js';
import {fullCheck} from './ui/report.js';
import {renderReview} from './ui/review-view.js';
import {openModel} from './ui/open-model.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const missing = [];
for (const name of ["forecast", "assumptions"]) {
  const {report, html, screen} = await compareFolder(read(name + ".before"), read(name + ".after"), true);
  for (const f of report.findings) if (f.location && !html.includes(f.location)) missing.push([name, "folder", f.kind, f.location]);
  for (const m of screen.mistakes) if (!html.includes(m.location)) missing.push([name, "screen", m.location]);
  // An open spreadsheet: checked once as opened, then after the save.
  const first = await fullCheck(read(name + ".before"), null, name + ".xlsx", undefined, undefined, null, undefined, true);
  const {review} = await fullCheck(read(name + ".after"), first.next, name + ".xlsx", undefined, undefined, null, undefined, true);
  const details = renderReview({review, html: "", checkedLabel: "now"}, new Set(), [], true);
  for (const f of review.items) {
    if (!details.includes(f.location.replace(/'/g, "&#39;"))) missing.push([name, "open", f.code, f.location]);
  }
  // Marked intentional, a finding leaves the screen and stays in Details.
  const model = openModel(review, new Set(review.items.filter(f => f.signature).map(f => f.signature)));
  if (model.mistakes.length) missing.push([name, "intentional still on screen"]);
  const all = renderReview({review, html: "", checkedLabel: "now"}, new Set(review.items.map(f => f.signature)), [], true);
  for (const f of review.items) if (!all.includes(f.location)) missing.push([name, "intentional", f.location]);
  process.stdout.write(name + " " + report.findings.length + " " + review.items.length + "\\n");
}
if (missing.length) throw Error(JSON.stringify(missing));
"""
    out = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                         check=False, cwd=DESKTOP, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    counts = dict(line.split(" ", 1) for line in out.stdout.splitlines())
    assert all(int(n.split()[0]) > 0 and int(n.split()[1]) > 0 for n in counts.values()), counts


def test_the_window_cannot_open_a_path_it_makes_up():
    """Show in Excel takes a file's ID, a sheet and a cell: never a path. Rust
    resolves the ID to a spreadsheet of the watched folder or one Excel has
    open (show.rs and folder/tests.rs test that), and the old go_to_cell,
    which took a path from the window, is gone."""
    show = (DESKTOP / "src-tauri/src/show.rs").read_text(encoding="utf-8")
    command = show.split("#[tauri::command]", 1)[1].split("{", 1)[0]
    params = re.findall(r"(\w+):\s*[\w<>]+", command)
    assert params == ["window", "app", "source", "id", "hash", "sheet", "cell"], params
    assert "fn the_window_cannot_name_a_path" in show
    assert "fn the_window_can_only_show_a_spreadsheet_of_the_folder" in (
        DESKTOP / "src-tauri/src/folder/tests.rs").read_text(encoding="utf-8")
    lib = (DESKTOP / "src-tauri/src/lib.rs").read_text(encoding="utf-8")
    assert "show::show_cell" in lib and "go_to_cell" not in lib
    for script in UI.glob("*.js"):
        source = script.read_text(encoding="utf-8")
        assert '"go_to_cell"' not in source, script.name
        for call in re.findall(r'invoke\("show_cell",\s*\{([^}]*)\}', source):
            assert not re.search(r"\bpath\s*:", call), (script.name, call)
