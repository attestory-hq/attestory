// The desktop app's window. It stays loaded while hidden: the checks of
// saved workbooks run here. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
import {coalesced} from "./redraw.js";
import {REPORT_CSS, checkSaved, issueCount, problems, reportDocument, reportHtml, summaryLine} from "./report.js";

const {invoke} = window.__TAURI__.core;
const {open} = window.__TAURI__.dialog;
const {listen} = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fileName = (path) => path.split(/[\\/]/).pop();

// The report's styles, as in the standalone page. A constructed style sheet
// is allowed by the window's content security policy.
const reportStyles = new CSSStyleSheet();
reportStyles.replaceSync(REPORT_CSS);
document.adoptedStyleSheets = [...document.adoptedStyleSheets, reportStyles];

// A hidden window may be slowed down or suspended. macOS 14 and later honour
// the window's "backgroundThrottling": "disabled"; Windows and Linux don't,
// and a held Web Lock is the workaround Tauri suggests there.
if (navigator.locks) navigator.locks.request("attestory-checks", () => new Promise(() => {})).catch(() => {});

// ------------------------------------------------------------------ checking saves
// The app side asks for a check once a workbook in use has been saved and
// its saves have stopped. Checks run here one at a time.

const when = (ms) => new Date(ms).toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
const started = new Set();
let queue = Promise.resolve();

function enqueue(request) {
  if (started.has(request.id)) return;
  started.add(request.id);
  queue = queue.then(() => checkSave(request)).catch(() => {});
}

// How the app names a comparison with a pinned workbook's baseline.
const PINNED_WITH = "the last version that passed (pinned baseline)";

async function checkSave(request) {
  const {id, path, name, compare, note, change_list: changeListText, pinned_compare: pinnedCompare,
    pinned_since_ms: pinnedSince} = request;
  const pinnedWith = `the last version that passed (pinned baseline, from ${pinnedSince ? when(pinnedSince) : "when it was pinned"})`;
  const comparedWith = request.compared_with === PINNED_WITH ? pinnedWith : request.compared_with;
  const checkedLabel = when(Date.now());
  try {
    const original = compare ? new Uint8Array(await invoke("check_bytes", {id, which: "original"})) : null;
    const edited = new Uint8Array(await invoke("check_bytes", {id, which: "edited"}));
    const changeList = changeListText ? JSON.parse(changeListText) : null;
    const {report, facts} = await checkSaved(original, edited, {artifact: name, changeList});
    const html = reportDocument(report, facts, {name, path, checkedAt: checkedLabel, comparedWith, note});
    // A pinned workbook whose baseline isn't the copy above: compared with that too.
    let pinned = null;
    if (pinnedCompare) {
      const baseline = new Uint8Array(await invoke("check_bytes", {id, which: "pinned"}));
      const second = await checkSaved(baseline, edited, {artifact: name});
      pinned = {outcome: second.report.outcome, headline: second.report.headline, summary: summaryLine(second.report, second.facts),
        issues: issueCount(second.report), problems: problems(second.report),
        report: reportDocument(second.report, second.facts, {name, path, checkedAt: checkedLabel, comparedWith: pinnedWith})};
    }
    await invoke("finish_check", {id, outcome: report.outcome, headline: report.headline,
      summary: summaryLine(report, facts), problems: problems(report), issues: issueCount(report), report: html, checkedLabel, pinned});
  } catch (error) {
    await invoke("finish_check", {id, outcome: "ERROR", summary: null, problems: null, issues: 0, report: null, checkedLabel,
      pinned: null, headline: `Couldn't be checked: ${error.message ?? error}`}).catch(() => {});
  }
}

// ------------------------------------------------------------------ workbooks in use

const OUTCOME = {PASS: "Passed", FAIL: "Needs a look", INCOMPLETE: "Not fully checked", ERROR: "Couldn't be checked"};

const state = (check) => `<span class="st ${check.outcome === "PASS" ? "passed" : "failed"}">${esc(OUTCOME[check.outcome] || check.outcome)}</span>`;

