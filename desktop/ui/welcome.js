// The first-run window, shown once: what the app does, where it looks
// (add or remove locations), and notifications.
const {invoke} = window.__TAURI__.core;
const {open} = window.__TAURI__.dialog;
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));

function render(view) {
  $("mac-note").hidden = view.platform !== "macos";
  $("locations").innerHTML = view.locations.length
    ? view.locations.map((path, i) => `<li><span class="grow">${esc(path)}</span>` +
      `<button type="button" data-remove="${i}">Remove</button></li>`).join("")
    : `<li class="muted">No locations: nothing will be checked automatically.</li>`;
  for (const button of $("locations").querySelectorAll("[data-remove]")) {
    const path = view.locations[Number(button.dataset.remove)];
    button.addEventListener("click", async () => render(await invoke("remove_location", {path})));
  }
}

$("add-location").addEventListener("click", async () => {
  const path = await open({directory: true, multiple: false});
  if (path) render(await invoke("add_location", {path}));
});
// A first notification is what makes macOS ask for permission; Windows shows it straight away.
$("notify").addEventListener("click", async () => {
  try {
    await invoke("try_notification");
    $("notify-status").textContent = "Sent. If your system asks, allow notifications from Attestory.";
  } catch (error) {
    $("notify-status").textContent = `Couldn't show a notification: ${error}`;
  }
});
$("done").addEventListener("click", () => invoke("close_welcome"));
render(await invoke("get_settings"));
