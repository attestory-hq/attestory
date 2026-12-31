"""The optional folder uses the same portable comparison, never the active-save overlay."""
import json
import shutil
import subprocess
from pathlib import Path

import openpyxl
import pytest

from attestory.core import audit_files

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_folder_compares_finished_files(tmp_path):
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    cases = {}
    for action in ("original", "typed", "assumption", "extend", "insert", "same", "existing", "hostile"):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Sales"
        sheet.append(["Year", "Price", "Units", "Total"])
        for year in range(2024, 2030 if action == "extend" else 2028):
            row = year - 2022
            sheet.append([year, 5, 8, f"=B{row}*C{row}"])
        sheet["A10"] = "<svg onload=alert(1)>"
        if action == "hostile":
            sheet["D4"] = "<svg onload=alert(1)>"
        if action == "typed":
            sheet["D4"] = 40
        if action == "assumption":
            sheet["B4"] = 15
        if action == "insert":
            sheet.insert_rows(3)
            for row in (4, 5, 6):
                sheet[f"D{row}"] = f"=B{row}*C{row}"
        if action == "existing":
            sheet["B2"] = "#DIV/0!"
        path = tmp_path / f"{action}.xlsx"
        book.save(path)
        cases[action] = str(path)
    script = """
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compareFolder, folderSummary} from './ui/folder-report.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const results = {};
for (const name of Object.keys(files)) {
  const {report, html, summary} = await compareFolder(read("original"), read(name), true);
  assert(!html.includes("<svg onload="));
  assert.doesNotMatch(html, /PASS|FAIL|failure threshold/);
  if (summary.review && !summary.blocking) assert.match(html, /worth reviewing/);
  if (name === "same") assert.match(html, /No changes since your last review/);
  if (name === "hostile") assert(html.includes("&lt;svg"));
  if (name === "typed") {
    assert.match(html, /possible mistake/);
    assert.equal(summary.alerts.length, 1);
    assert.equal(summary.alerts[0].location,"Sales!D4");
    const partial = folderSummary({...report, checks:[{status:"incomplete"}]});
    assert(!partial.complete && partial.alerts.length === 0);
  }
  if (["insert","extend","assumption","same"].includes(name)) assert.equal(summary.alerts.length,0);
  results[name] = report;
}
// Exercise both older WebKit paths with the same compressed workbooks.
const {inflateRawSync} = await import("node:zlib");
const {relayInflate} = await import("./ui/inflate.js");
globalThis.DecompressionStream = undefined;
let calls = 0;
const invoke = async (command, bytes) => {
  assert.equal(command, "inflate_entry");
  calls++;
  return Uint8Array.from(inflateRawSync(new Uint8Array(bytes))).buffer;
};
globalThis.window = {__TAURI__: {core: {invoke}}};
const fallback = await compareFolder(read("original"), read("typed"), true);
assert.deepEqual(fallback.report, results.typed);
const first = calls;
assert(first > 0);
const messages = [];
const worker = {postMessage: data => queueMicrotask(() => self.onmessage({data}))};
globalThis.self = {postMessage(data) {
  if (data.inflate) relayInflate(worker, data.inflate, invoke);
  else messages.push(data);
}};
await import("./ui/folder-worker.js");
assert(messages.shift().ready);
await self.onmessage({data: {original: read("original"), edited: read("typed"), show: true}});
const reply = messages.shift();
assert.deepEqual(reply.summary, fallback.summary);
assert.equal(reply.html, fallback.html);
// The worker reuses identical ZIP parts across the two workbook reads.
assert(calls > first && calls < 2 * first);
process.stdout.write(JSON.stringify(results));
"""
    out = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(cases)],
                         cwd=DESKTOP, check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    for key, js in json.loads(out.stdout).items():
        py = audit_files(Path(cases["original"]).read_bytes(), Path(cases[key]).read_bytes()).to_dict()
        for field in ("outcome", "headline", "findings"):
            assert js[field] == py[field], (key, field)


def test_one_folder_and_no_arbitrary_path_commands():
    ui = (DESKTOP / "ui/index.html").read_text(encoding="utf-8")
    for action in ("watch-folder", "change-folder", "stop-folder"):
        assert f'id="{action}"' in ui
    assert 'type="file"' not in ui
    assert "Nothing is uploaded" in ui
    commands = (DESKTOP / "src-tauri/src/folder.rs").read_text(encoding="utf-8")
    for command in commands.split("#[tauri::command]")[1:]:
        assert "path:" not in command.split("{", 1)[0].lower()