function row(w, i) {
  if (w.unavailable) return `<li><span class="grow"><b>${esc(w.name)}</b> <span class="tag">${esc(w.label)}</span><br>` +
    `${esc(w.unavailable)}<br><span class="where">${esc(w.path)}</span></span></li>`;
  const last = w.last;
  const head = w.checking ? `<span class="st incomplete">Checking…</span>`
    : !last ? `<span class="st not_applicable">${w.excel ? "Pending" : w.pinned ? "Pinned" : "Waiting for a save"}</span>` : state(last);
  const waiting = w.pinned
    ? `Checked whenever it changes, against the last version that passed${w.pin_since_ms ? ` (from ${esc(when(w.pin_since_ms))})` : ""}.`
    : `${esc(w.label)} since ${esc(when(w.since_ms))}. Each save is checked once the saves stop.`;
  const detail = last
    ? `${esc(last.headline)} <span class="where">${esc(last.checked_label)}</span>` +
      (last.note ? `<br><span class="where">${esc(last.note)}</span>` : "")
    : `<span class="where">${waiting}</span>`;
  // Open in Excel and pinned, with a baseline other than the version as opened: both results.
  const second = w.last_pinned
    ? `<br>Against the last version that passed: ${state(w.last_pinned)} ${esc(w.last_pinned.headline)}` +
      (w.last_pinned.report ? ` <button type="button" class="small" data-pinned-report="${i}">Report</button>` : "")
    : "";
  const label = w.pinned && !w.label.startsWith("Pinned") ? `Pinned • ${w.label}` : w.label;
  return `<li>${head}<span class="grow"><b>${esc(w.name)}</b> <span class="tag">${esc(label)}</span><br>${detail}${second}` +
    `<br><span class="where">${esc(w.path)}</span></span>` +
    (last && last.report ? `<button type="button" data-report="${i}">Report</button>` : "") +
    (w.pinned
      ? `<button type="button" data-reset="${i}" title="Accept the current version as the one saves are compared with">Reset baseline</button>` +
        `<button type="button" data-unpin="${i}">Unpin</button>`
      : `<button type="button" data-pin="${i}" title="Check it whenever it changes, even when it isn't open">Pin</button>`) + `</li>`;
}

async function renderActive() {
  const status = await invoke("active_status");
  $("paused").checked = status.paused;
  $("pinned-only").checked = status.pinned_only_alerts;
  // Discovery already puts the active workbook first.
  const discovery = status.excel_message != null;
  const list = discovery ? status.workbooks : [...status.workbooks.filter((w) => w.pinned), ...status.workbooks.filter((w) => !w.pinned)];
  const message = status.excel_message ? `<li class="muted">${esc(status.excel_message)}</li>` : "";
  const other = discovery ? list.findIndex((w) => !w.excel) : -1;
  $("active").innerHTML = message + list.map((w, i) =>
    (i === other ? '<li class="muted">Pins and agent requests</li>' : "") + row(w, i)).join("") || `<li class="muted">${status.paused ? "Paused." :
    "No workbook in use. Open one in Excel, or let a program save one, in a location below. Drop a workbook here to pin it."}</li>`;
  const on = (attribute, action) => {
    for (const button of $("active").querySelectorAll(`[data-${attribute}]`)) {
      const w = list[Number(button.dataset[attribute.replace(/-(.)/g, (_, c) => c.toUpperCase())])];
      button.addEventListener("click", () => action(w).catch(showError));
    }
  };
  on("report", (w) => invoke("open_report", {path: w.path, pinned: false}));
  on("pinned-report", (w) => invoke("open_report", {path: w.path, pinned: true}));
  on("pin", (w) => invoke("pin", {path: w.path}));
  on("unpin", (w) => invoke("unpin", {path: w.path}));
  on("reset", (w) => invoke("reset_baseline", {path: w.path}));
}

// Dropping workbooks onto the window pins them.
const isWorkbook = (path) => /\.(xlsx|xlsm)$/i.test(path) && !fileName(path).startsWith("~$");
window.__TAURI__.webview.getCurrentWebview().onDragDropEvent(async ({payload}) => {
  document.body.classList.toggle("dropping", payload.type === "enter" || payload.type === "over");
  if (payload.type !== "drop") return;
  const books = (payload.paths || []).filter(isWorkbook);
  if (!books.length) { showError("Only Excel workbooks (.xlsx or .xlsm) can be pinned."); return; }
  choose("edited", books[0]);
  for (const path of books) await invoke("pin", {path}).catch(showError);
  $("active-status").textContent = books.length === 1 ? `Pinned ${fileName(books[0])}.` : `Pinned ${books.length} workbooks.`;
}).catch(() => {});

function showError(error) {
  $("active-status").textContent = String(error);
}

// ------------------------------------------------------------------ check two workbooks by hand

