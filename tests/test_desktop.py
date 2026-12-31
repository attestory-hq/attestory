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


def test_desktop_offers_open_workbooks_and_one_optional_folder():
    ui = DESKTOP / "ui"
    page = (ui / "index.html").read_text(encoding="utf-8")
    # Open spreadsheets share the folder's list and file screen.
    assert 'id="folder-rows"' in page and 'id="open-report"' in page
    assert 'id="preferences" hidden' in page
    assert 'type="file"' not in page
    for name in ("pause", "login", "alerts", "private", "quit"):
        assert f'id="{name}"' in page
    popover = (ui / "popover.html").read_text(encoding="utf-8")
    for name in ("open", "settings"):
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
        ["ERR006", "failed", "1 finding in the saved spreadsheet"],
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
  if (pid === 9) return {workbooks: () => null};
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
apps.push({processIdentifier: 7}, {processIdentifier: 8}, {processIdentifier: 9});
console.log(JSON.stringify({empty, open: JSON.parse(run()), queried}));
""",
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    result = json.loads(run.stdout)
    assert result["empty"] == []
    assert result["queried"] == [7, 8, 9]
    first, busy, closed = result["open"]
    assert closed["books"] == []
    assert first["front"] and busy["books"] is None
    unsaved, synced = first["books"]
    assert unsaved["active"] and unsaved["location"] == ""
    assert synced["read_only"] and synced["location"] == "/Users/me/OneDrive/Å.xlsx"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_mac_excel_with_no_workbook_open_is_answering_not_disconnected():
    """Excel 2016 for Mac with no workbook open can fail to list or count its
    workbooks ("can't get object", -1728) while it still answers. That is an
    empty Excel, not a silent one; a timeout or a refusal still is."""
    script = DESKTOP / "src-tauri" / "src" / "excel_macos.js"
    run = subprocess.run(
        ["node", "-"],
        input="""
const ObjC = {import() {}};
const pids = [7, 8, 9, 10];
const $ = {
  NSWorkspace: {sharedWorkspace: {frontmostApplication: {processIdentifier: 7}}},
  NSRunningApplication: {runningApplicationsWithBundleIdentifier() {
    return {count: pids.length, objectAtIndex: i => ({processIdentifier: pids[i]})};
  }}
};
const fail = number => { const e = Error("Apple event failed"); e.errorNumber = number; throw e; };
function Application(pid) {
  const answers = pid === 7 || pid === 9 || pid === 10;
  const list = () => fail(pid === 9 ? -1743 : -1728);
  const excel = {version: () => answers ? "16.16.27" : fail(-1712)};
  if (pid === 10) {
    excel.workbooks = () => null;
    Object.defineProperty(excel.workbooks, "length", {get: () => fail(-1728)});
  } else {
    excel.workbooks = list;
  }
  return excel;
}
"""
        + script.read_text(encoding="utf-8")
        + """
