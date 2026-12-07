// The desktop app's window. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
import {checkWorkbooks, firstProblem, issueCount, receiptDocument, receiptHtml, RECEIPT_CSS, summaryLine} from "./receipt.js";

const {invoke} = window.__TAURI__.core;
const {open} = window.__TAURI__.dialog;
const $ = (id) => document.getElementById(id);
const {listen} = window.__TAURI__.event;
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fileName = (path) => path.split(/[\\/]/).pop();

// The receipt's styles come from receipt.js, as in the standalone page. A
// constructed style sheet is allowed by the window's content security policy.
const receiptStyles = new CSSStyleSheet();
receiptStyles.replaceSync(RECEIPT_CSS);
document.adoptedStyleSheets = [...document.adoptedStyleSheets, receiptStyles];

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
  $("receipt").innerHTML = "";
  try {
    const original = chosen.original ? await readBytes(chosen.original) : null;
    const edited = await readBytes(chosen.edited);
    const {report, facts} = await checkWorkbooks(original, edited, {artifact: fileName(chosen.edited)});
    $("receipt").innerHTML = receiptHtml(report, facts);
    $("status").textContent = chosen.original ? "Done." : "Done. Checked on its own for formula mistakes; choose the original too to see what an edit changed.";
  } catch (error) {
    $("status").textContent = `Couldn't check the workbook: ${error.message ?? error}`;
  }
}

// ------------------------------------------------------------------ watching
// The app side watches tracked folders and asks for a check once a
// workbook's saves have stopped. Checks run here one at a time.

const when = (ms) => new Date(ms).toLocaleString([], {dateStyle: "medium", timeStyle: "short"});
const started = new Set();
let queue = Promise.resolve();

function enqueue(request) {
  if (started.has(request.id)) return;
  started.add(request.id);
  queue = queue.then(() => checkSave(request)).catch(() => {});
}

async function checkSave({id, path, name}) {
  const checkedLabel = when(Date.now());
  try {
    const original = new Uint8Array(await invoke("check_bytes", {id, which: "original"}));
    const edited = new Uint8Array(await invoke("check_bytes", {id, which: "edited"}));
    const status = await invoke("watch_status");
    const entry = status.workbooks.find((w) => w.path === path);
    const {report, facts} = await checkWorkbooks(original, edited, {artifact: name});
    const receipt = receiptDocument(report, facts, {name, path, checkedAt: checkedLabel,
      baselineAt: entry ? `approved or first seen ${when(entry.baseline_ms)}` : "first seen"});
    await invoke("finish_check", {id, outcome: report.outcome, headline: report.headline,
      summary: summaryLine(report, facts), notice: firstProblem(report), issues: issueCount(report), receipt, checkedLabel});
  } catch (error) {
    await invoke("finish_check", {id, outcome: "ERROR", summary: null, notice: null, issues: 0, receipt: null, checkedLabel,
      headline: `Couldn't read the workbook: ${error.message ?? error}`}).catch(() => {});
  }
}

const OUTCOME = {PASS: "Passed", FAIL: "Needs a look", INCOMPLETE: "Not fully checked", ERROR: "Couldn't check"};

