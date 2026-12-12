"""The desktop app runs the browser checker's checks, unchanged (#119)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_sync_copies_the_core_byte_for_byte():
    subprocess.run(
        ["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True
    )
    vendored = DESKTOP / "ui" / "vendor" / "attestory-core.mjs"
    assert vendored.read_bytes() == (ROOT / "web" / "attestory-core.mjs").read_bytes()


def test_the_core_is_never_committed_as_a_copy():
    ignored = (DESKTOP / ".gitignore").read_text(encoding="utf-8").split()
    assert "ui/vendor/" in ignored
    package = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))
    for script in ("dev", "build"):
        assert package["scripts"][script].startswith("npm run sync-core && ")


def test_the_window_imports_only_the_synced_core():
    """The window's scripts import nothing but each other and the synced core."""
    ui = DESKTOP / "ui"
    for script in sorted(ui.glob("*.js")):
        imports = re.findall(r'^import .* from "([^"]+)";', script.read_text(encoding="utf-8"), re.MULTILINE)
        for target in imports:
            assert target == "./vendor/attestory-core.mjs" or (
                target.startswith("./") and "/" not in target[2:] and (ui / target[2:]).is_file()
            ), f"{script.name} imports {target}"
    app = (ui / "app.js").read_text(encoding="utf-8")
    assert "./report.js" in app


def test_desktop_first_screen_matches_the_checker_composition():
    ui = DESKTOP / "ui"
    page = (ui / "index.html").read_text(encoding="utf-8")
    css = (ui / "style.css").read_text(encoding="utf-8")
    app = (ui / "app.js").read_text(encoding="utf-8")

    assert "Find the formulas that are quietly wrong." in page
    assert 'id="pick-edited"' in page
    assert "Choose a workbook" in page
    assert 'id="compare-toggle"' in page
    assert "Compare two versions" in page
    assert "Your file stays on this device." in page
    assert 'id="check"' in page
    assert "Check this workbook" in page
    assert 'class="worksheet"' in page
    assert "section.onboarding" in css
    assert "grid-template-columns: minmax(280px, 0.72fr) minmax(440px, 1.28fr)" in css
    assert "grid-template-columns: minmax(0, 1fr)" in css
    assert "@media (max-width: 1100px)" in css
    assert "$(\"check\").hidden = !chosen.edited;" in app
    assert "$(\"compare-toggle\").addEventListener" in app


def test_desktop_sales_illustration_matches_the_bundled_fixture():
    page = (DESKTOP / "ui" / "index.html").read_text(encoding="utf-8")
    assert "A2:A9" not in page or "D/E" not in page
    assert "B3:B10" in page
    assert "1,600" in page
    assert "B10 empty" in page
    assert "North total · Sales!E2" in page
    assert "2,400" in page