def test_extended_period_and_changed_inputs(tmp_path):
    """Allow a final-period move only with evidence. Always show actual input edits."""
    cases = {}
    for mode in ("original", "blank", "zero", "missing", "wrong", "overwrite", "gap", "inputs", "constant", "fixed"):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Plan"
        periods = 5 if mode in {"original", "inputs"} else 7
        for i in range(periods):
            col = chr(66 + i)
            sheet[col + "1"] = i + 1
            sheet[col + "2"] = 100 + i
            sheet[col + "3"] = f"={col}2*2"
            sheet[col + "5"] = f"=SUM({col}3:{col}4)"
            if i == periods - 1 and mode != "missing":
                sheet[col + "4"] = f"={col}3*10"
        if mode == "constant":
            sheet["H4"] = "=10"
        if mode == "fixed":
            sheet["H4"] = "=$F$3*10"
        if mode == "zero":
            sheet["F4"] = 0
        if mode == "overwrite":
            sheet["F4"] = 100
        if mode == "wrong":
            sheet["H4"] = "=H3*11"
        if mode == "gap":
            sheet["G1"] = 9
        sheet["A6"] = f"=SUM(B5:{col}5)"
        inputs = book.create_sheet("Key inputs")
        for n in range(1, 6):
            inputs[f"B{n}"] = n + (10 if mode == "inputs" else 0)
        sheet["B7"] = "=SUM('Key inputs'!$B$1:$B$3)+'Key inputs'!B4"
        path = tmp_path / f"{mode}.xlsx"
        book.save(path)
        cases[mode] = str(path)
    original = Path(cases["original"]).read_bytes()
    reports = {k: audit_files(original, Path(v).read_bytes()).to_dict() for k, v in cases.items()}
    # A typo in a new period header ("gap") doesn't stop the formula being a move.
    for mode, kind in (("blank", "formula_removed"), ("zero", "formula_replaced"), ("gap", "formula_removed")):
        assert reports[mode]["outcome"] == "PASS"
        assert any(f["kind"] == kind and f["severity"] == "review" and f.get("detail") == "moved"
                   for f in reports[mode]["findings"])
    for mode in ("missing", "wrong", "overwrite", "constant", "fixed"):
        assert reports[mode]["outcome"] == "FAIL"
    if not shutil.which("node"):
        pytest.skip("needs Node 22")
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {compareFolder} from './ui/folder-report.js';
import {readWorkbook} from './ui/vendor/attestory-core.mjs';
import {buildReview,describeReview} from './ui/review.js';
import {renderReview} from './ui/review-view.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const results = {};
for (const name of Object.keys(files)) {
  const {report, html, summary} = await compareFolder(read("original"), read(name), true);
  if (["blank","zero","inputs"].includes(name)) assert.equal(summary.alerts.length,0);
  if (name === "inputs") {
    assert.match(summary.text,/4 inputs changed/);
    assert(html.includes("Changed inputs"));
    assert.match(html, /No new formula errors detected/);
    const lint = {findings:[],checks:[]};
    const review = buildReview(report,lint,lint,await readWorkbook(read("original")),await readWorkbook(read(name)));
    assert.equal(review.items.filter(i=>i.section==="inputs").length,4);
    assert.equal(describeReview(review,new Set()).issues,0);
    review.formulas = Object.values((await readWorkbook(read(name))).cells).filter(c=>c.formula).length;
    assert(renderReview({review},new Set(),[],false).includes("Changed inputs"));
  }
  results[name] = report;
}
process.stdout.write(JSON.stringify(results));
"""
    out = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(cases)],
                         cwd=DESKTOP, check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    for name, js in json.loads(out.stdout).items():
        for field in ("outcome", "headline", "findings"):
            assert js[field] == reports[name][field], (name, field)


def test_unrelated_dynamic_reference_is_not_proof_of_a_dependency(tmp_path):
    from test_js_parity import _cache, _save

    files = {}
    for name, edits in {
        "original": {}, "amount": {"F9": 5}, "text": {"F8": "400"},
        "actual": {"B1": 1250}, "used_text": {"F8": "400", "G1": "=SUM(F5:F9)"},
    }.items():
        book = openpyxl.Workbook()
        cells = {"B1": 1250000, "B2": "=B1*2", "Z9": '=INDIRECT("B1")',
                 "F5": 88, "F6": 994, "F7": 12, "F9": 5000, **edits}
        for address, value in cells.items():
            book.active[address] = value
        path = tmp_path / f"{name}.xlsx"
        path.write_bytes(_cache(_save(book), {"Z9": cells["B1"]}))
        files[name] = str(path)
    expected = {}
    for name, path in files.items():
        report = audit_files(Path(files["original"]).read_bytes(), Path(path).read_bytes()).to_dict()
        assert report["outcome"] == ("FAIL" if name in {"actual", "used_text"} else "PASS"), name
        expected[name] = [report["outcome"], report["findings"]]
    if not shutil.which("node"):
        pytest.skip("needs Node 22")
    script = """
