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

function row(w) {
  const last = w.last;
  const showResult = !w.unavailable && !w.checking && last;
  const meta = [w.label, showResult && last.outcome === "INCOMPLETE" && "Limited check", showResult && ago(last.checked_ms)].filter(Boolean).join(" · ");
  const detail = w.unavailable || (w.checking ? "Checking…" : !last ? "Pending" :
    last.summary || last.headline || RESULT[last.outcome]);
  const review = showResult && last.report
    ? `<button type="button" class="link" data-action="report" data-path="${esc(w.path)}">Review ↗</button>` : "";
  return `<li><div class="name"><b title="${esc(w.path)}">${esc(w.name)}</b></div>
    <div class="meta muted">${esc(meta)}</div>
    <div class="detail"><span>${esc(detail)}</span>${review}</div></li>`;
}

async function render() {
  const s = await invoke("tray_summary");
  $("pill").className = `pill ${s.light}`;
  $("pill").textContent = s.label;
  $("pause").textContent = s.paused ? "Resume checking" : "Pause checking";
  $("pause").disabled = false;
  const message = s.excel_message ? `<li class="muted">${esc(s.excel_message)}</li>` : "";
  $("books").innerHTML = message + s.workbooks.map(row).join("") ||
    '<li class="muted">Open a workbook in Excel to start checking.</li>';
  $("empty").hidden = true;
  for (const button of document.querySelectorAll("[data-action]")) {
    const {action, path} = button.dataset;
    button.addEventListener("click", () => invoke("tray_action", {action, path}).catch(fail));
  }
}

function fail(error) {
  $("empty").textContent = String(error);
  $("empty").hidden = false;
}

$("pause").addEventListener("click", async () => {
  $("pause").disabled = true;
  try {
    const {paused} = await invoke("get_settings");
    await invoke("set_paused", {paused: !paused});
    await render();
  } catch (error) { fail(error); }
  finally { $("pause").disabled = false; }
});

async function setupLogin() {
  const {platform} = await invoke("get_settings");
  if (platform !== "macos" && platform !== "windows") return;
  const card = document.querySelector(".card");
  card.classList.add("fit");
  const observer = new ResizeObserver(() => {
    invoke("fit_popover", {height: Math.ceil(card.getBoundingClientRect().height)}).catch(fail);
  });
  observer.observe(card);
  const login = $("login");
  const set = async enabled => {
    login.setAttribute("aria-checked", String(await invoke("launch_at_login", {enabled})));
  };
  await set(null);
  login.hidden = false;
  login.addEventListener("click", async () => {
    login.disabled = true;
    try { await set(login.getAttribute("aria-checked") !== "true"); }
    catch (error) { fail(error); }
    finally { login.disabled = false; }
  });
}
setupLogin().catch(fail);
for (const action of ["open", "quit"]) {
  $(action).addEventListener("click", () => invoke("tray_action", {action, path: null}).catch(fail));
}
// Drawn at most four times a second, however many saves come in (redraw.js).
await listen("status-changed", coalesced(() => render().catch(fail)));
setInterval(() => render().catch(fail), 30_000); // keeps "min ago" current
render().catch(fail);
