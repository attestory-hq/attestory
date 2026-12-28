import {createSetup} from "./setup.js";
import {createFolder} from "./folder.js";
// The desktop app's window. It stays loaded while hidden: the checks of
// saved workbooks run here. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
import {Cache} from "./session.js";
import {coalesced} from "./redraw.js";
import {fullCheck} from "./report.js";
import {esc, renderReview, jumpButton, revealFinding} from "./review-view.js";
import {alertKey, describeReview, recognizeRestoration} from "./review.js";
import {feedbackEmail} from "./vendor/attestory-core.mjs";

import {timestamp, startClock, savePhase, canCheck, stableRows, resultLabel} from "./freshness.js";
startClock();
let order = [];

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
const folders = createFolder(invoke, listen, closeReport, (c, paused) => {
  setup.update(c, paused);
  updateMonitoring();
});
const setup = createSetup(invoke, folders, showFolder);
let activeLabel = "Watching";
function updateMonitoring() {
  const folder = folders.status;
  $("monitoring").textContent = activeLabel === "Paused" ? activeLabel :
    folder.limited || folder.label === "Setting up" || folder.label === "Needs a look" ? folder.label : activeLabel;
}
async function showFolder() {
  if (setup.active) return;
  closeSettings();
  closeReport();
  await folders.refresh();
  if (!$("folder-list").hidden) $("folder-heading").focus();
  else await openSettings();
}
$("folder-manage").onclick = () => openSettings().catch(showError);
await listen("show-folder", () => showFolder().catch(showError));
let queue = Promise.resolve();
let running;

// The queue is serial. Keep at most one warm worker for consecutive saves
// of the same workbook, without retaining its message handlers or buffers.
let idle;
function discardIdle() {
  if (!idle) return;
  clearTimeout(idle.timer);
  idle.worker.terminate();
  idle = null;
}

async function analyze(path, bytes, previous, name, reuseHash) {
  const early = kind => {
    const label = {formula_replaced: "Formula replaced", formula_removed: "Formula removed",
      range_narrowed: "Range shortened", reference_error: "Reference error"}[kind];
    if (label) progress(path, label + " · Checking remaining formulas…");
  };
  if (idle && idle.path !== path) discardIdle();
  const warm = !!idle;
  let worker;
  if (idle) {
    clearTimeout(idle.timer);
    worker = idle.worker;
    idle = null;
  } else {
    try {
      worker = new Worker("./check-worker.js", {type: "module"});
    } catch {
      return fullCheck(bytes, previous, name, undefined, undefined, reuseHash, early, true);
    }
  }
  let reusable = false;
  try {
    return await new Promise((resolve, reject) => {
      running = {path, cancel: () => reject(new Error("Check cancelled"))};
      let ready = warm;
      const send = () => worker.postMessage({bytes, previous, name, reuseHash, reviewOnly: true}, [bytes.buffer]);
      worker.onerror = () => {
        if (ready) reject(new Error("Workbook worker stopped unexpectedly"));
        else resolve(fullCheck(bytes, previous, name, undefined, undefined, reuseHash, early, true));
      };
      worker.onmessage = async ({data}) => {
        if (data.early) {
          early(data.early);
        } else if (data.phase) {
          progress(path, data.phase);
        } else if (data.ready) {
          ready = true;
          send();
        } else if (data.inflate) {
          try {
            const inflated = await invoke("inflate_entry", data.inflate);
            worker.postMessage({inflated}, [inflated]);
          } catch (error) {
            worker.postMessage({error: String(error)});
          }
        } else if (data.error) reject(new Error(data.error));
        else {
          reusable = true;
          resolve(data.result);
        }
      };
      if (warm) send();
    });
  } finally {
    if (reusable) {
      worker.onmessage = null;
      worker.onerror = discardIdle;
      idle = {path, worker, timer: setTimeout(discardIdle, 60000)};
    } else worker.terminate();
    running = null;
  }
}