import {readFileSync} from 'node:fs';
import {audit,readWorkbook} from './web/attestory-core.mjs';
const files = JSON.parse(process.argv[1]);
const read = name => readWorkbook(new Uint8Array(readFileSync(files[name])));
const original = await read("original"), results = {};
for (const name of Object.keys(files)) {
  const report = audit(original,await read(name));
  results[name] = [report.outcome, report.findings];
}
process.stdout.write(JSON.stringify(results));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                            cwd=DESKTOP.parent, check=True, capture_output=True, text=True, encoding="utf-8")
    assert json.loads(result.stdout) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_inserting_a_row_does_not_reannounce_existing_errors(tmp_path):
    for mode in ("old", "moved", "extra"):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Operations"
        for i in range(1, 19):
            sheet.append([f"Line {i}", i if i != 9 else "#DIV/0!", i * 3, i * 4])
        if mode != "old":
            sheet.insert_rows(4)
            sheet["A4"] = "Extra"
            sheet["B4"] = "#DIV/0!" if mode == "extra" else 41
        book.save(tmp_path / f"{mode}.xlsx")
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import assert from 'node:assert/strict';
import {fullCheck} from './ui/report.js';
import {describeReview} from './ui/review.js';
import {readFileSync} from 'node:fs';
const check = (name, prev) => fullCheck(
  new Uint8Array(readFileSync(process.argv[1]+'/'+name+'.xlsx')), prev,'demo.xlsx');
