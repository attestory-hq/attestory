import {coverage} from "./coverage.js";
// The small window that opens when you click the tray icon: the workbooks
// in use, each with its latest result and report. The figures come from the
// app side.
import {coalesced} from "./redraw.js";

import {timestamp, startClock, savePhase, canCheck, stableRows, resultLabel} from "./freshness.js";
startClock();
let order = [];

const {invoke} = window.__TAURI__.core;
const {listen} = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

function row(w, monitoring) {
  const phase = savePhase(w);
  const last = !phase && !w.unavailable && w.last;
  const message = w.unavailable || phase || resultLabel(last);
  const time = last && timestamp(last, monitoring);
  const review = last?.report
    ? `<button class="link ${message ? "" : "context"}" data-action="report" data-path="${esc(w.path)}">Review</button>` : "";
  const check = canCheck(w, monitoring)
    ? `<button class="check ${phase ? "" : "context"}" data-action="check" data-path="${esc(w.path)}" title="Check the saved file on disk">Check now</button>` : "";
  return `<li class="book"><div class="name"><b title="${esc(w.path)}">${esc(w.name)}</b>
    <div class="detail ${last?.outcome === "FAIL" ? "critical" : ""}">${esc(message) || time}</div>
    ${message && time ? `<div class="meta">${time}</div>` : ""}</div>
    <div class="actions">${review}${check}</div></li>`;
}

async function render() {
  const s = await invoke("tray_summary");
  $("pill").className = `pill ${s.light}`;
  $("pill").textContent = s.label === "Up to date" ? "Watching" : s.label;
  const c = s.folder;
  $("tray-folder").hidden = !c;
  if (c) {
    const state = coverage(c, s.paused);
    const hint = c.needs ? c.needs + (c.needs === 1 ? " needs a look" : " need a look")
      : c.changed ? c.changed + " changed" : "";
    $("tray-folder-name").textContent = c.name;
    $("tray-folder-detail").textContent = state.text;
    $("tray-folder-detail").classList.toggle("limited", state.limited);
    const checked = c.checked && !s.paused && !c.offline && !c.scanning
      ? "Last checked at " + new Date(c.checked).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"}) : "";
    $("tray-folder-time").textContent = [hint, checked].filter(Boolean).join(" · ");
    $("tray-folder-open").textContent = c.needs ? "Review" : state.limited ? "Details" : "View";
    $("tray-folder-open").className = c.needs ? "link" : "link context";
    if (!s.paused && s.light !== "fail" && (state.limited || c.needs || c.scanning || s.label === "Ready")) {
      $("pill").textContent = state.label;
      $("pill").className = "pill " + (c.needs ? "fail" : state.limited ? "limited" : "idle");
    }
  }
  order = stableRows(s.workbooks, order);
  const focus = document.activeElement?.dataset;
  const message = s.excel_message ? `<li class="muted">${esc(s.excel_message)}</li>` : "";
  $("books").innerHTML = message + (s.notices ?? []).map(n => `<li role="status">${esc(n)}</li>`).join("") + s.workbooks.map(w => row(w, !s.paused && !s.excel_message)).join("") ||
    (c ? "" : '<li class="muted">Open a spreadsheet in Excel to start checking.</li>');
  $("empty").hidden = true;
  for (const button of document.querySelectorAll("[data-action]")) {
    const {action, path} = button.dataset;
    if (focus?.action === action && focus.path === path) button.focus({preventScroll: true});
    button.onclick = () => invoke("tray_action", {action, path: path ?? null}).catch(fail);
  }
}

function fail(error) {
  $("empty").textContent = String(error);
  $("empty").hidden = false;
}

function fit() {
  const card = document.querySelector(".card");
  card.classList.add("fit");
  const observer = new ResizeObserver(() => {
    invoke("fit_popover", {height: Math.ceil(card.getBoundingClientRect().height)}).catch(fail);
  });
  observer.observe(card);
}
fit();
document.addEventListener("keydown", event => {
  if (event.key === "Escape") invoke("tray_action", {action: "dismiss", path: null}).catch(fail);
});
for (const action of ["open", "settings"]) {
  $(action).addEventListener("click", () => invoke("tray_action", {action, path: null}).catch(fail));
}
// Drawn at most four times a second, however many saves come in (redraw.js).
const refresh = coalesced(() => {
  if (!document.hidden) return render().catch(fail);
});
document.addEventListener("visibilitychange", refresh);
await listen("status-changed", refresh);
render().catch(fail);
