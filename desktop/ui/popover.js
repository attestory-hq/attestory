import {coverage, folderHeading, folderLead} from "./coverage.js";
// The small window that opens when you click the tray icon: the spreadsheets
// in use, each with its latest result and report. The figures come from the
// app side.
import {coalesced} from "./redraw.js";

import {savePhase, canCheck, stableRows} from "./freshness.js";
let order = [];

const {invoke} = window.__TAURI__.core;
const {listen} = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

// The window's words: its heading, its lead and, for each spreadsheet open
// in Excel, its title and sentence, with the orange tile for a possible
// mistake. Text from a spreadsheet is escaped.
const title = name => String(name ?? "").replace(/\.(xlsx|xlsm)$/i, "");
const plural = (n, one, many) => n + " " + (n === 1 ? one : many);
function row(w, monitoring) {
  const phase = savePhase(w);
  const last = !phase && !w.unavailable && w.last;
  const sentence = w.unavailable || phase || last?.headline || (monitoring ? "Save it to check it." : "Not checked while paused.");
  const mistake = last?.outcome === "FAIL"
    ? '<span class="tile" role="img" aria-label="Possible mistake"></span>' : "";
  const copy = `<span class="copy"><b title="${esc(w.path)}">${esc(title(w.name))}</b><small>${esc(sentence)}</small></span>`;
  if (last?.report) {
    return `<button class="row" data-action="report" data-path="${esc(w.path)}">${mistake}${copy}<span class="chevron" aria-hidden="true">›</span></button>`;
  }
  const check = canCheck(w, monitoring)
    ? `<button class="plain" data-action="check" data-path="${esc(w.path)}">Check now</button>` : "";
  return `<div class="row">${mistake}${copy}${check}</div>`;
}

async function render() {
  const s = await invoke("tray_summary");
  $("pill").textContent = s.label === "Up to date" ? "Watching" : s.label;
  const c = s.folder;
  const monitoring = !s.paused && !s.excel_message;
  const mistakes = (c?.needs ?? 0) + s.workbooks.filter(w => !savePhase(w) && !w.unavailable && w.last?.outcome === "FAIL").length;
  const partial = c?.gaps || c?.offline || c?.index_unavailable || c?.online || c?.protected || c?.unavailable ||
    c?.large || s.excel_message || s.workbooks.some(w => w.unavailable || ["INCOMPLETE", "ERROR"].includes(w.last?.outcome));
  // The window's heading: "Checking 500 spreadsheets" until the first look is done.
  $("tray-title").textContent = folderHeading(c, {mistakes, paused: s.paused, partial,
    busy: s.workbooks.some(w => savePhase(w))});
  const state = coverage(c, s.paused);
  $("tray-lead").textContent = !c ? (s.workbooks.length ? "" : "Save a spreadsheet in Excel to check it.")
    : state.limited && !s.paused && !c.first ? state.text : folderLead(c, s.paused, mistakes);
  order = stableRows(s.workbooks, order);
  const focus = document.activeElement?.dataset;
  const notes = [s.excel_message, ...(s.notices ?? [])].filter(Boolean)
    .map(n => `<div class="row" role="status"><small>${esc(n)}</small></div>`).join("");
  $("books").innerHTML = notes + s.workbooks.map(w => row(w, monitoring)).join("");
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