const base = await check('old',null);
for (const name of ['moved','extra']) {
  const {review} = await check(name,base.next);
  const status = describeReview(review,new Set());
  assert.equal(status.outcome,'FAIL');
  assert.deepEqual(status.problems.map(p=>p.location),name==='extra'?['Operations!B4']:[]);
  assert(!review.items.some(f=>f.section==='resolved'));
}
"""
    subprocess.run(["node", "--input-type=module", "-e", script, str(tmp_path)], cwd=DESKTOP, check=True)


@pytest.mark.parametrize("formula", ["=10", "=$F$3*10"])
def test_an_unrelated_copy_is_not_evidence_of_relocation(formula):
    from test_js_parity import _save

    def version(years):
        book = openpyxl.Workbook()
        sheet = book.active
        for i in range(years):
            sheet.cell(1, i + 2, 2025 + i)
            sheet.cell(3, i + 2, 200)
        sheet.cell(4, years + 1, formula)
        return _save(book)

    report = audit_files(version(5), version(7))
    assert any(f.kind == "formula_removed" and f.severity == "blocking" for f in report.findings)


def _revenue(inserted: int = 0, typed: tuple = (), new_line: str | None = None) -> dict:
    """Twenty lines of units times price. ``inserted`` lines go in above line
    5, as Excel inserts them, formulas included. ``typed`` names original
    lines whose total is overwritten with a number; ``new_line`` gives the
    last inserted line's total a formula of its own, so a second inserted
    line goes in above it."""
    sheet = {"A1": "Line", "B1": "Units", "C1": "Price", "F1": "Total"}
    row = 1
    for line in range(2, 22):
        if line == 5:
            for extra in range(inserted):
                row += 1
                formula = new_line if new_line and extra == inserted - 1 else f"=B{row}*C{row}"
                sheet.update({f"A{row}": f"Added {extra + 1}", f"B{row}": 3, f"C{row}": 7,
                              f"F{row}": formula.format(row=row)})
        row += 1
        sheet.update({f"A{row}": f"Line {line}", f"B{row}": line, f"C{row}": 10,
                      f"F{row}": 500 if line in typed else f"=B{row}*C{row}"})
    sheet[f"F{row + 2}"] = f"=SUM(F2:F{row})"
    return {"Revenue": sheet}


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_a_problem_that_moves_alerts_once(tmp_path):
    """An alert is remembered by its rule and the original cell it is about:
    inserting a line above an alerted problem must not alert again, and a
    second, different problem must."""
    from test_core_layout import _book

    saves = {
        "original": _revenue(),
        "alerted": _revenue(typed=(12,)),
        "moved": _revenue(inserted=1, typed=(12,)),
        "moved_twice": _revenue(inserted=2, typed=(12,)),
        "second": _revenue(inserted=1, typed=(12, 15)),
        # A broken formula on a new line, then one more line above it.
        "new_line": _revenue(inserted=1, new_line="=B{row}*C{row}/0"),
        "new_line_moved": _revenue(inserted=2, new_line="=B{row}*C{row}/0"),
    }
    cached = {"new_line": {"Revenue": {"F5": "#DIV/0!"}},
              "new_line_moved": {"Revenue": {"F6": "#DIV/0!"}}}
    files = {}
    for name, cells in saves.items():
        path = tmp_path / f"{name}.xlsx"
        path.write_bytes(_book(cells, cached.get(name)))
        files[name] = str(path)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import {readFileSync} from 'node:fs';
import {compareFolder} from './ui/folder-report.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const out = {};
for (const name of Object.keys(files)) {
  const {summary} = await compareFolder(read("original"), read(name));
  out[name] = summary.alerts.map(a => [a.key, a.location]);
}
process.stdout.write(JSON.stringify(out));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                            cwd=DESKTOP, check=True, capture_output=True, text=True, encoding="utf-8")
    alerts = json.loads(result.stdout)
    keys = {name: {key for key, _ in found} for name, found in alerts.items()}
    assert [at for _, at in alerts["alerted"]] == ["Revenue!F12"]
    assert [at for _, at in alerts["moved"]] == ["Revenue!F13"]
    assert keys["moved"] == keys["moved_twice"] == keys["alerted"]
    assert len(keys["second"]) == 2 and keys["alerted"] < keys["second"]
    # The error also reaches the total, which is an original cell.
    # The cell that now shows #DIV/0! is seen on opening: the other one first.
    assert [at for _, at in alerts["new_line"]] == ["Revenue!F24", "Revenue!F5"]
    assert [at for _, at in alerts["new_line_moved"]] == ["Revenue!F25", "Revenue!F6"]
    assert keys["new_line_moved"] == keys["new_line"]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_the_list_says_a_moved_formula_moved(tmp_path):
    from test_core_layout import _book
    from test_moved_columns import fixed_alone, fixed_with_sibling

    files = {}
    for name, (before, after) in {"moved": fixed_with_sibling(), "typed": fixed_alone()}.items():
        for suffix, cells in (("before", before), ("after", after)):
            path = tmp_path / f"{name}.{suffix}.xlsx"
            path.write_bytes(_book(cells))
            files[f"{name}.{suffix}"] = str(path)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import {readFileSync} from 'node:fs';
import {compareFolder} from './ui/folder-report.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const out = {};
for (const name of ["moved", "typed"]) {
  const {summary, screen} = await compareFolder(read(name + ".before"), read(name + ".after"), true);
  out[name] = [summary.text, screen.mistakes.map(m => m.name + ": " + m.sentence)];
}
process.stdout.write(JSON.stringify(out));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                            cwd=DESKTOP, check=True, capture_output=True, text=True, encoding="utf-8")
    # The list says what happened in one sentence; the file's screen names the cell.
    assert json.loads(result.stdout) == {
        "moved": ["Formula moved and changed · Fee (Plan!F4)", []],
        "typed": ["Plan · F4 — A formula was replaced by a number", ["Fee: A formula was replaced by a number"]],
    }


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_a_folder_alert_carries_the_open_workbook_key(tmp_path):
    """The open-workbook check saves its alert keys in the folder index, so
    the folder comparison of the same save, after a restart, must recognize
    them: each folder alert also carries that check's key."""
    from test_core_layout import _book

    saves = {"original": _revenue(), "alerted": _revenue(typed=(12,)),
             "moved": _revenue(inserted=1, typed=(12,))}
    files = {}
    for name, cells in saves.items():
        path = tmp_path / f"{name}.xlsx"
        path.write_bytes(_book(cells))
        files[name] = str(path)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {fullCheck} from './ui/report.js';