const chosen = {original: null, edited: null};

function choose(role, path) {
  chosen[role] = path;
  $(`name-${role}`).textContent = path ? path : "No file chosen";
  $("check").disabled = !chosen.edited;
  $("check").hidden = !chosen.edited;
}

async function pick(role) {
  const path = await open({multiple: false, directory: false,
    filters: [{name: "Excel workbook", extensions: ["xlsx", "xlsm"]}]});
  if (path) choose(role, path);
}

async function readBytes(path) {
  return new Uint8Array(await invoke("read_workbook", {path}));
}

async function check() {
  $("status").textContent = "Checking…";
  $("report").innerHTML = "";
  try {
    const original = chosen.original ? await readBytes(chosen.original) : null;
    const edited = await readBytes(chosen.edited);
    const {report, facts} = await checkSaved(original, edited, {artifact: fileName(chosen.edited)});
    $("report").innerHTML = reportHtml(report, facts);
    $("status").textContent = chosen.original ? "Done." : "Done. Checked on its own; choose the original too to see what an edit changed.";
  } catch (error) {
    $("status").textContent = `Couldn't check the workbook: ${error.message ?? error}`;
  }
}

// ------------------------------------------------------------------ settings

async function renderSettings(view) {
  view = view ?? await invoke("get_settings");
  $("paused").checked = view.paused;
  if (document.activeElement !== $("quiet")) $("quiet").value = view.quiet_seconds;
  if (["windows", "macos"].includes(view.platform)) {
    const section = $("workbooks-section");
    section.querySelector("h2").textContent = "Open in Excel";
    section.querySelector("p").textContent = "Attestory checks the saved file when it appears here. Later saves are compared with that first copy.";
    $("check-section").before(section);
    return;
  }
  $("location-settings").hidden = false;
  $("locations").innerHTML = view.locations.length
    ? view.locations.map((path, i) =>
      `<li><span class="grow">${esc(path)}</span>` +
      (view.missing.includes(path) ? `<span class="tag">Not found</span>` : "") +
      `<button type="button" data-remove="${i}">Remove</button></li>`).join("")
    : `<li class="muted">No locations: nothing is checked automatically.</li>`;
  for (const button of $("locations").querySelectorAll("[data-remove]")) {
    const path = view.locations[Number(button.dataset.remove)];
    button.addEventListener("click", async () => renderSettings(await invoke("remove_location", {path})).catch(showError));
  }
  $("reset-locations").hidden = view.defaults;
}

async function addLocation() {
  const path = await open({directory: true, multiple: false});
  if (path) renderSettings(await invoke("add_location", {path})).catch(showError);
}

$("pick-original").addEventListener("click", () => pick("original"));
$("pick-edited").addEventListener("click", () => pick("edited"));
$("compare-toggle").addEventListener("click", () => {
  const panel = $("compare-panel");
  const opening = panel.hidden;
  panel.hidden = !opening;
  $("compare-toggle").setAttribute("aria-expanded", String(opening));
});
$("check").addEventListener("click", check);
$("add-location").addEventListener("click", () => addLocation().catch(showError));
$("reset-locations").addEventListener("click", async () => renderSettings(await invoke("reset_locations")).catch(showError));
$("paused").addEventListener("change", (e) => invoke("set_paused", {paused: e.target.checked}).catch(showError));
$("pinned-only").addEventListener("change", (e) => invoke("set_pinned_only_alerts", {on: e.target.checked}).catch(showError));
$("quiet").addEventListener("change", (e) => {
  const seconds = Math.round(Number(e.target.value));
  if (seconds >= 2 && seconds <= 600) invoke("set_quiet_seconds", {seconds}).catch(showError);
});
// Drawn at most four times a second, however many saves come in (redraw.js).
const statusChanged = coalesced(() => renderActive().catch(showError));
await listen("status-changed", statusChanged);
await listen("check-requested", (event) => enqueue(event.payload));
// "Check with Attestory" from a file manager, or `--check`: check it here.
async function checkAsked() {
  const path = await invoke("take_check_request");
  if (!path) return;
  choose("original", null);
  choose("edited", path);
  $("check-section").scrollIntoView();
  await check();
}
await listen("check-requested-by-user", () => checkAsked().catch(showError));
checkAsked().catch(showError);
for (const request of await invoke("pending_checks")) enqueue(request);
renderSettings().catch(showError);
statusChanged();
