import {relayInflate, wakeWorker} from "./inflate.js";
import {createSetup} from "./setup.js";
import {createFolder} from "./folder.js";
// The desktop app's window. It stays loaded while hidden: the checks of
// saved workbooks run here. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
import {Cache, PendingEdits} from "./session.js";
import {coalesced} from "./redraw.js";
import {fullCheck} from "./report.js";
import {esc, renderReview, jumpButton} from "./review-view.js";
import {alertKey, describeReview, recognizeRestoration} from "./review.js";
import {itemSentence, openModel, openSentence} from "./open-model.js";
import {feedbackEmail} from "./vendor/attestory-core.mjs";

import {startClock, openRows, stableRows} from "./freshness.js";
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
  if (!document.hidden) statusChanged();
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
const unresolved = new PendingEdits();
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
async function showFolder(target) {
  if (setup.active) return;
  closeSettings();
  closeReport();
  const refreshed = await folders.refresh();
  if (target && refreshed) folders.reviewTarget(target);
  else if (!$("folder-list").hidden) $("folder-heading").focus();
  else await openSettings();
}
$("folder-manage").onclick = () => openSettings().catch(showError);
await listen("review-folder", ({payload}) => showFolder(JSON.parse(payload)).catch(showError));
await listen("show-folder", () => showFolder().catch(showError));
let queue = Promise.resolve();
let running;

// The queue is serial. Keep at most one warm worker, for the next save of
// any spreadsheet: before a different one, it forgets the ZIP parts it kept.
// Its message handlers and buffers aren't retained.
let idle;
function discardIdle() {
  if (!idle) return;
  clearTimeout(idle.timer);
  idle.worker.terminate();
  idle = null;
}