import {describeReview} from './ui/review.js';
import {compareFolder} from './ui/folder-report.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const base = await fullCheck(read("original"), null, "Revenue.xlsx");
for (const name of ["alerted", "moved"]) {
  const {review} = await fullCheck(read(name), base.next, "Revenue.xlsx");
  const open = describeReview(review, new Set()).problems.map(p => p.key);
  const {summary} = await compareFolder(read("original"), read(name));
  assert.equal(open.length, 1);
  assert.deepEqual(summary.alerts.map(a => a.open_key), open, name);
  assert.notEqual(summary.alerts[0].key, open[0]);
}
"""
    subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                   cwd=DESKTOP, check=True)


def _assumptions(growth: float = 0.065, label: str = "Revenue growth", extra: dict | None = None) -> dict:
    sheet = {"A1": "Assumption", "B1": 2026, "C1": 2027}
    names = ["Price increase", "Volume growth", label, "Tax rate"]
    for row, name in enumerate(names, start=23):
        sheet[f"A{row}"] = name
        sheet[f"B{row}"] = 0.05
        sheet[f"C{row}"] = growth if row == 25 else 0.04
    for row in range(2, 23):
        sheet[f"A{row}"], sheet[f"B{row}"], sheet[f"C{row}"] = f"Item {row}", 1, 1
    sheet["F40"] = 5  # a number with no label
    sheet["E2"] = "=SUM(C2:C26)+F40"
    sheet.update(extra or {})
    return {"Assumptions": sheet}


def _folder_texts(tmp_path, pairs: dict) -> dict:
    from test_core_layout import _book

    files = {}
    for name, (before, after) in pairs.items():
        for suffix, cells in (("before", before), ("after", after)):
            path = tmp_path / f"{name}.{suffix}.xlsx"
            path.write_bytes(_book(cells))
            files[f"{name}.{suffix}"] = str(path)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import {readFileSync} from 'node:fs';
import {compareFolder} from './ui/folder-report.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const names = [...new Set(Object.keys(files).map(k => k.split(".")[0]))];
const out = {};
for (const name of names) {
  const {summary, html} = await compareFolder(read(name + ".before"), read(name + ".after"), true);
  out[name] = {text: summary.text, alerts: summary.alerts, html};
}
process.stdout.write(JSON.stringify(out));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                            cwd=DESKTOP, check=True, capture_output=True, text=True, encoding="utf-8")
    return json.loads(result.stdout)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_changes_are_named_by_their_row_and_column(tmp_path):
    long_label = "Revenue growth for the consolidated group excluding acquisitions"
    out = _folder_texts(tmp_path, {
        "named": (_assumptions(), _assumptions(0.07)),
        "renamed": (_assumptions(), _assumptions(0.07, "Sales growth")),
        "unnamed": (_assumptions(), _assumptions(extra={"F40": 6})),
        "hostile": (_assumptions(), _assumptions(0.07, "<svg onload=alert(1)>")),
        "long": (_assumptions(), _assumptions(0.07, long_label)),
        "typed": (_revenue(), _revenue(inserted=1, typed=(12,))),
    })
    # The newer version's labels; the saved values, as today.
    assert out["named"]["text"] == "Revenue growth, 2027: 0.065 → 0.07 (Assumptions!C25)"
    assert out["renamed"]["text"] == "Sales growth, 2027: 0.065 → 0.07 (Assumptions!C25)"
    assert "Revenue growth, 2027" in out["named"]["html"]
    # No clear label: the address only, never a guess.
    assert out["unnamed"]["text"] == "Assumptions!F40: 5 → 6"
    # Labels come from workbooks: escaped and shortened.
    assert "<svg" not in out["hostile"]["html"] and "&lt;svg onload" in out["hostile"]["html"]
    # Cut at a word, not inside one.
    assert out["long"]["text"] == "Revenue growth for the consolidated…, 2027: 0.065 → 0.07 (Assumptions!C25)"
    # A possible mistake: the list and the notification.
    assert out["typed"]["text"] == "Revenue · F13 — A formula was replaced by a number"
    assert out["typed"]["alerts"][0]["title"] == "A formula was replaced by a number"
    assert out["typed"]["alerts"][0]["place"] == "Line 12, Total (Revenue!F13)"
    assert out["typed"]["alerts"][0]["location"] == "Revenue!F13"


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_the_folder_report_reads_in_order_with_its_own_words(tmp_path):
    before = _revenue()
    after = _revenue(typed=(12,))
    after["Revenue"]["B3"] = 40  # a changed input
    after["Revenue"]["F20"] = "=-B20*C20"  # a sign flipped: worth reviewing
    review_after = _revenue()
    review_after["Revenue"]["B3"] = 40
    review_after["Revenue"]["F20"] = "=-B20*C20"
    out = _folder_texts(tmp_path, {"all": (before, after), "review": (before, review_after)})
    html = out["all"]["html"]
    order = [html.index(text) for text in (
        "1 possible mistake", "Possible mistake", "Changed inputs", "Worth reviewing")]
    assert order == sorted(order), order
    assert ">error<" not in html.lower() and ">warning<" not in html.lower()
    # The changed input is listed once, not again under "Other changes".
    assert html.count("Revenue!B3") == 1
    assert "Possible mistake" not in out["review"]["html"]
    assert "Worth reviewing" in out["review"]["html"]
    # The browser checker and the CLI keep their words.
    script = """
