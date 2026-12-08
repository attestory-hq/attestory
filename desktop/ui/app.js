// The desktop app's window. It stays loaded while hidden: the checks of
// saved workbooks run here. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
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

async function checkSave({id, path, name, compare, compared_with: comparedWith, note, change_list: changeListText}) {
  const checkedLabel = when(Date.now());
  try {
    const original = compare ? new Uint8Array(await invoke("check_bytes", {id, which: "original"})) : null;
    const edited = new Uint8Array(await invoke("check_bytes", {id, which: "edited"}));
    const changeList = changeListText ? JSON.parse(changeListText) : null;
    const {report, facts} = await checkSaved(original, edited, {artifact: name, changeList});
    const html = reportDocument(report, facts, {name, path, checkedAt: checkedLabel, comparedWith, note});
    await invoke("finish_check", {id, outcome: report.outcome, headline: report.headline,
      summary: summaryLine(report, facts), problems: problems(report), issues: issueCount(report), report: html, checkedLabel});
  } catch (error) {
    await invoke("finish_check", {id, outcome: "ERROR", summary: null, problems: null, issues: 0, report: null, checkedLabel,
      headline: `Couldn't be checked: ${error.message ?? error}`}).catch(() => {});
  }
}

// ------------------------------------------------------------------ workbooks in use

const OUTCOME = {PASS: "Passed", FAIL: "Needs a look", INCOMPLETE: "Not fully checked", ERROR: "Couldn't be checked"};

async function renderActive() {
  const status = await invoke("active_status");
  $("paused").checked = status.paused;
  const rows = status.workbooks.map((w, i) => {
    const last = w.last;
    const state = w.checking ? `<span class="st incomplete">Checking…</span>`
      : !last ? `<span class="st not_applicable">Waiting for a save</span>`
      : `<span class="st ${last.outcome === "PASS" ? "passed" : "failed"}">${esc(OUTCOME[last.outcome] || last.outcome)}</span>`;
    const detail = last
      ? `${esc(last.headline)} <span class="where">${esc(last.checked_label)}</span>` +
        (last.note ? `<br><span class="where">${esc(last.note)}</span>` : "")
      : `<span class="where">${esc(w.label)} since ${esc(when(w.since_ms))}. Each save is checked once the saves stop.</span>`;
    return `<li>${state}<span class="grow"><b>${esc(w.name)}</b> <span class="tag">${esc(w.label)}</span><br>${detail}` +
      `<br><span class="where">${esc(w.path)}</span></span>` +
      (last && last.report ? `<button type="button" data-report="${i}">Report</button>` : "") + `</li>`;
  }).join("");
  $("active").innerHTML = rows || `<li class="muted">${status.paused ? "Paused." :
    "No workbook in use. Open one in Excel, or let a program save one, in a location below."}</li>`;
  for (const button of $("active").querySelectorAll("[data-report]")) {
    const w = status.workbooks[Number(button.dataset.report)];
    button.addEventListener("click", () => invoke("open_report", {path: w.path}).catch(showError));
  }
}

function showError(error) {
  $("active-status").textContent = String(error);
}

// ------------------------------------------------------------------ check two workbooks by hand

const chosen = {original: null, edited: null};

function choose(role, path) {
  chosen[role] = path;
  $(`name-${role}`).textContent = path ? path : "No file chosen";
  $("check").disabled = !chosen.edited;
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
$("check").addEventListener("click", check);
$("add-location").addEventListener("click", () => addLocation().catch(showError));
$("reset-locations").addEventListener("click", async () => renderSettings(await invoke("reset_locations")).catch(showError));
$("paused").addEventListener("change", (e) => invoke("set_paused", {paused: e.target.checked}).catch(showError));
$("quiet").addEventListener("change", (e) => {
  const seconds = Math.round(Number(e.target.value));
  if (seconds >= 2 && seconds <= 600) invoke("set_quiet_seconds", {seconds}).catch(showError);
});
await listen("status-changed", () => { renderActive().catch(showError); });
await listen("check-requested", (event) => enqueue(event.payload));
for (const request of await invoke("pending_checks")) enqueue(request);
renderSettings().catch(showError);
renderActive().catch(showError);