async function analyze(path, bytes, previous, name, reuseHash, pending) {
  const early = kind => {
    const label = {formula_replaced: "A formula was replaced", formula_removed: "A formula was deleted",
      range_narrowed: "A formula’s range got shorter", reference_error: "A formula may point to deleted cells"}[kind];
    if (label) progress(path, label + ". Checking the other formulas…");
  };
  const preparing = performance.now();
  if (idle && idle.path !== path) {
    try { idle.worker.postMessage({forget: true}); }
    catch { discardIdle(); }
  }
  let worker;
  if (idle) {
    const id = current.get(path);
    clearTimeout(idle.timer);
    worker = idle.worker;
    idle = null;
    const awake = await wakeWorker(worker);
    if (!awake || current.get(path) !== id) {
      worker.terminate();
      if (current.get(path) !== id) throw new Error("Check cancelled");
      worker = null;
    }
  }
  const warm = !!worker;
  if (!warm) {
    try {
      worker = new Worker("./check-worker.js", {type: "module"});
    } catch {
      return fullCheck(bytes, previous, name, undefined, undefined, reuseHash, early, true, pending);
    }
  }
  let reusable = false;
  try {
    return await new Promise((resolve, reject) => {
      running = {path, cancel: () => reject(new Error("Check cancelled"))};
      let ready = warm;
      let startupMs;
      const send = () => {
        startupMs = performance.now() - preparing;
        worker.postMessage({bytes, previous, name, reuseHash, pending, reviewOnly: true}, [bytes.buffer]);
      };
      worker.onerror = () => {
        if (ready) reject(new Error("The check stopped unexpectedly"));
        else resolve(fullCheck(bytes, previous, name, undefined, undefined, reuseHash, early, true, pending));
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
          await relayInflate(worker, data.inflate, invoke);
        } else if (data.error) reject(new Error(data.error));
        else {
          reusable = true;
          const timings = data.result.review?.timings ?? data.result.facts?.timings;
          if (timings) Object.assign(timings, {startupMs, warm});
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
  folders.restoreList();
}
await listen("forget-workbook", ({payload: path}) => {
  // Keep only the loaded code for a quick reopen. Worker messages are
  // ordered, so its workbook cache clears before the next wake or read.
  if (idle?.path === path) {
    try { idle.worker.postMessage({forget: true}); }
    catch { discardIdle(); }
  }
  current.delete(path);
  historyByPath.delete(path);
  exceptions.delete(path);
  phases.delete(path);
  if (running?.path === path) running.cancel();
  // Retain the bounded alignment data only while there is an unresolved edit.
  if (!unresolved.has(path)) snapshots.forget(path);
  reports.forget(path);
  if (visible === path) closeReport();
});

// A spreadsheet open in Excel, on the same screen as a folder's file.
// "Details" is its full report as before.
const ids = new Map();
// Anchor the review to a finding, not a row number. If the finding goes
// away, never transfer an action (especially Intentional) to its neighbour.
function reviewAnchor() {
  const rows = [...document.querySelectorAll("#folder-items [data-review-key]")];
  const focus = document.activeElement;
  const selected = rows.find(row => row.contains(focus));
  const anchor = selected ?? rows.find(row => row.getBoundingClientRect().bottom > 0);
  if (!anchor) return null;
  const top = anchor.getBoundingClientRect().top;
  if (!selected && (top >= window.innerHeight || !window.scrollY)) return null;
  const key = anchor.dataset.reviewKey;
  const action = selected && focus.textContent;
  return () => {
    const current = [...document.querySelectorAll("#folder-items [data-review-key]")]
      .find(row => row.dataset.reviewKey === key);
    if (!current) {
      if (selected) $("folder-name").focus();
      return;
    }
    window.scrollBy(0, current.getBoundingClientRect().top - top);
    if (selected) {
      const target = [...current.querySelectorAll("button")].find(b => b.textContent === action)
        ?? (current.matches("button") ? current : $("folder-name"));
      target.focus({preventScroll: true});
    }
  };
}

function showReport(path, keepPosition = false) {
  if (setup.active) setup.leave();
  const data = reports.get(path);
  if (!data) {
    closeReport();
    showError("Report no longer in memory. The next save will refresh it.");
    return;
  }
  const entry = JSON.parse(new TextDecoder().decode(data));
  const ignored = exceptions.get(path) ?? new Set();
  const report = $("open-report");
  const opened = keepPosition && visible === path
    ? [...report.querySelectorAll("[data-section][open]")].map(d => d.dataset.section) : [];
  const scroll = window.scrollY;
  const restore = keepPosition && visible === path && $("open-report").hidden ? reviewAnchor() : null;
  if (!keepPosition) closeSettings();
  const model = entry.review ? openModel(entry.review, ignored)
    : {complete: false, compared: true, mistakes: [], changes: []};
  folders.showOpen({id: ids.get(path) ?? "", name: entry.name, path, model,
    details: renderReview(entry, ignored, historyByPath.get(path) ?? [], canNavigate),
    onIntentional: signature => toggle(path, signature).catch(showError)});
  visible = path;
  for (const id of opened) {
    const section = report.querySelector(`[data-section="${id}"]`);
    if (section) section.open = true;
  }
  $("active-status").textContent = "";
  if (keepPosition) window.scrollTo(0, scroll);
  restore?.();
}

// The possible mistakes this check lists, by rule and cell, and those set
// aside with "It’s intentional": the folder's comparison of the same file
// follows them. What a check doesn't list, it says nothing about.
const flaggedKeys = review => [...new Set(review.items
  .filter(f => f.signature && f.severity === "blocking").map(alertKey))];
const asideKeys = (review, ignored) => [...new Set(review.items
  .filter(f => f.signature && f.severity === "blocking" && ignored.has(f.signature)).map(alertKey))];

// Mark one finding intentional, or restore it.
async function toggle(path, signature) {
  const data = reports.get(path);
  if (!data) throw Error("Reopen the latest check before changing a finding.");
  const {review, checkedLabel} = JSON.parse(new TextDecoder().decode(data));
  const ignored = new Set(exceptions.get(path));
  if (!ignored.delete(signature)) ignored.add(signature);
  const status = describeReview(review, ignored);
  const headline = openSentence(openModel(review, ignored));
  await invoke("review_status", {path, checkedLabel, outcome: status.outcome, headline, issues: status.issues, summary: status.summary,
    aside: asideKeys(review, ignored), flagged: flaggedKeys(review)});
  if (reports.get(path) !== data) return;
  exceptions.set(path, ignored);
  unresolved.remember(path, review, ignored);
  if (visible === path) showReport(path, true);
  renderActive().catch(showError);
}

$("open-report").addEventListener("click", async event => {
  const button = event.target.closest("button");
  const path = visible;
  if (!button || !path) return;
  const {sheet, cell, toggle: index, feedback, rule} = button.dataset;
  button.disabled = true;
  try {
    if (feedback) {
      await invoke("open_link", {url: feedbackEmail(feedback, {rule, ...about})});
    } else if (cell) {
      // Only the file's ID goes to Rust, never its path.
      const message = await invoke("show_cell", {source: "open", id: ids.get(path) ?? "", hash: null, sheet, cell});
      $("folder-shown").textContent = message;
    } else if (index !== undefined) {
      const {review} = JSON.parse(new TextDecoder().decode(reports.get(path) ?? new Uint8Array()) || "{}");
      const signature = review?.items[Number(index)]?.signature;
      if (!signature) throw Error("Reopen the latest check before changing a finding.");
      await toggle(path, signature);
    }
  } catch (error) { showError(error); }
  finally { button.disabled = false; }
});

await listen("show-report", ({payload: path}) => { closeSettings(); showReport(path); });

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
  if (!review?.items.some(f => f.signature && alertKey(f) === key)) {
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
  return {outcome: "INCOMPLETE", headline: "Only partly checked, because it’s very large", summary, html,
    issues: errors + overwritten + deleted, problems: []};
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
      progress(path, "Reading spreadsheet…");
      const lastReport = reports.get(path);
      const last = lastReport ? JSON.parse(new TextDecoder().decode(lastReport)) : null;
      const previous = last || unresolved.has(path) ? snapshots.get(path) : undefined;
      const reuseHash = previous && last?.review && !last.review.incomplete ? last.review.sha256 : null;
      const pending = last?.review && !last.review.incomplete
        ? last.review.items.filter(f => f.pendingEdit && f.signature)
        : unresolved.read(path);
      const cached = !last && previous && pending.length ? await unresolved.unchanged(path, bytes) : null;
      if (!live()) return;
      const checked = cached ? {review: cached, next: previous}
        : await analyze(path, bytes, previous, name, reuseHash, pending);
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
      // The tray and alerts say what the window says: the same sentence.
      status.headline = openSentence(openModel(review, ignored));
      const sentences = new Map(review.items.filter(f => f.signature).map(f => [alertKey(f), itemSentence(f)]));
      status.problems = status.problems.map(p => ({...p, title: sentences.get(p.key) ?? p.title}));
      // Keep unresolved keys even on unrelated saves. Only new blocking
      // findings may notify. The payload never includes formula contents.
      for (const f of review.items) {
        if (f.section === "existing" && f.severity === "blocking" && f.notify !== false) {
          status.problems.push({key: alertKey(f), severity: "existing", location: f.location, title: itemSentence(f)});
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
    await invoke("finish_check", {...status, id, checkedLabel, profile, report: fits ? path : null,
      aside: review ? asideKeys(review, ignored) : null, flagged: review ? flaggedKeys(review) : null,
      workerStartMs: t?.startupMs == null ? null : Math.round(t.startupMs),
      reusedReopen: !!t?.reusedReopen, unverified: !!review?.unverified});
    if (!live()) return;
    exceptions.set(path, ignored);
    unresolved.remember(path, review, ignored);
    remember(path, status, checkedLabel);
    if (next) snapshots.set(path, next);
    else if (streamed || review?.unverified) snapshots.forget(path);
    reports.set(path, data);
    if (visible === path) showReport(path, true);
  } catch (error) {
    if (!live()) return;
    if (visible === path) closeReport();
    reports.forget(path);
    const checkedLabel = when(Date.now());
    const reason = error.message ?? String(error);
    remember(path, {headline: "Check stopped", summary: reason}, checkedLabel);
    const limited = /limit reached|exceeds|too many (workbook )?parts/i.test(reason);
    await invoke("finish_check", {id, outcome: limited ? "INCOMPLETE" : "ERROR", summary: null,
      problems: null, issues: 0, report: null, checkedLabel,
      headline: limited ? `Check stopped: ${reason}` : `Couldn't be checked: ${reason}`});
  } finally {
    if (live()) {
      phases.delete(path);
      // The review can stay open while Excel is in front. Keep the list
      // behind it current even when visibility throttles status events.
      if (visible === path || document.hidden) renderActive().catch(showError);
      else statusChanged();
    }
  }
}
// ------------------------------------------------------------------ workbooks in use

// Open spreadsheets, for the list: the title, one sentence, and the review indicator
// when one has a possible mistake.
let activeRevision = 0;
async function renderActive() {
  const revision = ++activeRevision;
  const status = await invoke("active_status");
  if (revision !== activeRevision) return;
  const list = status.workbooks;
  order = stableRows(list, order);
  $("pause").textContent = status.paused ? "Resume checking" : "Pause checking";
  activeLabel = status.paused ? "Paused" : status.excel_message ? "Waiting" :
    list.some(w => w.unavailable) ? "Some files couldn’t be checked" : phases.size ? "Checking…" : "Watching";
  updateMonitoring();
  for (const w of list) ids.set(w.path, w.id);
  const rows = openRows(status, phases);
  for (const r of rows) {
    if (r.reveal) r.onReveal = () => invoke("tray_action", {action: "reveal-closed", path: r.reveal}).catch(showError);
    if (r.report) r.onClick = () => showReport(r.path);
    else if (r.canCheck) r.onCheck = () => invoke("tray_action", {action: "check", path: r.path}).catch(showError);
  }
  folders.setOpen(rows, [status.excel_message].filter(Boolean), !!status.excel_message, status.paused, status.discovering);
  if (visible && !list.some(w => w.path === visible && w.last?.report)) {
    // Closed with no report left: back to the list.
    if (!reports.get(visible)) closeReport();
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
  downloads: () => "https://getattestory.com/#downloads",
  "whats-new": () => "https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md",
  feedback: () => feedbackEmail("general", about),
};
for (const button of document.querySelectorAll("[data-link]")) {
  button.onclick = () => invoke("open_link", {url: LINKS[button.dataset.link]()}).catch(showError);
}

async function displayPlatform() {
  const {platform, welcomed, version, built} = await invoke("get_settings");
  about = {version: `Desktop ${version}`, platform: {macos: "macOS", windows: "Windows", linux: "Linux"}[platform] ?? platform};
  $("version").textContent = version;
  // How old this version is. The app never asks the network: "Check for
  // updates" only opens the website.
  const days = built ? Math.floor((Date.now() - built) / 86400000) : 0;
  $("version-age").textContent = days > 90 ? " · This version is " + Math.floor(days / 30) + " months old." : "";
  if (welcomed === false) setup.start(platform);
  canNavigate = platform === "macos" || platform === "windows";
  folders.setPlatform(platform);
  if (["macos", "windows"].includes(platform)) await folders.start();
  if (!setup.active) reveal();
}
// Nothing shows until the app knows which screen it needs: setup, or the
// list once the folder's first view is drawn.
function reveal() {
  $("workspace").hidden = false;
  $("settings").hidden = false;
}

function closeSettings() {
  if ($("preferences").hidden) return;
  // A message belongs to the screen it was said on.
  $("active-status").textContent = "";
  $("preferences").hidden = true;
  $("workspace").hidden = false;
  $("settings").setAttribute("aria-expanded", "false");
  $("settings").textContent = "Settings";
  $("settings").focus();
}

async function openSettings() {
  if (setup.active) setup.leave();
  const settings = await invoke("get_settings");
  $("alerts").checked = !settings.alerts_muted;
  $("private").checked = settings.private_alerts;
  $("private").disabled = settings.alerts_muted;
  $("pause").textContent = settings.paused ? "Resume checking" : "Pause checking";
  $("active-status").textContent = "";
  $("preferences").hidden = false;
  $("workspace").hidden = true;
  $("settings").setAttribute("aria-expanded", "true");
  $("settings").textContent = "← Back";
  $("about-data").hidden = true;
  $("about-data-link").setAttribute("aria-expanded", "false");
  $("preferences").querySelector("h1").focus();
  window.scrollTo(0, 0);
  if (["macos", "windows"].includes(settings.platform)) {
    // As in setup: outside Applications, no switch that can't work, but
    // what to do instead.
    const can = await invoke("can_launch_at_login").catch(() => true) !== false;
    $("login-hint").textContent = can ? "" : "To start Attestory when you sign in, move it to Applications first.";
    $("login-hint").hidden = can;
    $("login-row").hidden = !can;
    if (can) $("login").checked = await invoke("launch_at_login", {enabled: null});
  }
}

$("settings").onclick = () => $("preferences").hidden ? openSettings().catch(showError) : closeSettings();
$("about-data-link").onclick = () => {
  $("about-data").hidden = !$("about-data").hidden;
  $("about-data-link").setAttribute("aria-expanded", String(!$("about-data").hidden));
};
$("quit").onclick = () => invoke("tray_action", {action: "quit", path: null}).catch(showError);
async function setPaused(button, paused) {
  button.disabled = true;
  try {
    await invoke("set_paused", {paused: paused ?? !(await invoke("get_settings")).paused});
    await renderActive();
  } catch (error) { showError(error); }
  finally { button.disabled = false; }
}
$("pause").onclick = () => setPaused($("pause"));
$("home-resume").onclick = () => setPaused($("home-resume"), false);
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
// Escape closes the innermost thing: a question asked in place first
// ("Stop watching?", "Mark as reviewed?"), then the screen.
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (!$("preferences").hidden) {
    if (!$("stop-confirm").hidden) $("stop-keep").click();
    else closeSettings();
  } else if (!$("folder-details").hidden) {
    if (!$("folder-confirm").hidden) $("folder-keep").click();
    else closeReport();
  }
});
await listen("show-settings", () => openSettings().catch(showError));

// Drawn at most four times a second, however many saves come in (redraw.js).
// Excel can be in front for an entire editing session. A hidden window
// still needs the latest workbook list when the user returns.
const statusChanged = coalesced(() => renderActive().catch(showError));
document.addEventListener("visibilitychange", statusChanged);
await listen("status-changed", statusChanged);
await listen("check-requested", (event) => enqueue(event.payload));
for (const request of await invoke("pending_checks")) enqueue(request);
displayPlatform().catch(error => {
  if (!setup.active) reveal();
  showError(error);
});
statusChanged();