function closeReport() {
  folders.close();
  visible = null;
  $("workbooks-section").hidden = false;
  $("details").hidden = true;
  $("report").replaceChildren();
  $("report-name").textContent = "";
  window.scrollTo(0, 0);
}
$("close-report").addEventListener("click", closeReport);
await listen("forget-workbook", ({payload: path}) => {
  if (idle?.path === path) discardIdle();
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
  if (setup.active) setup.leave();
  const data = reports.get(path);
  if (!data) {
    closeReport();
    showError("Report no longer in memory. The next save will refresh it.");
    return;
  }
  const entry = JSON.parse(new TextDecoder().decode(data));
  const preserve = visible === path && keepPosition;
  const scroll = window.scrollY;
  const sections = new Map(preserve ? [...$("report").querySelectorAll("[data-section]")].map(d => [d.dataset.section, d.open]) : []);
  folders.close();
  visible = path;
  $("report-name").textContent = entry.name;
  $("report-name").removeAttribute("data-phase");
  $("report").innerHTML = renderReview(entry, exceptions.get(path) ?? new Set(), historyByPath.get(path) ?? [], canNavigate);
  for (const section of $("report").querySelectorAll("[data-section]")) {
    if (sections.has(section.dataset.section)) section.open = sections.get(section.dataset.section);
  }
  $("workbooks-section").hidden = true;
  $("details").hidden = false;
  $("active-status").textContent = "";
  if (preserve) window.scrollTo(0, scroll);
  if (!keepPosition) {
    closeSettings();
    $("report-name").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}

$("report").addEventListener("click", async event => {
  const button = event.target.closest("button");
  const path = visible;
  if (!button || !path) return;
  const {sheet, cell, toggle, feedback, rule} = button.dataset;
  button.disabled = true;
  try {
    if (feedback) {
      await invoke("open_link", {url: feedbackEmail(feedback, {rule, ...about})});
    } else if (cell) {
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

await listen("show-finding", ({payload}) => {
  const [path, key] = payload ?? [];
  const data = reports.get(path);
  if (!data) {
    closeReport();
    showError("This report is no longer available. Reopen the spreadsheet to check it again.");
    return;
  }
  showReport(path);
  const {review} = JSON.parse(new TextDecoder().decode(data));
  if (!revealFinding($("report"), review, key)) {
    showError("The alert is no longer in the latest report.");
  }
});

function enqueue(request) {
  const {path, id} = request;
  if (current.get(path) >= id) return;
  folders.interrupt();
  current.set(path, id);
  progress(path, "Queued");
  if (running?.path === path) running.cancel();
  const queued = performance.now();
  queue = queue.then(() => checkSave(request, queued)).catch(showError);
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

async function checkSave({id, path, name}, queued) {
  const live = () => current.get(path) === id;
  if (!live()) return;
  try {
    progress(path, "Reading spreadsheet…");
    const started = performance.now();
    const bytes = new Uint8Array(await invoke("check_bytes", {id}));
    const loaded = performance.now();
    if (!live()) return;
    let result;
    let next;
    const streamed = bytes[0] === 123;
    if (streamed) { // JSON summary instead of a PK ZIP archive.
      result = limited(JSON.parse(new TextDecoder().decode(bytes)));
    } else {
      progress(path, "Opening worksheets…");
      const previous = snapshots.get(path);
      const lastReport = reports.get(path);
      const last = previous && lastReport ? JSON.parse(new TextDecoder().decode(lastReport)) : null;
      const reuseHash = last?.review && !last.review.incomplete ? last.review.sha256 : null;
      const checked = await analyze(path, bytes, previous, name, reuseHash);
      next = checked.next;
      const review = checked.unchanged ? {...last.review, ...checked.facts} : checked.review;
      Object.assign(review.timings, {
        queueMs: started - queued, fileMs: loaded - started,
        bridgeMs: Math.max(0, performance.now() - loaded - review.ms),
      });
      if (!checked.unchanged && previous && last && review.items.some(f => f.kind === "formula_changed")) {
        recognizeRestoration(review, last.review);
      }
      result = {review};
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
      // Keep unresolved keys even on unrelated saves. Only new blocking
      // findings may notify. The payload never includes formula contents.
      for (const f of review.items) {
        if (f.section === "existing" && f.severity === "blocking" && f.notify !== false) {
          status.problems.push({key: alertKey(f), severity: "existing", location: f.location, title: f.title});
        }
      }
    }
    const data = new TextEncoder().encode(JSON.stringify({name, html: review ? "" : html, review, checkedLabel}));
    const fits = data.byteLength <= reports.limit;
    if (!fits) status.summary += " · Report exceeds memory limit";
    if (next && next.byteLength > snapshots.limit) status.summary += " · Snapshot too large to retain";
    const t = review?.timings;
    const profile = t && [t.queueMs, t.fileMs, t.bridgeMs, t.unpackMs, t.readMs, t.inflateMs,
      t.xmlMs, t.lintMs, t.compareMs, t.reviewMs, t.inflateCalls].map(ms => Math.max(0, Math.round(ms || 0)));
    await invoke("finish_check", {...status, id, checkedLabel, profile, report: fits ? path : null});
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

function row(w, i, monitoring) {
  const last = w.last;
  const phase = w.settling ? savePhase(w) : phases.get(w.path) || savePhase(w);
  const tone = !monitoring || w.unavailable ? "idle" : phase ? "busy" : !last ? "idle" :
    last.outcome === "PASS" && last.issues ? "review" : last.outcome.toLowerCase();
  const message = w.unavailable || phase || resultLabel(last);
  const time = last && !phase && !w.unavailable ? timestamp(last, monitoring) : "";
  const check = canCheck(w, monitoring) && !phases.has(w.path);
  return `<li class="${tone}"><div class="grow">
    <b class="filename" title="${esc(w.path)}">${esc(w.name)}</b>
    ${message ? `<div class="state">${esc(message)}</div>` : ""}
    <div class="where">${esc(w.label)}${time ? " · " + time : ""}</div></div>
    ${check ? `<button class="${phase ? "" : "context"}" data-check="${i}" title="Check the saved file on disk">Check now</button>` : ""}
    ${last?.report && !w.unavailable && !phase ? `<button class="${message ? "primary" : "context"}" data-report="${i}">Review</button>` : ""}
    </li>`;
}

async function renderActive() {
  const status = await invoke("active_status");
  const list = status.workbooks;
  order = stableRows(list, order);
  const focus = document.activeElement;
  const focusedPath = focus.closest("#active li")?.querySelector(".filename")?.title;
  $("pause").textContent = status.paused ? "Resume checking" : "Pause checking";
  $("guidance").hidden = list.length > 0 || status.paused || !!status.excel_message;
  activeLabel = status.paused ? "Paused" : status.excel_message ? "Waiting" :
    list.some(w => w.unavailable) ? "Some files couldn’t be checked" : phases.size ? "Checking…" : "Watching";
  updateMonitoring();
  if (visible) {
    const book = list.find(w => w.path === visible);
    $("report-name").setAttribute("data-phase", status.paused ? "Paused · Previous result" :
      book?.unavailable || (book && savePhase(book)) || phases.get(visible) || "");
  }
  const message = status.excel_message ? `<li class="muted">${esc(status.excel_message)}</li>` : "";
  $("active").innerHTML = message + status.notices.map(n => `<li role="status">${esc(n)}</li>`).join("") + list.map((w, i) => row(w, i, !status.paused && !status.excel_message)).join("");
  for (const button of $("active").querySelectorAll("[data-check]")) {
    const {path} = list[Number(button.dataset.check)];
    if (path === focusedPath && focus.hasAttribute("data-check")) button.focus({preventScroll: true});
    button.addEventListener("click", () => invoke("tray_action", {action: "check", path}).catch(showError));
  }
  for (const button of $("active").querySelectorAll("[data-report]")) {
    const {path} = list[Number(button.dataset.report)];
    if (path === focusedPath && focus.hasAttribute("data-report")) button.focus({preventScroll: true});
    button.addEventListener("click", () => showReport(path));
  }
}

function showError(error) {
  $("active-status").textContent = String(error);
  $("active-status").scrollIntoView({block: "nearest"});
}

// What a feedback email says about this app: its version and platform, nothing about a workbook.
let about = {version: "", platform: ""};
const LINKS = {
  website: () => "https://getattestory.com/",
  "whats-new": () => "https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md",
  feedback: () => feedbackEmail("general", about),
};
for (const button of document.querySelectorAll("[data-link]")) {
  button.onclick = () => invoke("open_link", {url: LINKS[button.dataset.link]()}).catch(showError);
}

async function displayPlatform() {
  const {platform, welcomed, version} = await invoke("get_settings");
  about = {version: `Desktop ${version}`, platform: {macos: "macOS", windows: "Windows", linux: "Linux"}[platform] ?? platform};
  $("version").textContent = version;
  if (welcomed === false) setup.start(platform);
  canNavigate = platform === "macos" || platform === "windows";
  $("books-title").textContent = platform === "linux" ? "Open in LibreOffice Calc" : "Open in Excel";
  if (platform === "windows") await folders.start();
}

function closeSettings() {
  if ($("preferences").hidden) return;
  $("preferences").hidden = true;
  $("workspace").hidden = false;
  $("settings").setAttribute("aria-expanded", "false");
  $("settings").focus();
}

async function openSettings() {
  if (setup.active) setup.leave();
  const settings = await invoke("get_settings");
  $("alerts").checked = !settings.alerts_muted;
  $("private").checked = settings.private_alerts;
  $("private").disabled = settings.alerts_muted;
  $("pause").textContent = settings.paused ? "Resume checking" : "Pause checking";
  $("preferences").hidden = false;
  $("workspace").hidden = true;
  $("settings").setAttribute("aria-expanded", "true");
  $("preferences").querySelector("h2").focus();
  if (["macos", "windows"].includes(settings.platform)) {
    $("login").checked = await invoke("launch_at_login", {enabled: null});
    $("login-row").hidden = false;
  }
}

$("settings").onclick = () => $("preferences").hidden ? openSettings().catch(showError) : closeSettings();
$("done").onclick = closeSettings;
$("quit").onclick = () => invoke("tray_action", {action: "quit", path: null}).catch(showError);
$("pause").onclick = async () => {
  $("pause").disabled = true;
  try {
    const {paused} = await invoke("get_settings");
    await invoke("set_paused", {paused: !paused});
    await renderActive();
  } catch (error) { showError(error); }
  finally { $("pause").disabled = false; }
};
for (const id of ["alerts", "private", "login"]) {
  const box = $(id);
  box.onchange = async () => {
    box.disabled = true;
    try {
      if (id === "login") box.checked = await invoke("launch_at_login", {enabled: box.checked});
      else await invoke("set_preferences", id === "alerts" ? {alertsMuted: !box.checked} : {privateAlerts: box.checked});
    } catch (error) { box.checked = !box.checked; showError(error); }
    finally { box.disabled = false; $("private").disabled = !$("alerts").checked; }
  };
}
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (!$("preferences").hidden) closeSettings();
  else if (visible || !$("folder-details").hidden) closeReport();
});
await listen("show-settings", () => openSettings().catch(showError));

// Drawn at most four times a second, however many saves come in (redraw.js).
const statusChanged = coalesced(() => {
  if (!document.hidden) return renderActive().catch(showError);
});
document.addEventListener("visibilitychange", statusChanged);
await listen("status-changed", statusChanged);
await listen("check-requested", (event) => enqueue(event.payload));
for (const request of await invoke("pending_checks")) enqueue(request);
displayPlatform().catch(showError);
statusChanged();