async function renderWatch() {
  const status = await invoke("watch_status");
  $("watching").checked = status.watching;
  if (document.activeElement !== $("quiet")) $("quiet").value = status.quiet_seconds;
  const rows = status.workbooks.map((w, i) => {
    const last = w.last;
    const checking = status.checking.includes(w.path);
    const state = checking ? `<span class="st incomplete">Checking…</span>`
      : !last ? `<span class="st not_applicable">Baseline</span>`
      : last.approved ? `<span class="st passed">Approved</span>`
      : `<span class="st ${last.outcome === "PASS" ? "passed" : "failed"}">${esc(OUTCOME[last.outcome] || last.outcome)}</span>`;
    const detail = last ? `${esc(last.headline)} <span class="where">${esc(last.checked_label)}</span>`
      : `<span class="where">Baseline from ${esc(when(w.baseline_ms))}. Saves are compared with it.</span>`;
    return `<li>${state}<span class="grow"><b>${esc(w.name)}</b><br>${detail}</span>` +
      (last && last.receipt ? `<button type="button" data-receipt="${i}">Receipt</button>` : "") +
      (w.needs_attention ? `<button type="button" data-approve="${i}" title="Make this saved version the new baseline">Approve</button>` : "") +
      `</li>`;
  }).join("");
  // A tracked folder that isn't there (a drive unplugged, a share offline) is
  // watched again, and caught up, as soon as it's back.
  const missing = (status.missing_folders || []).map((path) =>
    `<li><span class="st failed">Not found</span><span class="grow"><b>${esc(path)}</b><br>` +
    `<span class="where">Saves in this folder aren't checked until it's back.</span></span></li>`).join("");
  $("watched").innerHTML = missing + rows || `<li class="muted">${status.watching ? "Add a folder to start." : "Paused."}</li>`;
  for (const button of $("watched").querySelectorAll("[data-receipt]")) {
    const w = status.workbooks[Number(button.dataset.receipt)];
    button.addEventListener("click", () => invoke("open_receipt", {path: w.path}).catch(showError));
  }
  for (const button of $("watched").querySelectorAll("[data-approve]")) {
    const w = status.workbooks[Number(button.dataset.approve)];
    button.addEventListener("click", () => invoke("approve", {path: w.path}).catch(showError));
  }
}

function showError(error) {
  $("watch-status").textContent = String(error);
}

// ------------------------------------------------------------------ folders

async function refresh(settings) {
  settings = settings ?? await invoke("get_settings");
  $("folders").innerHTML = settings.folders.length
    ? settings.folders.map((folder, i) =>
      `<li><span class="grow">${esc(folder.path)}</span>${folder.paused ? `<span class="tag">Paused</span>` : ""}` +
      `<button type="button" data-pause="${i}">${folder.paused ? "Resume" : "Pause"}</button>` +
      `<button type="button" data-remove="${i}">Remove</button></li>`).join("")
    : `<li class="muted">No folders yet.</li>`;
  for (const button of $("folders").querySelectorAll("[data-pause]")) {
    const folder = settings.folders[Number(button.dataset.pause)];
    button.addEventListener("click", async () => refresh(await invoke("set_paused", {path: folder.path, paused: !folder.paused})));
  }
  for (const button of $("folders").querySelectorAll("[data-remove]")) {
    const folder = settings.folders[Number(button.dataset.remove)];
    button.addEventListener("click", async () => refresh(await invoke("remove_folder", {path: folder.path})));
  }
  const workbooks = await invoke("list_workbooks");
  $("workbooks").innerHTML = workbooks.length
    ? workbooks.map((w, i) =>
      `<li><span class="grow"><b>${esc(w.name)}</b><br><span class="where">${esc(w.path)}</span></span>` +
      `<span class="where">${esc(new Date(w.modified).toLocaleString())}</span>` +
      `<button type="button" data-original="${i}">As original</button>` +
      `<button type="button" data-edited="${i}">As edited</button></li>`).join("")
    : `<li class="muted">No workbooks in the tracked folders.</li>`;
  for (const role of ["original", "edited"]) {
    for (const button of $("workbooks").querySelectorAll(`[data-${role}]`)) {
      button.addEventListener("click", () => choose(role, workbooks[Number(button.dataset[role])].path));
    }
  }
}

async function addFolder() {
  const path = await open({directory: true, multiple: false});
  if (path) refresh(await invoke("add_folder", {path}));
}

$("pick-original").addEventListener("click", () => pick("original"));
$("pick-edited").addEventListener("click", () => pick("edited"));
$("check").addEventListener("click", check);
$("add-folder").addEventListener("click", addFolder);
$("watching").addEventListener("change", (e) => invoke("set_watching", {watching: e.target.checked}).catch(showError));
$("quiet").addEventListener("change", (e) => {
  const seconds = Math.round(Number(e.target.value));
  if (seconds >= 2 && seconds <= 600) invoke("set_quiet_seconds", {seconds}).catch(showError);
});
refresh().catch((error) => { $("status").textContent = String(error); });
await listen("status-changed", () => { renderWatch().catch(showError); refresh().catch(() => {}); });
await listen("check-requested", (event) => enqueue(event.payload));
for (const request of await invoke("pending_checks")) enqueue(request);
renderWatch().catch(showError);
