import {noCoverage, coverage, folderHeading, folderLead, progress, reviewRows} from "./coverage.js";
import {coalesced} from "./redraw.js";
import {openRows, stableRows, startClock} from "./freshness.js";
import {freshness, el, linkRow, showTime, tile} from "./screens.js";
import {fileTitle} from "./words.js";

const {invoke} = window.__TAURI__.core;
const {listen} = window.__TAURI__.event;
const $ = id => document.getElementById(id);
const act = (action, path = null) => invoke("tray_action", {action, path}).catch(fail);
const limit = 4;
let order = [];

function row(r) {
  const box = el("div", "row");
  const action = r.job ? "review-folder" : r.report ? "report" : null;
  if (action) {
    const target = r.job ? JSON.stringify({job:r.job, first:r.first}) : r.path;
    const button = linkRow({...r, onClick: () => act(action, target)});
    button.dataset.key = action + target;
    box.append(button);
  } else {
    if (r.mistake) box.append(tile());
    const copy = el("span", "copy");
    const name = el("b", "", r.title);
    name.title = r.hover || r.title;
    copy.append(name);
    if (r.place) copy.append(el("small", "", r.place));
    copy.append(el("small", "", r.sentence));
    showTime(copy, r);
    box.append(copy);
  }
  if (r.reveal) {
    const reveal = el("button", "plain", "Show in folder");
    reveal.dataset.key = "reveal" + r.reveal;
    reveal.onclick = () => act("reveal-closed", r.reveal);
    box.append(reveal);
  }
  // As in the window: a row with a result opens it, so it has no "Check now".
  if (r.canCheck && !action) {
    const check = el("button", "plain", "Check now");
    check.setAttribute("aria-label", "Check now · " + r.title);
    check.dataset.key = "check" + r.path;
    check.onclick = () => act("check", r.path);
    box.append(check);
  }
  return box;
}

async function render() {
  const s = await invoke("tray_summary");
  const c = s.folder;
  order = stableRows(s.workbooks, order);
  const open = openRows(s);
  const findings = s.findings.map(f => ({
    ...f, title: fileTitle(f.path.split(/[\\/]/).pop()), hover: f.path,
    mistake: true, needs: true, sentence: f.message, checked: f.checked_ms, monitoring: !s.paused,
  }));
  const {rows, ordinary} = reviewRows(open, findings);
  const mistakes = rows.length - ordinary.length;
  const state = coverage(c, s.paused);
  const disconnected = !!s.excel_message;
  $("pill").textContent = s.paused ? (mistakes ? "Paused" : "") : disconnected ? "Waiting" :
    c?.offline || c?.index_unavailable ? "Interrupted" :
    s.discovering || c?.scanning || c?.first || open.some(w => w.checking) ? "Checking…" :
    noCoverage(c) || open.some(w => w.unavailable || w.incomplete) ? "" : "Watching";
  $("tray-title").textContent = folderHeading(c, {checked: open.some(r => r.checked), mistakes, paused: s.paused, disconnected,
    closed: ordinary.some(r => r.closed && !r.incomplete), discovering: s.discovering,
    unavailable: ordinary.some(r => r.unavailable), partial: open.some(w => w.incomplete), waiting: ordinary.some(w => w.waiting),
    busy: open.some(w => w.checking)});
  $("tray-lead").textContent = !c ? (s.discovering || open.length || s.paused || disconnected ? "" : "Save a spreadsheet in Excel to check it.")
    : state.limited && !noCoverage(c) && !s.paused && !c.first ? state.text : folderLead(c, s.paused, mistakes);
  freshness($("tray-time"), c, open, s.paused, findings.length > 0);
  progress($("tray-progress"), c, s.paused);
  const focus = document.activeElement?.dataset?.key;
  $("resume").hidden = !s.paused;
  const notes = [s.excel_message].filter(Boolean).map(text => {
    const note = el("div", "row");
    note.setAttribute("role", "status");
    note.append(el("small", "", text));
    return note;
  });
  // Keep complete rows above the footer even with long findings or
  // duplicate filenames. A single very tall item can still scroll.
  const visible = rows.slice(0, limit).map(row);
  $("empty").hidden = true;
  $("books").replaceChildren(...notes, ...visible);
  const list = $("lists");
  while (visible.length > 1 && list.scrollHeight > list.clientHeight + 1) visible.pop().remove();
  $("open").textContent = rows.length > visible.length ? "View all (" + rows.length + ")" : "Open Attestory";
  if (focus) {
    for (const button of document.querySelectorAll("[data-key]")) {
      if (button.dataset.key === focus) button.focus({preventScroll:true});
    }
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
startClock();
document.addEventListener("keydown", event => {
  if (event.key === "Escape") invoke("tray_action", {action: "dismiss", path: null}).catch(fail);
});
$("resume").onclick = async () => {
  $("resume").disabled = true;
  try {
    await invoke("set_paused", {paused: false});
    refresh();
  } catch (error) { fail(error); }
  finally { $("resume").disabled = false; }
};
for (const action of ["open", "settings"]) {
  $(action).addEventListener("click", () => act(action === "open" ? "folder" : action));
}
// Drawn at most four times a second, however many saves come in (redraw.js).
const refresh = coalesced(() => {
  if (!document.hidden) return render().catch(fail);
});
document.addEventListener("visibilitychange", refresh);
await listen("status-changed", refresh);
render().catch(fail);
