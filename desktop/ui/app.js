// The desktop app's window. It stays loaded while hidden: the checks of
// saved workbooks run here. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
import {Cache} from "./session.js";
import {coalesced} from "./redraw.js";
import {fullCheck} from "./report.js";
import {esc, renderReview, jumpButton} from "./review-view.js";
import {describeReview} from "./review.js";

const {invoke} = window.__TAURI__.core;
const {listen} = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);

const historyByPath = new Map();
const exceptions = new Map();
const phases = new Map();
let canNavigate = false;
function progress(path, phase) {
  if (phase) phases.set(path, phase);
  else phases.delete(path);
  statusChanged();
}
function remember(path, status, time) {
  const entries = historyByPath.get(path) ?? [];
  entries.unshift({time, headline: status.headline, summary: status.summary});
  historyByPath.set(path, entries.slice(0, 20));
}

// A hidden window may be slowed down or suspended. macOS 14 and later honour
// the window's "backgroundThrottling": "disabled"; Windows and Linux don't,
// and a held Web Lock is the workaround Tauri suggests there.
if (navigator.locks) navigator.locks.request("attestory-checks", () => new Promise(() => {})).catch(() => {});

// ------------------------------------------------------------------ checking saves
// The app side asks for a check once a workbook in use has been saved and
// its saves have stopped. Checks run here one at a time.

const when = (ms) => new Date(ms).toLocaleString([], {dateStyle: "medium", timeStyle: "medium"});
const snapshots = new Cache(24 * 1024 * 1024);
const reports = new Cache(8 * 1024 * 1024);
const current = new Map();
let visible = null;
let queue = Promise.resolve();
let running;

async function analyze(path, bytes, previous, name) {
  // Transfer the archive only after the WebView confirms module worker support.
  let worker;
  try {
    worker = new Worker("./check-worker.js", {type: "module"});
  } catch {
    return fullCheck(bytes, previous, name);
  }
  try {
    return await new Promise((resolve, reject) => {
      running = {path, cancel: () => reject(new Error("Check cancelled"))};
      let ready = false;
      worker.onerror = () => {
        if (ready) reject(new Error("Workbook worker stopped unexpectedly"));
        else resolve(fullCheck(bytes, previous, name));
      };
      worker.onmessage = async ({data}) => {
        if (data.phase) {
          progress(path, data.phase);
        } else if (data.ready) {
          ready = true;
          worker.postMessage({bytes, previous, name}, [bytes.buffer]);
        } else if (data.inflate) {
          try {
            const inflated = await invoke("inflate_entry", data.inflate);
            worker.postMessage({inflated}, [inflated]);
          } catch (error) {
            worker.postMessage({error: String(error)});
          }
        } else if (data.error) reject(new Error(data.error));
        else resolve(data.result);
      };
    });
  } finally {
    worker.terminate();
    running = null;
  }
}

function closeReport() {
  visible = null;
  $("workbooks-section").hidden = false;
  $("details").hidden = true;
  $("report").replaceChildren();
  $("report-name").textContent = "";
  window.scrollTo(0, 0);
}
$("close-report").addEventListener("click", closeReport);
await listen("forget-workbook", ({payload: path}) => {
  current.delete(path);
  historyByPath.delete(path);
  exceptions.delete(path);
  phases.delete(path);
  if (running?.path === path) running.cancel();
  snapshots.forget(path);
  reports.forget(path);
  if (visible === path) closeReport();
});