console.log(run());
""",
        encoding="utf-8",
        capture_output=True,
        check=True,
    )
    empty, timeout, denied, uncounted = json.loads(run.stdout)
    assert empty["books"] == []
    assert timeout["books"] is None
    assert denied["books"] is None
    assert uncounted["books"] == []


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
import {Cache, matchingReport} from "./ui/session.js";
const before = new Uint8Array(readFileSync(process.argv[2] + "/before.xlsx"));
const after = new Uint8Array(readFileSync(process.argv[2] + "/after.xlsx"));
const first = await checkSaved(null, before, {retain: true});
const fresh = await checkSaved(before, after);
const cached = await checkSaved(null, after, {previous: first.next, retain: true});
assert.deepEqual(cached.report, fresh.report);
assert.ok(cached.report.findings.some(f => f.kind === "formula_replaced"));
const again = await checkSaved(null, after, {previous: cached.next, retain: true});
const prior = new TextEncoder().encode(JSON.stringify({review: cached.review}));
assert.deepEqual(matchingReport(cached.next, again.next, prior).review, JSON.parse(JSON.stringify(cached.review)));
assert.equal(matchingReport(cached.next, first.next, prior), null);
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
assert.equal(messages.shift().early, "formula_replaced");
const {result, error} = messages.shift();
assert.equal(error, undefined);
assert.equal(result.outcome, fresh.report.outcome);
assert.ok(result.html.includes("receipt"));
assert.ok(result.next.length > 0);
// A warm worker must start a fresh comparison using the supplied snapshot.
await self.onmessage({data: {name: "after.xlsx", bytes: after, previous: result.next}});
assert.equal(messages.shift().phase, "Checking formulas…");
assert.equal(messages.shift().phase, "Comparing changes…");
const repeated = messages.shift().result;
assert.equal(repeated.review.edits,0);
assert.equal(repeated.review.items.some(i=>i.section==="new"),false);
""", encoding="utf-8", check=True,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_review_groups_suppression_resolution_and_navigation():
    subprocess.run(
        ["node", "--input-type=module", "-"], cwd=DESKTOP, text=True, check=True,
        input="""
import assert from "node:assert/strict";
import {buildReview, consolidate, describeReview, groupFindings, recognizeRestoration} from "./ui/review.js";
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
const valuesOnly = {...opening, formulas: 0, items: []};
assert.equal(describeReview(valuesOnly, new Set()).headline, "No formulas to check");
assert.notEqual(describeReview({...valuesOnly, incomplete: true}, new Set()).headline, "No formulas to check");
assert.equal(describeReview(opening,new Set()).problems.length,0);
assert.equal(describeReview(opening,new Set()).outcome,"FAIL");
assert.deepEqual(groupFindings(opening.items).map(g => g.rows.length),[1,2]);
const ignored = new Set([opening.items[0].signature]);
const same = buildReview(report, lint([f]), lint([f]), first, first);
assert.equal(describeReview(same, ignored).issues,0);
const inherited = describeReview(same, new Set());
// An error carried over keeps the workbook red; the edits themselves passed.
assert.equal(inherited.outcome, "FAIL");
assert.equal(inherited.comparedOutcome, "PASS");
assert.equal(describeReview(same, ignored).outcome, "PASS");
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
// The comparison and lint passes can report the same double count and
// pattern break with different codes. Keep one issue plus distinct evidence.
const observation = (kind,code,severity="review") => ({
  kind,code,severity,location,section:"new",signature:code,changed:true,
  from:"=SUM(A1:A4)",to:"=SUM(A1:A4)+A3",
});
const double = observation("cell_counted_twice","cell_counted_twice","blocking");
const observations = [observation(double.kind,"ERR002"),observation("inconsistent_with_neighbours","STR001"),
  double,observation("formula_changed","formula_changed"),
  observation("inconsistent_with_neighbours","inconsistent_with_neighbours")];
for (const items of [observations, observations.slice().reverse()]) {
  const rows = consolidate(items);
  assert.equal(rows.length,1);
  assert.equal(rows[0].severity,"blocking");
  assert.equal(rows[0].related.length,2);
  const result = describeReview({items,compared:true,edits:1},new Set());
  assert.equal(result.issues,1);
  assert.equal(result.problems.length,1);
}
assert.equal(consolidate([...observations,observation("other","ERR005")]).length,2);
assert.equal(consolidate([double,{...observations[0],section:"existing"}]).length,2);
assert.equal(consolidate([double,{...observations[0],to:"=SUM(B1:B3)"}]).length,2);
const previous = {items:[{...double,kind:"range_narrowed",from:"=SUM(A1:A5)",to:"=SUM(A1:A4)"}]};
const reverse = {compared:true,items:[{...observations[3],from:"=SUM(A1:A4)",to:"=SUM(A1:A5)"}]};
recognizeRestoration(reverse,previous);
assert.equal(reverse.items[0].section,"resolved");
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


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_desktop_shifted_range_alert_and_resolution(tmp_path):
    import xlsxwriter

    for version, region, result in [("ok", "A2:A5", 5600), ("bad", "A3:A6", 2400)]:
        with xlsxwriter.Workbook(tmp_path / f"{version}.xlsx") as workbook:
            sheet = workbook.add_worksheet("Sales")
            sheet.write_column("A2", ["North", "North", "South", "South", "South"])
            sheet.write_column("B2", [2400, 3200, 1200, 1800, 600])
            sheet.write_formula("E2", f'=SUMIFS(B2:B5,{region},"North")', None, result)
    subprocess.run(["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True)
    subprocess.run(
        ["node", "--input-type=module", "-", str(tmp_path)], cwd=DESKTOP, text=True, check=True,
        input="""
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {fullCheck} from "./ui/report.js";
import {describeReview, recognizeRestoration} from "./ui/review.js";
import {renderReview} from "./ui/review-view.js";
const run = (name, previous) => fullCheck(new Uint8Array(readFileSync(process.argv[2] + "/" + name + ".xlsx")),
  previous?.next, "Sales.xlsx");
const initial = await run("ok");
const bad = await run("bad", initial);
const alert = describeReview(bad.review, new Set());
assert.equal(alert.headline, "1 new issue");
assert.equal(alert.problems.length, 1);
assert.equal(alert.problems[0].location, "Sales!E2");
const html = renderReview({...bad,checkedLabel:"now"}, new Set(), [], true);
assert.ok(html.includes("Related observations"));
assert.ok(html.includes("<mark>A3</mark>:<mark>A6</mark>"));
assert.deepEqual(bad.review.items[0].results, [5600, 2400]);
assert.ok(!html.includes("make the ranges") && !html.includes("Check whether"));
const fixed = await run("ok", bad);
recognizeRestoration(fixed.review, bad.review);
const status = describeReview(fixed.review, new Set());
assert.equal(status.headline, "1 issue resolved");
assert.equal(fixed.review.items.filter(f => f.section === "resolved").length, 1);
assert.equal(status.issues, 0);
assert.equal(status.problems.length, 0);
""",
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_desktop_error_chains_and_quiet_opening():
    subprocess.run(["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True)
    subprocess.run(
        ["node", "--input-type=module", "-"], cwd=DESKTOP, check=True,
        input="""
import assert from "node:assert/strict";
import {circular} from "./ui/vendor/attestory-core.mjs";
import {errorReview} from "./ui/error-review.js";
import {buildReview,describeReview} from "./ui/review.js";
import {renderReview} from "./ui/review-view.js";
import {pack,unpack} from "./ui/session.js";
import {resultLabel} from "./ui/freshness.js";
const sheets = ["Input","Output"];
const cell = (formula,value="#REF!") => ({formula,value,value_type:"error"});
const snapshot = {sheets,cells:{
  "Output!A1":cell("=Input!A1+1"), "Output!A2":cell("=SUM(A1)"),
  "Input!A1":cell("=#REF!+2"), "Output!B1":cell("=IF(FALSE,A1,1/0)","#DIV/0!"),
  "Output!C1":cell('=IF(TRUE,A1,"#REF!")'), "Output!D1":cell("=A1+C1"),
  "Output!E1":cell("=VLOOKUP(9,A1:A2,1,FALSE)","#N/A"),
}};
const report = {checks:[],findings:[],direct_edits:[]};
const lint = {...report,checks:[{id:"ERR006",status:"failed"}],
 findings:Object.keys(snapshot.cells).map(location=>({code:"ERR006",kind:"error_shown",
 location,severity:"blocking",title:"Error"}))};
const current = errorReview(snapshot,lint);
const opening = buildReview(lint,current,null,null,snapshot);
const root = opening.items.find(i=>i.broken);
assert.equal(root.location,"Input!A1");
assert.deepEqual(root.affected,["Output!A1","Output!A2"]);
// Grouping changes how errors are shown, not the verdict: every saved error stays an error.
assert.ok(opening.items.every(i=>i.severity==="blocking"));
const status = describeReview(opening,new Set());
assert.equal(resultLabel(status),"Broken reference detected");
assert.equal(status.outcome,"FAIL");
// #N/A counts toward the verdict but never notifies (the opening check itself is silent in Rust).
const na = opening.items.find(i=>i.title==="Saved error · #N/A");
assert.equal(na.notify,false);
assert.ok(!status.problems.some(p=>p.location===na.location));
assert.equal(describeReview(opening,new Set([root.signature])).outcome,"FAIL");
assert.equal(describeReview(opening,new Set(opening.items.map(i=>i.signature))).outcome,"PASS");
const html = renderReview({review:{...opening, formulas:6}},new Set(),[],true);
assert.ok(html.includes("Dependent cells (2)") && html.includes('data-sheet="Output"'));
const prior = unpack(pack(snapshot,lint,current));
const same = buildReview(report,current,prior.reviewLint,prior.snapshot,snapshot);
assert.equal(describeReview(same,new Set()).outcome,"FAIL");
assert.equal(describeReview(same,new Set()).problems.length,0);
const edits = Object.keys(snapshot.cells).map(location=>({location,kind:"new_error",severity:"blocking"}));
const fresh = buildReview({...report,findings:edits},current,report,{sheets,cells:{}},snapshot);
const freshStatus = describeReview(fresh,new Set());
// One notification per root cause: the #REF! chain, the #DIV/0!, the other #REF! cells; not the #N/A.
assert.deepEqual(freshStatus.problems.map(p=>p.location),["Input!A1","Output!B1","Output!C1"]);
assert.equal(freshStatus.outcome,"FAIL");
// A new #N/A alone: an error in the verdict, with nothing to notify.
const onlyNa = {sheets,cells:{"Output!E1":snapshot.cells["Output!E1"]}};
const naLint = {...report,checks:[{id:"ERR006",status:"failed"}],
 findings:[{code:"ERR006",kind:"error_shown",location:"Output!E1",severity:"blocking",title:"Error"}]};
const naStatus = describeReview(buildReview(report,errorReview(onlyNa,naLint),report,{sheets,cells:{}},onlyNa),new Set());
assert.equal(naStatus.outcome,"FAIL");
assert.equal(naStatus.problems.length,0);
// The same #DIV/0! on a later save: still red, silent, and the edits themselves passed.
const divOnly = {sheets,cells:{"Output!B1":snapshot.cells["Output!B1"]}};
const divLint = {...report,checks:[{id:"ERR006",status:"failed"}],
 findings:[{code:"ERR006",kind:"error_shown",location:"Output!B1",severity:"blocking",title:"Error"}]};
const kept = errorReview(divOnly,divLint);
const carried = describeReview(buildReview(report,kept,kept,divOnly,divOnly),new Set());
assert.equal(carried.outcome,"FAIL");
assert.equal(carried.comparedOutcome,"PASS");
assert.equal(carried.headline,"No new issues · 1 error still open");
assert.equal(resultLabel(carried),"No new issues · 1 error still open");
assert.equal(carried.problems.length,0);
assert.deepEqual(circular({sheets,cells:{"Input!B9":{formula:"=SUM(B5:OFFSET(B9,-1,))"},
 "Input!C9":{formula:"=SUM(C5:C9)"}}}),[["Input!C9"]]);
""", encoding="utf-8",
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_reuse_requires_matching_complete_review_and_all_checker_inputs(tmp_path):
    import xlsxwriter

    for variant in ("original", "cached-value", "iterative", "date", "name", "style"):
        with xlsxwriter.Workbook(tmp_path / f"{variant}.xlsx", {"date_1904": variant == "date"}) as book:
            page = book.add_worksheet("Model")
            page.write_number(0, 0, 2, book.add_format({"num_format": "yyyy-mm-dd" if variant == "style" else "0"}))
            page.write_formula("B1", "=A1*2", None, 99 if variant == "cached-value" else 4)
            if variant == "name":
                book.define_name("Units", "=Model!$A$1")

    from zipfile import ZipFile

    with ZipFile(tmp_path / "original.xlsx") as src, ZipFile(tmp_path / "iterative.xlsx", "w") as dst:
        for entry in src.namelist():
            data = src.read(entry)
            if entry == "xl/workbook.xml":
                data = data.replace(b"<calcPr ", b'<calcPr iterate="1" ')
            dst.writestr(entry, data)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    subprocess.run(
        ["node", "--input-type=module", "-", str(tmp_path)], cwd=DESKTOP, text=True, check=True,
        input="""
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {fullCheck} from "./ui/report.js";
const read = name => new Uint8Array(readFileSync(process.argv[2] + "/" + name + ".xlsx"));
const first = await fullCheck(read("original"), null, "test");
const check = (name, hash, prior=first.next) => fullCheck(read(name), prior, "test", null, null, hash, null, true);
const hash = first.review.sha256;
assert.ok(hash);
assert.equal((await check("original", hash)).unchanged, true);
assert.ok((await check("original", "wrong")).review);
const incomplete = JSON.parse(new TextDecoder().decode(first.next));
incomplete.checks[0].status = "incomplete";
assert.ok((await check("original",hash,new TextEncoder().encode(JSON.stringify(incomplete)))).review);
for (const name of ["cached-value", "iterative", "date", "name", "style"]) {
  const result = await check(name,hash);
  assert.ok(result.review, name);
  assert.ok(result.review.timings.rules.ERR006 >= 0);
  // The iterative fixture stores the same sheet without compression.
  assert.equal(result.review.timings.reusedSheets, name === "name" ? 1 : 0);
}
globalThis.DecompressionStream = undefined;
const {inflateRawSync} = await import("node:zlib");
let calls = 0;
const decode = async bytes => {
  calls++;
  return new Uint8Array(inflateRawSync(bytes));
};
const original = await fullCheck(read("original"), null, "test", decode);
const coldCalls = calls;
calls = 0;
const renamed = await fullCheck(read("name"), original.next, "test", decode);
assert.equal(renamed.review.timings.reusedSheets, 1);
assert.equal(calls, coldCalls - 1);
assert.equal(renamed.review.timings.inflateCalls, calls);
""",
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_feedback_names_the_rule_never_the_workbook():
    subprocess.run(["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True)
    subprocess.run(
        ["node", "--input-type=module", "-"], cwd=DESKTOP, check=True, encoding="utf-8",
        input="""
import assert from "node:assert/strict";
import {feedbackEmail} from "./ui/vendor/attestory-core.mjs";
import {renderReview} from "./ui/review-view.js";
const read = url => { const u = new URL(url); return [u.pathname, u.searchParams.get("subject"), u.searchParams.get("body")]; };
const [to, subject, body] = read(feedbackEmail("false_alarm", {rule: "STR003", version: "Desktop 0.2.0", platform: "macOS"}));
assert.equal(to, "hello@getattestory.com");
assert.equal(subject, "Attestory feedback — False alarm (STR003)");
assert.ok(body.startsWith("Rule: STR003\\nVersion: Desktop 0.2.0\\nPlatform: macOS\\n"));
assert.ok(body.includes("What happened?") && body.includes("invented examples"));
// Only a rule code reaches the email: a sheet or cell name is dropped.
assert.equal(read(feedbackEmail("false_alarm", {rule: "Project Phoenix!B7"}))[1], "Attestory feedback — False alarm");
assert.ok(!read(feedbackEmail("false_alarm", {rule: "Project Phoenix!B7"}))[2].includes("Phoenix"));
assert.equal(read(feedbackEmail("general"))[1], "Attestory feedback");

const item = (over) => ({section: "new", code: "STR003", kind: "x", location: "Project Phoenix!B7", title: "Shifted range",
  severity: "review", signature: "s", text: "The formula uses a different range.", ...over});
const review = (items) => ({items, compared: true, stopped: [], formulas: 3, sheets: 1, checks: 3, coverage: [], excluded: []});
const found = renderReview({review: review([item(), item({code: "edit", section: "other", signature: null, location: "Project Phoenix!C1"})]), checkedLabel: "now"}, new Set(), [], true);
assert.equal(found.match(/data-feedback="false_alarm"/g).length, 1);
assert.ok(found.includes('data-rule="STR003"') && !/data-rule="[^"]*Phoenix/.test(found));
// Nothing else asks for feedback: a clean review asks nothing.
const clean = renderReview({review: review([]), checkedLabel: "now"}, new Set(), [], true);
assert.ok(!clean.includes("data-feedback"));
""",
    )


def test_desktop_opens_only_its_own_links():
    links = (DESKTOP / "src-tauri" / "src" / "links.rs").read_text(encoding="utf-8")
    app = (DESKTOP / "ui" / "app.js").read_text(encoding="utf-8")
    for url in re.findall(r'"(https://[^"]+)"', app):
        assert f'"{url}"' in links, url
