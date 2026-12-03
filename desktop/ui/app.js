// The desktop app's window. The checks are web/attestory-core.mjs, copied in
// unchanged at build time (scripts/sync-core.mjs): the same checks, and the
// same report, as the browser checker.
import {auditFiles} from "./vendor/attestory-core.mjs";

const {invoke} = window.__TAURI__.core;
const {open} = window.__TAURI__.dialog;
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fileName = (path) => path.split(/[\\/]/).pop();

const chosen = {original: null, edited: null};
const LABEL = {passed: "Passed", failed: "Failed", incomplete: "Not checked", not_applicable: "Not applicable"};
const RESULT = {done: "Done", done_wrong: "Done wrong", not_done: "Not done", unverified: "Unverified"};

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
    const report = await auditFiles(original, edited, null, {artifact: fileName(chosen.edited)});
    $("receipt").innerHTML = receiptHtml(report);
    $("status").textContent = chosen.original ? "Done." : "Done. Without the original, changes couldn't be compared.";
  } catch (error) {
    $("status").textContent = `Couldn't check the workbook: ${error.message ?? error}`;
  }
}

// ------------------------------------------------------------------ receipt

function findingHtml(f) {
  return `<div class="finding"><b>${esc(f.title)}</b> <span class="where">${esc(f.location)}</span>` +
    `<div>${esc(f.explanation)}</div>${f.next_step ? `<div class="where">What to do: ${esc(f.next_step)}</div>` : ""}</div>`;
}

function findingsHtml(title, items, open) {
  if (!items.length) return "";
  const body = items.slice(0, 100).map(findingHtml).join("") +
    (items.length > 100 ? `<p class="muted">And ${items.length - 100} more.</p>` : "");
  return open ? `<h3>${esc(title)}</h3>${body}` : `<details><summary>${esc(title)} (${items.length})</summary>${body}</details>`;
}

function changeListHtml(list) {
  if (!list) return "";
  if (list.status !== "found") return `<h3>Requested changes</h3><p>${esc(list.reason)}</p>`;
  const rows = (list.requests || []).filter((r) => r.current).map((r) => {
    const detail = r.checks.filter((c) => c.result !== "passed" && c.detail).map((c) => c.detail).join(" ");
    return `<li><span class="st ${esc(r.result)}">${esc(RESULT[r.result] || r.result)}</span>` +
      `<span class="grow">${esc(r.id)}. ${esc(r.request)}${detail ? ` <span class="where">${esc(detail)}</span>` : ""}</span></li>`;
  }).join("");
  const unrequested = list.unrequested && list.unrequested.length
    ? `<p><b>Edited without a request:</b> ${esc(list.unrequested.slice(0, 20).join(", "))}</p>` : "";
  return `<h3>Requested changes</h3><p>${esc(list.summary || list.reason)}</p><ul class="rows">${rows}</ul>${unrequested}`;
}

function receiptHtml(report) {
  const f = report.findings;
  const knockOn = new Set(report.knock_on_changes || []);
  const result = (x) => x.kind === "value_changed" && knockOn.has(x.location);
  const info = f.filter((x) => x.severity === "info");
  const checks = report.checks.map((c) =>
    `<li><span class="st ${esc(c.status)}">${esc(LABEL[c.status] || c.status)}</span>` +
    `<span class="grow">${esc(c.label)}${c.detail ? ` <span class="where">${esc(c.detail)}</span>` : ""}</span></li>`).join("");
  const calculated = report.calculated_results || [];
  return `<div><span class="stamp ${esc(report.outcome)}">${esc(report.outcome)}</span>` +
    `<span class="headline">${esc(report.headline)}</span></div>` +
    (report.edit_summary ? `<p>${esc(report.edit_summary)}</p>` : "") +
    changeListHtml(report.change_list) +
    findingsHtml("Needs attention", f.filter((x) => x.severity === "blocking"), true) +
    findingsHtml("Worth a look", f.filter((x) => x.severity === "review"), true) +
    findingsHtml("Other changes", info.filter((x) => !result(x)), false) +
    findingsHtml("Values changed as a result", info.filter(result), false) +
    `<h3>What was checked</h3><ul class="rows">${checks}</ul>` +
    (calculated.length ? `<p class="muted">${calculated.length} formula result(s) weren't saved in the file, so Attestory calculated them from the saved values.</p>` : "") +
    `<h3>Not checked</h3><ul>${report.not_inspected.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` +
    `<p class="muted">Edited file SHA-256: ${esc(report.candidate_sha256)}</p>`;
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
refresh().catch((error) => { $("status").textContent = String(error); });
