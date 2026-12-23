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


def test_monterey_webkit_can_load_checker_without_regex_lookbehind():
    # Older WebKit rejects the whole module before the window can start monitoring.
    source = (ROOT / "web" / "attestory-core.mjs").read_text(encoding="utf-8")
    assert "(?<!" not in source and "(?<=" not in source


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


def test_desktop_only_offers_checks_of_open_workbooks():
    ui = DESKTOP / "ui"
    page = (ui / "index.html").read_text(encoding="utf-8")
    assert 'id="active"' in page
    assert "Settings" not in page and "<input" not in page
    popover = (ui / "popover.html").read_text(encoding="utf-8")
    for name in ("pause", "login", "open", "quit"):
        assert f'id="{name}"' in popover
    assert "quiet" not in popover
    assert "Checking stops when you close" in page
    for name in ("pick-edited", "compare-toggle", "pinned-only", "check-section"):
        assert name not in page
    for script in ("app.js", "popover.js"):
        source = (ui / script).read_text(encoding="utf-8")
        for action in ("read_workbook", "take_check_request", "data-pin", "drag-drop", 'invoke("pin"'):
            assert action not in source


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
    assert capabilities["permissions"] == ["core:default"]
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

    # The windows get the app's own commands, nothing
    # more: not the opener's URLs or paths, not files, not the network.
    capabilities = sorted((tauri / "capabilities").glob("*.json"))
    assert [c.name for c in capabilities] == ["default.json"]
    for capability in capabilities:
        granted = json.loads(capability.read_text(encoding="utf-8"))["permissions"]
        names = [g if isinstance(g, str) else g["identifier"] for g in granted]
        assert set(names) <= {"core:default"}, names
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


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_memory_snapshot_matches_two_workbook_check_and_evicts(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append([5, 10, "=A1+B1", "test"])
    sheet.append([7, 8, "=A2+B2", "text"])
    book.save(tmp_path / "before.xlsx")
    sheet["C1"] = 42
    sheet["D2"] = "changed"
    book.save(tmp_path / "after.xlsx")
    subprocess.run(["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True)
    subprocess.run(
        ["node", "--input-type=module", "-", str(tmp_path)], cwd=DESKTOP,
        input="""
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {checkSaved} from "./ui/report.js";
import {Cache} from "./ui/session.js";
const before = new Uint8Array(readFileSync(process.argv[2] + "/before.xlsx"));
const after = new Uint8Array(readFileSync(process.argv[2] + "/after.xlsx"));
const first = await checkSaved(null, before, {retain: true});
const fresh = await checkSaved(before, after);
const cached = await checkSaved(null, after, {previous: first.next, retain: true});
assert.deepEqual(cached.report, fresh.report);
assert.ok(cached.report.findings.some(f => f.kind === "formula_replaced"));
const again = await checkSaved(null, after, {previous: cached.next});
assert.equal(again.report.direct_edits.length, 0);
const store = new Cache(first.next.length);
assert.ok(store.set("one", first.next));
assert.ok(store.set("two", first.next));
assert.equal(store.get("one"), undefined);
assert.equal(store.bytes, first.next.length);
store.forget("two");
assert.equal(store.bytes, 0);
assert.equal(store.set("big",new Uint8Array(first.next.length + 1)), false);
assert.equal(store.bytes, 0);

// Exercise the older WebKit bridge without needing Excel on CI.
const {inflateRawSync} = await import("node:zlib");
globalThis.DecompressionStream = undefined;
const messages = [];
globalThis.self = {
  postMessage(message) {
    if (message.inflate) {
      const inflated = new Uint8Array(inflateRawSync(new Uint8Array(message.inflate)));
      queueMicrotask(() => self.onmessage({data: {inflated: inflated.buffer}}));
    } else messages.push(message);
  },
};
await import("./ui/check-worker.js");
assert.equal(messages.shift().ready, true);
await self.onmessage({data: {name: "after.xlsx", bytes: after, previous: first.next}});
assert.equal(messages.shift().phase, "Checking formulas…");
assert.equal(messages.shift().phase, "Comparing changes…");
const {result, error} = messages.shift();
assert.equal(error, undefined);
assert.equal(result.outcome, fresh.report.outcome);
assert.ok(result.html.includes("receipt"));
assert.ok(result.next.length > 0);
""", encoding="utf-8", check=True,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_review_groups_suppression_resolution_and_navigation():
    subprocess.run(
        ["node", "--input-type=module", "-"], cwd=DESKTOP, text=True, check=True,
        input="""
import assert from "node:assert/strict";
import {buildReview, describeReview, groupFindings} from "./ui/review.js";
import {renderReview} from "./ui/review-view.js";
const location = "Plan!Q1!A1";
const f = {code:"ERR006", location, severity:"blocking", title:"Error", explanation:"<script>bad</script>"};
const warning = {...f, code:"STR001", severity:"review", title:"Pattern", location:"Plan!Q1!B1"};
const warnings = [warning, {...warning,location:"Plan!Q1!B2"}];
const snapshot = formula => ({sheets:["Plan!Q1"], cells:{[location]:{formula}}});
const lint = findings => ({findings, checks:[{id:"ERR006",status:"passed"}]});
const report = {findings:[],direct_edits:[],checks:[],outcome:"PASS"};
const first = snapshot("=1/0");
const opening = buildReview(report, lint([f,...warnings]), null, null, first);
assert.equal(describeReview(opening,new Set()).problems.length,0);
assert.equal(describeReview(opening,new Set()).outcome,"FAIL");
assert.deepEqual(groupFindings(opening.items).map(g => g.rows.length),[1,2]);
const ignored = new Set([opening.items[0].signature]);
const same = buildReview(report, lint([f]), lint([f]), first, first);
assert.equal(describeReview(same, ignored).issues,0);
const inherited = describeReview(same, new Set());
assert.equal(inherited.outcome, "PASS");
assert.equal(inherited.issues, 1);
assert.equal(inherited.problems.length, 0);
assert.equal(same.items[0].section, "existing");
const spill = {...f, code:"ERR004", kind:"spill_blocked"};
const generic = {...f, code:undefined, kind:"new_error"};
const blocked = buildReview({...report, outcome:"FAIL", findings:[generic]},
  lint([spill]), lint([]), first, snapshot("=SEQUENCE(3)"));
assert.deepEqual(blocked.items.map(i => i.code), ["ERR004"]);
assert.equal(describeReview(blocked,new Set()).problems.length, 1);
assert.equal(describeReview(blocked,new Set()).outcome, "FAIL");
const changed = buildReview(report, lint([f]), lint([f]), first, snapshot("=2/0"));
const status = describeReview(changed, ignored);
assert.equal(status.problems.length,1);
assert.equal(status.outcome,"FAIL");
const resolved = buildReview(report, lint([]), lint([f]), first, snapshot("=2/1"));
assert.equal(resolved.items[0].section,"resolved");
const stopped = buildReview(report,{findings:[],checks:[{id:"ERR006",status:"incomplete"}]},lint([f]),first,first);
assert.equal(stopped.items.length,0);
assert.equal(describeReview(stopped,ignored).outcome,"INCOMPLETE");
const loop = {...f, kind:"circular_reference", code:"ERR007", locations:[location,"Plan!Q1!A2"]};
const stale = {...f, code:undefined, kind:"result_out_of_date", location:"Plan!Q1!A2"};
const repeat = buildReview({...report,findings:[stale]},lint([loop]),lint([loop]),first,first);
assert.equal(repeat.items.length, 1);
assert.equal(repeat.items[0].section, "existing");
assert.equal(describeReview(repeat,new Set()).problems.length,0);
const html = renderReview({review:{...changed,formulas:1,ms:10}, html:"", checkedLabel:"now"},ignored,[],true);
assert.ok(html.includes("=1/0") && html.includes("=2/0"));
assert.ok(html.includes('data-sheet="Plan!Q1"') && html.includes('data-cell="A1"'));
assert.ok(!html.includes("<script>"));
""",
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_jump_to_cell_matches_complete_open_path_and_preserves_sheet_spaces():
    script = DESKTOP / "src-tauri" / "src" / "excel_macos.js"
    subprocess.run(
        ["node", "-"], text=True, check=True,
        input="""
const assert = require("node:assert/strict");
const ObjC = {import() {}};
const $ = {NSWorkspace:{sharedWorkspace:{frontmostApplication:{processIdentifier:7}}},
  NSRunningApplication:{runningApplicationsWithBundleIdentifier(){
    return {count:1,objectAtIndex(){return {processIdentifier:7}}};
  }}};
const selected = [];
function Application() {
  return {
    workbooks: () => ["/a", "/b"].map(folder => ({
      name: () => "Plan.xlsx", fullName: () => folder + "/Plan.xlsx",
      worksheets:{byName(name){return {name:()=>name,ranges:{byName:cell=>[folder,name,cell]}}}}
    })),
    goto({reference}){selected.push(reference)}, activate(){}
  };
}
""" + script.read_text(encoding="utf-8") + """
assert.equal(run(["/missing/Plan.xlsx","Cash ","H12"]),"missing");
assert.equal(run(["/b/Plan.xlsx","Cash ","H12"]),"selected");
assert.deepEqual(selected,[["/b","Cash ","H12"]]);
""",
    )