import {receiptBody} from './ui/vendor/attestory-core.mjs';
const f = (severity) => ({kind:"formula_changed", severity, location:"A!B1", title:"t", explanation:"e"});
const report = {outcome:"FAIL", headline:"h", findings:[f("blocking"), f("review")], checks:[], not_inspected:[]};
process.stdout.write(receiptBody(report));
"""
    plain = subprocess.run(["node", "--input-type=module", "-e", script], cwd=DESKTOP,
                           check=True, capture_output=True, text=True, encoding="utf-8").stdout
    assert ">error<" in plain and ">warning<" in plain


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")
def test_the_first_look_counts_possible_mistakes_only(tmp_path):
    """The first scan's lint of each starting copy: only possible mistakes
    count, in one short sentence. Warnings are never mentioned. A problem
    found there existed before: a later unrelated save doesn't alert."""
    from test_core_layout import _book

    lines = {f"A{r}": f"Line {r}" for r in range(2, 16)}
    refs = {"Plan": {"A1": "Item", "B1": "Total", **lines, **{f"B{r}": f"=C{r}*2" for r in range(2, 16)}}}
    cached_refs = {"Plan": {f"B{r}": "#REF!" for r in range(2, 16)}}
    saved = {"Plan": {**refs["Plan"], "D1": "Note", "D2": 5}}
    warnings = {"Plan": {"A1": "Item", "A2": "Rate", "B2": "=VLOOKUP(A2,C2:D3,2,FALSE)"}}
    mixed = {"Plan": {"A1": "Item", "A2": "x", "B2": "=C2/0", "B3": "=C3*2"}}
    files = {}
    for name, cells, cached in (("refs", refs, cached_refs), ("saved", saved, cached_refs),
                                ("warnings", warnings, {"Plan": {"B2": "#N/A"}}),
                                ("mixed", mixed, {"Plan": {"B2": "#DIV/0!", "B3": "#REF!"}})):
        path = tmp_path / f"{name}.xlsx"
        path.write_bytes(_book(cells, cached))
        files[name] = str(path)
    subprocess.run(["node", "scripts/sync-core.mjs"], cwd=DESKTOP, check=True)
    script = """
import {readFileSync} from 'node:fs';
import {compareFolder, lintFolder} from './ui/folder-report.js';
const files = JSON.parse(process.argv[1]);
const read = name => new Uint8Array(readFileSync(files[name]));
const out = {};
for (const name of ["refs", "warnings", "mixed"]) out[name] = await lintFolder(read(name));
out.broken = await lintFolder(new Uint8Array([80, 75, 3, 4, 1, 2]));
const {summary} = await compareFolder(read("refs"), read("saved"));
out.later = summary;
process.stdout.write(JSON.stringify(out));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(files)],
                            cwd=DESKTOP, check=True, capture_output=True, text=True, encoding="utf-8")
    out = json.loads(result.stdout)
    # With the first cell to show in Excel.
    assert out["refs"] == {"complete": True, "blocking": 1, "text": "14 cells show #REF!", "location": "Plan!B2",
                           "visible": True}
    assert out["warnings"] == {"complete": True, "blocking": 0, "text": "", "location": None, "visible": False}
    # Two kinds of error: both named, the most common first.
    assert out["mixed"]["text"] == "2 cells show #DIV/0! or #REF!"
    assert out["broken"] == {"complete": False, "blocking": 0, "text": ""}
    assert out["later"]["alerts"] == [] and not out["later"]["blocking"]
