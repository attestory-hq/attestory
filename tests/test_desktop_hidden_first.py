"""Lead with what nobody sees on opening the file. A cell that shows #REF!
or #DIV/0! is seen by anyone who opens the spreadsheet; a total that counts
a cell twice, or a formula replaced by a number, is not. Wherever Attestory
picks one possible mistake to name (the sentence under a spreadsheet's name,
the first look, alerts, the file screen's list), the hidden ones come first.
Error cells are said together ("3 cells show #REF!"). Display only:
findings, severities, codes, JSON and alert rules don't change."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs Node 22")


def _node(script: str) -> None:
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=DESKTOP,
                         check=False, capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr


@needs_node
def test_the_first_look_names_the_hidden_mistake_first():
    _node("""
import assert from 'node:assert/strict';
import {firstFound} from './ui/folder-report.js';
import {visible} from './ui/words.js';
const ref = {kind:"error_shown", code:"ERR006", severity:"blocking", location:"Plan!B2",
  locations:["Plan!B2", "Plan!B3", "Plan!B4"], after:{value:"#REF!"}};
const twice = {kind:"cell_counted_twice", code:"ERR003", severity:"blocking", location:"Plan!K569"};
const narrowed = {kind:"range_narrowed", severity:"blocking", location:"Plan!C9"};
const report = findings => ({outcome:"FAIL", checks:[], findings});
// Mixed: the hidden one leads, its cell is the one shown in Excel, and
// the error cells are said together.
let r = firstFound(report([ref, twice]), null);
assert.equal(r.text, "A sum adds some cells twice · Plan!K569, and 3 cells show #REF!");
assert.equal(r.location, "Plan!K569");
assert.equal(r.visible, false);
r = firstFound(report([ref, twice, narrowed]), null);
assert.equal(r.text, "A sum adds some cells twice · Plan!K569, 1 more, and 3 cells show #REF!");
r = firstFound(report([twice, narrowed]), null);
assert.equal(r.text, "A sum adds some cells twice · Plan!K569, and 1 more");
assert.equal(r.visible, false);
// Only error cells: as before, and marked as seen on opening.
r = firstFound(report([ref]), null);
assert.equal(r.text, "3 cells show #REF!");
assert.equal(r.visible, true);
assert(visible({kind:"new_error"}) && visible({kind:"error_shown"}) && visible({kind:"spill_blocked"}));
assert(!visible({kind:"formula_replaced"}) && !visible({kind:"cell_counted_twice"}));
""")


@needs_node
def test_a_comparison_names_and_alerts_the_hidden_mistake_first():
    _node("""
import assert from 'node:assert/strict';
import {folderSummary, fileModel} from './ui/folder-report.js';
const shows = {kind:"new_error", severity:"blocking", location:"Plan!D4", title:"New error",
  before:{formula:"=B4/C4", value:1}, after:{formula:"=B4/C4", value:"#DIV/0!"}};
const typed = {kind:"formula_replaced", severity:"blocking", location:"Plan!H12", title:"Formula replaced",
  before:{formula:"=SUM(H2:H11)", value:9}, after:{value_type:"number", value:1234}};
const report = {outcome:"FAIL", checks:[], findings:[shows, typed], direct_edits:["Plan!H12", "Plan!C4"]};
const s = folderSummary(report);
assert.equal(s.text, "Plan · H12 — A formula was replaced by a number");
assert.deepEqual(s.alerts.map(a => a.location), ["Plan!H12", "Plan!D4"]);
const screen = fileModel(report, {cells:{}}, {cells:{}, sheets:["Plan"]}, null, true, null);
assert.deepEqual(screen.mistakes.map(m => m.location), ["Plan!H12", "Plan!D4"]);
""")


@needs_node
def test_a_spreadsheet_open_in_excel_names_the_hidden_mistake_first():
    _node("""
import assert from 'node:assert/strict';
import {openModel, openSentence} from './ui/open-model.js';
import {describeReview} from './ui/review.js';
const item = (kind, location, to) => ({kind, location, severity:"blocking", section:"new", signature:kind + location,
  from:"=SUM(B2:B9)", to, changed:true});
const review = {compared:true, items:[item("new_error", "Plan!D4", "#REF!"), item("range_narrowed", "Plan!B10", "=SUM(B2:B8)")]};
const model = openModel(review);
assert.deepEqual(model.mistakes.map(m => m.location), ["Plan!B10", "Plan!D4"]);
assert.equal(openSentence(model), "Plan · B10 — The total now excludes row 9, and 1 more");
// The alert names the hidden one first.
const {problems} = describeReview(review, new Set());
assert.deepEqual(problems.map(p => p.location), ["Plan!B10", "Plan!D4"]);
""")
