// The small window that opens when you click the tray icon: the workbooks
// in use, each with its latest result and report. The figures come from the
// app side.
import {coalesced} from "./redraw.js";

const {invoke} = window.__TAURI__.core;
const {listen} = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

function ago(ms) {
  const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(ms).toLocaleDateString();
}

const RESULT = {PASS: "Passed", FAIL: "Needs a look", INCOMPLETE: "Not fully checked", ERROR: "Couldn't be checked"};

// The worse of a pinned workbook's two results, as the tray counts it.
const shown = (w) => (w.last_pinned && w.last_pinned.outcome !== "PASS" && (!w.last || w.last.outcome === "PASS")) ? w.last_pinned : w.last;

function row(w) {
  if (w.unavailable) return `<li><div class="name"><b title="${esc(w.path)}">${esc(w.name)}</b></div>` +
    `<div class="muted small">${esc(w.label)} • ${esc(w.unavailable)}</div></li>`;
  const last = shown(w);
  const pinnedReport = last && last === w.last_pinned;
  const state = w.checking ? `<span class="st busy">Checking…</span>`
    : !last ? `<span class="st idle">${w.excel ? "Pending" : w.pinned ? "No change yet" : "Waiting for a save"}</span>`
    : `<span class="st ${last.outcome === "PASS" ? "pass" : "fail"}">${esc(RESULT[last.outcome] || last.outcome)}</span>`;
  const detail = w.checking ? "" : last ? `${esc(last.headline)} <span class="muted">${esc(ago(last.checked_ms))}</span>` : "";
  const label = w.pinned && !w.label.startsWith("Pinned") ? `Pinned • ${w.label}` : w.label;
  return `<li><div class="name"><b title="${esc(w.path)}">${esc(w.name)}</b><span>` +
    (last && last.report ? `<button type="button" class="link" data-action="${pinnedReport ? "pinned-report" : "report"}" data-path="${esc(w.path)}">Report</button>` : "") +
    `<button type="button" class="link" data-action="${w.pinned ? "unpin" : "pin"}" data-path="${esc(w.path)}">${w.pinned ? "Unpin" : "Pin"}</button>` +
    `</span></div><div class="muted small">${esc(label)} • ${state}</div>` +
    (detail ? `<div class="detail small">${detail}</div>` : "") + `</li>`;
}

async function render() {
  const s = await invoke("tray_summary");
  $("pill").className = `pill ${s.light}`;
  $("pill").textContent = s.label;
  $("pinned").innerHTML = s.pinned.map(row).join("");
  const discovery = s.excel_message != null;
  const message = s.excel_message ? `<li class="muted">${esc(s.excel_message)}</li>` : "";
  const other = discovery ? s.workbooks.findIndex((w) => !w.excel) : -1;
  $("books").innerHTML = message + s.workbooks.map((w, i) =>
    (i === other ? '<li class="muted">Pins and agent requests</li>' : "") + row(w)).join("") +
    (s.more ? `<li class="muted small">And ${s.more} more in Attestory.</li>` : "");
  $("pinned-head").hidden = !s.pinned.length;
  $("others-head").hidden = !s.pinned.length || !s.workbooks.length;
  $("empty").hidden = discovery || s.workbooks.length + s.pinned.length > 0;
  $("empty").textContent = s.paused ? "Checking is paused."
    : "No workbook in use. Open one in Excel, or let a program save one, and its saves are checked here. Pin the ones you care about most.";
  for (const button of document.querySelectorAll("[data-action]")) {
    const {action, path} = button.dataset;
    const fail = (e) => { $("empty").hidden = false; $("empty").textContent = String(e); };
    button.addEventListener("click", () => (action === "pin" || action === "unpin"
      ? invoke(action, {path}).then(render)
      : invoke("tray_action", {action, path})).catch(fail));
  }
}

$("open").addEventListener("click", () => invoke("tray_action", {action: "open", path: null}).catch(() => {}));
// Drawn at most four times a second, however many saves come in (redraw.js).
await listen("status-changed", coalesced(() => render().catch(() => {})));
setInterval(() => render().catch(() => {}), 30_000); // keeps "min ago" current
render().catch(() => {});
