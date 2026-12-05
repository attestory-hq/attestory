// The small window that opens when you click the tray icon: the latest
// check's result, and the receipt. The figures come from the app side.
const {invoke} = window.__TAURI__.core;
const {listen} = window.__TAURI__.event;
const $ = (id) => document.getElementById(id);

function ago(ms) {
  const seconds = Math.max(0, Math.round((Date.now() - ms) / 1000));
  if (seconds < 45) return "Checked just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `Checked ${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `Checked ${hours} h ago`;
  return `Checked ${new Date(ms).toLocaleDateString()}`;
}

async function render() {
  const s = await invoke("tray_summary");
  $("pill").className = `pill ${s.light}`;
  $("pill").textContent = s.label;
  const folders = s.folders === 1 ? "1 folder" : `${s.folders} folders`;
  $("where").textContent = s.light === "busy" ? `${s.name} • Checking the saved version…`
    : s.name ? `${s.name} • ${ago(s.checked_ms)}`
    : !s.watching ? "Watching is paused."
    : s.folders ? `Watching ${folders}. No saves checked yet.` : "Add a folder to start watching.";
  $("summary").textContent = s.light === "busy" ? "" : s.summary;
  $("headline").textContent = s.light === "busy" ? "" : s.headline;
  $("receipt").disabled = !s.has_receipt;
  $("approve").hidden = !s.can_approve;
  $("receipt").textContent = s.can_approve ? "Open Receipt" : "Open HTML Receipt";
}

for (const action of ["receipt", "approve", "open"]) {
  $(action).addEventListener("click", () => invoke("tray_action", {action}).catch((e) => { $("headline").textContent = String(e); }));
}
await listen("status-changed", () => render().catch(() => {}));
setInterval(() => render().catch(() => {}), 30_000); // keeps "min ago" current
render().catch(() => {});
