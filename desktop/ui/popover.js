// The small window that opens when you click the tray icon: the workbooks
// in use, each with its latest result and report. The figures come from the
// app side.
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

function row(w, i) {
  const last = w.last;
  const state = w.checking ? `<span class="st busy">Checking…</span>`
    : !last ? `<span class="st idle">Waiting for a save</span>`
    : `<span class="st ${last.outcome === "PASS" ? "pass" : "fail"}">${esc(RESULT[last.outcome] || last.outcome)}</span>`;
  const detail = w.checking ? "" : last ? `${esc(last.headline)} <span class="muted">${esc(ago(last.checked_ms))}</span>` : "";
  return `<li><div class="name"><b title="${esc(w.path)}">${esc(w.name)}</b>` +
    (last && last.report ? `<button type="button" class="link" data-report="${i}">Report</button>` : "") + `</div>` +
    `<div class="muted small">${esc(w.label)} • ${state}</div>` +
    (detail ? `<div class="detail small">${detail}</div>` : "") + `</li>`;
}

async function render() {
  const s = await invoke("tray_summary");
  $("pill").className = `pill ${s.light}`;
  $("pill").textContent = s.label;
  $("books").innerHTML = s.workbooks.map(row).join("") +
    (s.more ? `<li class="muted small">And ${s.more} more in Attestory.</li>` : "");
  $("empty").hidden = s.workbooks.length > 0;
  $("empty").textContent = s.paused ? "Checking is paused."
    : "No workbook in use. Open one in Excel, or let a program save one, and its saves are checked here.";
  for (const button of $("books").querySelectorAll("[data-report]")) {
    const w = s.workbooks[Number(button.dataset.report)];
    button.addEventListener("click", () => invoke("tray_action", {action: "report", path: w.path}).catch((e) => { $("empty").hidden = false; $("empty").textContent = String(e); }));
  }
}

$("open").addEventListener("click", () => invoke("tray_action", {action: "open", path: null}).catch(() => {}));
await listen("status-changed", () => render().catch(() => {}));
setInterval(() => render().catch(() => {}), 30_000); // keeps "min ago" current
render().catch(() => {});
