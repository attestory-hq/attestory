import {coverage, onlineOnly, progress} from "./coverage.js";

const $ = id => document.getElementById(id);

export function createSetup(invoke, folders, showDetails) {
  let active = false, desktop = false, skipped = false;
  let latest = null, paused = false, failedLogin = false;

  function update(c, stopped) {
    latest = c;
    paused = stopped;
    if (!active) return;
    const choosing = desktop && !c && !skipped;
    const busy = c?.scanning && !paused;
    const health = coverage(c, paused);
    $("setup-folder").hidden = !choosing;
    $("setup-result").hidden = choosing;
    $("setup-login-row").hidden = choosing || !desktop;
    $("dismiss-welcome").hidden = choosing || !!busy;
    $("setup-title").textContent = choosing ? "Know when a spreadsheet you rely on changes."
      : busy ? "Preparing your folder…" : health.limited ? "Check your folder setup"
      : "You’re all set.";
    $("setup-baseline").hidden = !c || !!busy || !c.covered;
    $("setup-name").textContent = c?.name ?? "";
    $("setup-coverage").textContent = c ? health.text : "You can change these settings at any time.";
    $("setup-online").textContent = busy ? "" : onlineOnly(c);
    $("setup-online").hidden = !$("setup-online").textContent;
    $("setup-retry").hidden = !health.limited || paused || c?.index_unavailable;
    $("setup-review").hidden = !health.limited && !c?.pending;
    progress($("setup-progress"), c, paused);
  }

  function leave() {
    active = false;
    $("welcome").hidden = true;
    $("workspace").hidden = false;
    $("settings").hidden = false;
  }

  async function finish(details) {
    const done = $("dismiss-welcome");
    if (!active || done.disabled) return;
    done.disabled = $("setup-review").disabled = true;
    $("setup-error").textContent = "";
    try {
      if (desktop && !failedLogin) {
        const enabled = $("setup-login").checked;
        try {
          const current = await invoke("launch_at_login", {enabled: null});
          if (current !== enabled && await invoke("launch_at_login", {enabled}) !== enabled) throw Error();
        } catch {
          failedLogin = true;
          $("setup-login").disabled = true;
          $("setup-login").checked = false;
          $("setup-error").textContent = "We couldn’t confirm whether Attestory will start when you sign in. You can try again in Settings.";
          done.textContent = "Continue";
          return;
        }
      }
      await invoke("set_preferences", {welcomed: true});
      leave();
      if (details) await showDetails();
      else await invoke("tray_action", {action: "finish-setup", path: null});
    } catch (e) {
      $(active ? "setup-error" : "active-status").textContent = String(e);
    } finally {
      done.disabled = $("setup-review").disabled = false;
    }
  }

  function start(platform) {
    desktop = platform === "windows" || platform === "macos";
    active = true;
    $("settings").hidden = $("workspace").hidden = true;
    $("welcome").hidden = false;
    if (platform === "macos") $("setup-folder-hint").textContent =
      "Pick the folder where you keep finished spreadsheets. Make sure the files are downloaded to this Mac. Subfolders are included.";
    if (platform === "linux") $("setup-intro").textContent = "Attestory checks spreadsheets you save in LibreOffice Calc.";
    $("where-to-find").textContent = "Attestory will keep checking in the background. " +
      (platform === "macos" ? "You’ll find it in the menu bar." : "You’ll find it in the system tray, near the clock.");
    $("setup-choose").onclick = () => folders.choose();
    $("setup-skip").onclick = () => {
      skipped = true;
      $("setup-error").textContent = "";
      update(latest, paused);
      $("setup-title").focus();
    };
    $("setup-retry").onclick = () => folders.retry();
    $("setup-review").onclick = () => finish(true);
    $("dismiss-welcome").onclick = () => finish(false);
    update(latest, paused);
    $("setup-title").focus();
  }
  return {start, update, leave, get active() { return active; }};
}