function showReport(path, keepPosition = false) {
  const data = reports.get(path);
  if (!data) {
    closeReport();
    showError("Report no longer in memory. The next save will refresh it.");
    return;
  }
  const entry = JSON.parse(new TextDecoder().decode(data));
  visible = path;
  $("report-name").textContent = entry.name;
  $("report").innerHTML = renderReview(entry, exceptions.get(path) ?? new Set(), historyByPath.get(path) ?? [], canNavigate);
  $("workbooks-section").hidden = true;
  $("details").hidden = false;
  $("active-status").textContent = "";
  if (!keepPosition) {
    $("report-name").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}

$("report").addEventListener("click", async event => {
  const button = event.target.closest("button");
  const path = visible;
  if (!button || !path) return;
  const {sheet, cell, toggle} = button.dataset;
  button.disabled = true;
  try {
    if (cell) {
      await invoke("go_to_cell", {path, sheet, cell});
    } else if (toggle !== undefined) {
      const data = reports.get(path);
      if (!data) throw Error("Reopen the latest check before changing a finding.");
      const {review, checkedLabel} = JSON.parse(new TextDecoder().decode(data));
      const signature = review.items[Number(toggle)].signature;
      const ignored = new Set(exceptions.get(path));
      if (!ignored.delete(signature)) ignored.add(signature);
      const {outcome, headline, issues, summary} = describeReview(review, ignored);
      await invoke("review_status", {path, checkedLabel, outcome, headline, issues, summary});
      if (reports.get(path) !== data) return;
      exceptions.set(path, ignored);
      if (visible === path) {
        const opened = [...$("report").querySelectorAll("[data-section][open]")].map(d => d.dataset.section);
        showReport(path, true);
        for (const id of opened) {
          const section = $("report").querySelector(`[data-section="${id}"]`);
          if (section) section.open = true;
        }
      }
    }
  } catch (error) { showError(error); }
  finally { button.disabled = false; }
});

await listen("show-report", ({payload: path}) => showReport(path));

function enqueue(request) {
  const {path, id} = request;
  if (current.get(path) >= id) return;
  current.set(path, id);
  progress(path, "Queued");
  if (running?.path === path) running.cancel();
  queue = queue.then(() => checkSave(request)).catch(showError);
}

function limited(scan) {
  const {sheets, cells, formulas, changes, errors, overwritten, deleted, reused, details} = scan;
  const headline = changes == null ? "Limited check · No previous snapshot" : `Limited check · ${changes} changed cells`;
  const summary = `${errors} saved errors · ${overwritten} formulas replaced · ${deleted} removed or moved`;
  const html = `<h3>${headline}</h3><p>${summary}</p>
    <p>${cells} populated cells · ${formulas} formulas · ${sheets} sheets · ${reused} unchanged sheets reused</p>
    <p>Large workbook. Checks saved Excel errors and compares cell contents by address when a previous snapshot is available.
    Moving rows or renaming sheets may look like deletions. Shared formula references are not expanded.
    Formula dependencies, circular references and other full checks were skipped.</p>
    <ul>${details.map(([address, reason]) => `<li><b>${esc(address)}</b> — ${esc(reason)} ${jumpButton(address, canNavigate)}</li>`).join("")}</ul>
    ${details.length < errors + overwritten + deleted ? "<p>Showing the first 80 findings.</p>" : ""}`;
  return {outcome: "INCOMPLETE", headline, summary, html, issues: errors + overwritten + deleted, problems: []};
}

async function checkSave({id, path, name}) {
  const live = () => current.get(path) === id;
  if (!live()) return;
  try {
    progress(path, "Reading workbook…");
    const bytes = new Uint8Array(await invoke("check_bytes", {id}));
    if (!live()) return;
    let result;
    let next;
    const streamed = bytes[0] === 123;
    if (streamed) { // JSON summary instead of a PK ZIP archive.
      result = limited(JSON.parse(new TextDecoder().decode(bytes)));
    } else {
      progress(path, "Opening worksheets…");
      const previous = snapshots.get(path);
      const checked = await analyze(path, bytes, previous, name);
      ({next, ...result} = checked);
      const context = previous ? "Compared with the previous completed check." : "No previous snapshot. Checked this workbook on its own.";
      result.html = `<p class="muted">${context}</p>${result.html}`;
    }
    if (!live()) return;
    progress(path, "Preparing report…");
    const checkedLabel = when(Date.now());
    const {html, review, ...status} = result;
    let ignored = new Set();
    if (review) {
      const prior = exceptions.get(path);
      ignored = new Set(review.items.map(i => i.signature).filter(k => k && prior?.has(k)));
      Object.assign(status, describeReview(review, ignored));
    }
    const data = new TextEncoder().encode(JSON.stringify({name, html, review, checkedLabel}));
    const fits = data.byteLength <= reports.limit;
    if (!fits) status.summary += " · Report exceeds memory limit";
    if (next && next.byteLength > snapshots.limit) status.summary += " · Snapshot too large to retain";
    await invoke("finish_check", {...status, id, checkedLabel, report: fits ? path : null});
    if (!live()) return;
    exceptions.set(path, ignored);
    remember(path, status, checkedLabel);
    if (next) snapshots.set(path, next);
    else if (streamed) snapshots.forget(path);
    reports.set(path, data);
    if (visible === path) showReport(path, true);
  } catch (error) {
    if (!live()) return;
    if (visible === path) closeReport();
    reports.forget(path);
    const checkedLabel = when(Date.now());
    const reason = error.message ?? String(error);
    remember(path, {headline: "Check stopped", summary: reason}, checkedLabel);
    const limited = /limit reached|exceeds|too many workbook parts/i.test(reason);
    await invoke("finish_check", {id, outcome: limited ? "INCOMPLETE" : "ERROR", summary: null,
      problems: null, issues: 0, report: null, checkedLabel,
      headline: limited ? `Check stopped: ${reason}` : `Couldn't be checked: ${reason}`});
  } finally {
    if (live()) progress(path, null);
  }
}
// ------------------------------------------------------------------ workbooks in use

function row(w, i) {
  const last = w.last;
  const phase = phases.get(w.path) ?? (w.checking ? "Checking…" : "");
  const tone = phase ? "busy" : w.unavailable || !last ? "idle" :
    last.outcome === "PASS" && last.issues ? "review" : last.outcome.toLowerCase();
  const title = w.unavailable || phase || last?.headline || "Waiting for the first check";
  const sub = phase ? '<span class="progress"></span>' : last?.summary ? `<div class="muted">${esc(last.summary)}</div>` : "";
  return `<li class="${tone}"><span class="dot"></span><div class="grow">
    <b class="filename" title="${esc(w.path)}">${esc(w.name)}</b>
    <div class="state">${esc(title)}</div>${sub}
    <div class="where">${esc(w.label)}${last && !phase ? " · " + esc(last.checked_label) : ""}</div></div>
    ${last?.report && !w.unavailable && !phase ? `<button type="button" data-report="${i}">Review →</button>` : ""}
    </li>`;
}

async function renderActive() {
  const status = await invoke("active_status");
  const list = status.workbooks;
  $("guidance").hidden = list.length > 0 || status.paused;
  $("monitoring").textContent = status.paused ? "Paused" : phases.size ? "Checking…" : "Monitoring";
  if (visible) $("report-name").setAttribute("data-phase", phases.get(visible) ?? "");
  const message = status.excel_message ? `<li class="muted">${esc(status.excel_message)}</li>` : "";
  $("active").innerHTML = message + list.map(row).join("");
  for (const button of $("active").querySelectorAll("[data-report]")) {
    const {path} = list[Number(button.dataset.report)];
    button.addEventListener("click", () => showReport(path));
  }
}

function showError(error) {
  $("active-status").textContent = String(error);
  $("active-status").scrollIntoView({block: "nearest"});
}

async function displayPlatform() {
  const {platform} = await invoke("get_settings");
  canNavigate = platform === "macos" || platform === "windows";
  $("workbooks-section").querySelector("h2").textContent = platform === "linux" ? "Open in LibreOffice Calc" : "Open in Excel";
}

// Drawn at most four times a second, however many saves come in (redraw.js).
const statusChanged = coalesced(() => renderActive().catch(showError));
await listen("status-changed", statusChanged);
await listen("check-requested", (event) => enqueue(event.payload));
for (const request of await invoke("pending_checks")) enqueue(request);
displayPlatform().catch(showError);
statusChanged();