def test_the_app_has_no_network_access():
    config = json.loads(
        (DESKTOP / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    csp = config["app"]["security"]["csp"]
    sources = " ".join(part.split(None, 1)[1] for part in csp.split(";") if part.strip())
    assert "https:" not in sources and "http:" not in sources.replace("http://ipc.localhost", "")
    assert "*" not in sources
    capabilities = json.loads(
        (DESKTOP / "src-tauri" / "capabilities" / "default.json").read_text(encoding="utf-8")
    )
    assert capabilities["permissions"] == ["core:default", "dialog:allow-open"]
    cargo = (DESKTOP / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    assert "reqwest" not in cargo and "tauri-plugin-http" not in cargo


# Plugins that would let the app (or its windows) reach the network or read
# and write files beyond the workbooks the app side reads itself.
_FORBIDDEN_PLUGINS = ("http", "fs", "shell", "websocket", "upload", "updater", "sql", "persisted-scope", "deep-link")
_ALLOWED_PLUGINS = {"dialog", "notification", "opener", "single-instance"}


def test_no_plugin_grants_network_or_broad_file_access():
    tauri = DESKTOP / "src-tauri"
    cargo = (tauri / "Cargo.toml").read_text(encoding="utf-8")
    plugins = set(re.findall(r"^tauri-plugin-([a-z-]+)\s*=", cargo, re.MULTILINE))
    assert plugins <= _ALLOWED_PLUGINS, f"unexpected plugins: {sorted(plugins - _ALLOWED_PLUGINS)}"
    for crate in ("reqwest", "ureq", "hyper", "surf", "isahc", "attohttpc", "tungstenite"):
        assert not re.search(rf"^{crate}\s*=", cargo, re.MULTILINE), crate
    package = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))
    for name in {**package.get("dependencies", {}), **package.get("devDependencies", {})}:
        assert not any(name == f"@tauri-apps/plugin-{p}" for p in _FORBIDDEN_PLUGINS), name

    # The windows get the app's own commands and the open dialog, nothing
    # more: not the opener's URLs or paths, not files, not the network.
    capabilities = sorted((tauri / "capabilities").glob("*.json"))
    assert [c.name for c in capabilities] == ["default.json"]
    for capability in capabilities:
        granted = json.loads(capability.read_text(encoding="utf-8"))["permissions"]
        names = [g if isinstance(g, str) else g["identifier"] for g in granted]
        assert set(names) <= {"core:default", "dialog:allow-open"}, names
        assert all(isinstance(g, str) for g in granted), "no scoped permissions"

    config = json.loads((tauri / "tauri.conf.json").read_text(encoding="utf-8"))
    assert not set(config.get("plugins", {})) & set(_FORBIDDEN_PLUGINS)
    asset = config["app"]["security"].get("assetProtocol", {})
    assert not asset.get("enable"), "the asset protocol would let windows read files"


def test_a_lint_rule_that_stopped_stays_incomplete_in_the_combined_report(tmp_path):
    """A rule that stopped at the time limit on either version is incomplete in
    the one report, and none of its findings are shown: which are new can't
    be told."""
    subprocess.run(
        ["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True
    )
    script = tmp_path / "combine.mjs"
    script.write_text(
        f'import {{combine}} from "{(DESKTOP / "ui" / "report.js").as_uri()}";\n'
        """
const check = (id, status, detail = "") => ({id, label: id, status, required: id.startsWith("ERR"), detail});
const finding = (code, location, severity) => ({code, kind: "k", location, severity, explanation: "x"});
const compared = {outcome: "PASS", headline: "Checks passed.", findings: [], checks: [check("formulas_kept", "passed")], not_inspected: []};
const stoppedDetail = "Stopped after 10 s: the workbook is too large to finish this rule in time.";
const saved = {findings: [finding("ERR001", "S!B5", "blocking"), finding("ERR006", "S!C1", "blocking")],
  checks: [check("ERR001", "failed"), check("ERR006", "failed"), check("ERR007", "incomplete", stoppedDetail)], not_inspected: []};
const opened = {findings: [], checks: [check("ERR001", "incomplete", stoppedDetail), check("ERR006", "passed"), check("ERR007", "incomplete", stoppedDetail)], not_inspected: []};
const report = combine(compared, saved, opened);
console.log(JSON.stringify({outcome: report.outcome, checks: report.checks.map((c) => [c.id, c.status, c.detail]),
  findings: report.findings.map((f) => f.code)}));
"""
    )
    run = subprocess.run(["node", str(script)], check=True, capture_output=True, text=True)
    result = json.loads(run.stdout)
    stopped = "Stopped after 10 s: the workbook is too large to finish this rule in time."
    assert result["checks"] == [
        ["formulas_kept", "passed", ""],
        ["ERR001", "incomplete", stopped],  # stopped on the opened version
        ["ERR006", "failed", "1 finding in the saved workbook"],
        ["ERR007", "incomplete", stopped],
    ]
    assert result["findings"] == ["ERR006"]
    assert result["outcome"] == "FAIL"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_mac_excel_queries_only_running_pids_and_reports_unsaved_and_busy_books():
    """Exercise the actual JXA script against a read-only Excel double."""
    script = DESKTOP / "src-tauri" / "src" / "excel_macos.js"
    run = subprocess.run(
        ["node", "-"],
        input="""
const ObjC = {import() {}};
const apps = [];
const $ = {
  NSWorkspace: {sharedWorkspace: {frontmostApplication: {processIdentifier: 7}}},
  NSRunningApplication: {runningApplicationsWithBundleIdentifier() {
    return {count: apps.length, objectAtIndex: i => apps[i]};
  }}
};
const queried = [];
function Application(pid) {
  queried.push(pid);
  if (pid !== 7) throw Error("busy");
  return {
    activeWorkbook: {name: () => "Book1"},
    workbooks: () => [
      {name: () => "Book1", fullName: () => "Book1", readOnly: () => false},
      {name: () => "Å.xlsx", fullName: () => "https://example.org/Å.xlsx",
        path: () => "/Users/me/OneDrive", readOnly: () => true}
    ]
  };
}
"""
        + script.read_text(encoding="utf-8")
        + """
const empty = JSON.parse(run());
apps.push({processIdentifier: 7}, {processIdentifier: 8});
console.log(JSON.stringify({empty, open: JSON.parse(run()), queried}));
""",
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    result = json.loads(run.stdout)
    assert result["empty"] == []
    assert result["queried"] == [7, 8]
    first, busy = result["open"]
    assert first["front"] and busy["books"] is None
    unsaved, synced = first["books"]
    assert unsaved["active"] and unsaved["location"] == ""
    assert synced["read_only"] and synced["location"] == "/Users/me/OneDrive/Å.xlsx"
