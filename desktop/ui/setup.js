import {checkingLine, coverage, exclusions, onlineOnly, progress} from "./coverage.js";

const $ = id => document.getElementById(id);

export function createSetup(invoke, folders, showDetails) {
  let active = false, desktop = false, skipped = false;
  let mac = false;
  let latest = null, paused = false, failedLogin = false, loginBlocked = false;

  function update(c, stopped) {
    latest = c;
    paused = stopped;
    if (!active) return;
    const choosing = desktop && !c && !skipped;
    const busy = !paused && !c?.offline && !c?.index_unavailable && !!(c?.scanning || c?.first);
    const health = coverage(c, paused);
    $("setup-folder").hidden = !choosing;
    $("setup-result").hidden = choosing;
    // Where sign-in can't work, one line says what to do instead of a box.
    $("setup-login-row").hidden = choosing || !desktop || loginBlocked;
    $("setup-login-hint").hidden = choosing || !loginBlocked;
    $("dismiss-welcome").hidden = choosing || !!busy;
    const limited = health.limited || !!(c && exclusions(c));
    const empty = c && !c.covered && !c.pending && !c.total;
    $("setup-background").hidden = !busy;
    $("welcome").setAttribute?.("data-step", choosing ? "choose" : busy ? "scan" : "finish");
    $("setup-title").textContent = choosing ? "Trust the numbers you work with."
      : busy ? "Checking your spreadsheets…" : limited ? "Check your folder setup"
      : empty ? "Waiting for spreadsheets" : c?.pending || c?.needs ? "Ready for review"
      : c ? "Your folder is connected." : "You’re all set.";
    $("setup-baseline").hidden = !c?.covered || busy || limited;
    $("setup-name").textContent = c?.name ?? "";
    // The online-only explanation below already includes its count.
    const summary = c?.online ? coverage({...c, online: 0}, paused).text : health.text;
    const skipMessage = "Save a spreadsheet in Excel to start checking. You can add a folder later in Settings.";
    $("setup-coverage").textContent = c ? summary : desktop ? skipMessage : "";
    // One line for the whole scan, as in the window and the tray.
    if (busy) $("setup-coverage").textContent = checkingLine(c);
    const found = busy ? c.first?.mistakes ?? 0 : 0;
    $("setup-found").textContent = found ? found + (found === 1 ? " spreadsheet" : " spreadsheets") + " with a possible mistake so far." : "";
    $("setup-found").hidden = !found;
    $("setup-online").textContent = busy || paused || c?.offline || c?.index_unavailable ? "" : onlineOnly(c);
    $("setup-online").hidden = !$("setup-online").textContent;
    $("setup-retry").hidden = busy || !health.limited || paused || c?.index_unavailable;
    $("setup-change").hidden = !empty || busy || limited;
    $("setup-review").hidden = busy || (!limited && !c?.pending && !c?.needs);
    progress($("setup-progress"), c, paused);
  }

  function leave() {
    active = false;
    document.body?.classList?.remove("onboarding");
    $("welcome").hidden = true;
    $("workspace").hidden = false;
    $("settings").hidden = false;
  }

  async function finish(details) {
    const done = $("dismiss-welcome");
    if (!active || done.disabled) return;
    done.disabled = $("setup-background").disabled = $("setup-login").disabled = $("setup-review").disabled = true;
    $("setup-error").textContent = "";
    try {
      if (desktop && !failedLogin && !loginBlocked) {
        const enabled = $("setup-login").checked;
        try {
          const current = await invoke("launch_at_login", {enabled: null});
          if (current !== enabled && await invoke("launch_at_login", {enabled}) !== enabled) throw Error();
        } catch (error) {
          failedLogin = true;
          $("setup-login").disabled = true;
          $("setup-login").checked = false;
          $("setup-error").textContent = mac && String(error).includes("Applications") ? String(error) : "We couldn’t confirm whether Attestory will start when you sign in. You can try again in Settings.";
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
      $("setup-login").disabled = failedLogin || loginBlocked;
      done.disabled = $("setup-background").disabled = $("setup-review").disabled = false;
    }
  }

  function start(platform) {
    desktop = platform === "windows" || platform === "macos";
    active = true;
    mac = platform === "macos";
    document.body?.classList?.add("onboarding");
    $("settings").hidden = $("workspace").hidden = true;
    $("welcome").hidden = false;
    if (platform === "linux") {
      $("setup-intro").textContent = "Attestory checks spreadsheets you save in LibreOffice Calc.";
      $("setup-intro").hidden = false;
    }
    $("where-to-find").textContent = "Closing this window keeps Attestory running. " +
      (platform === "macos" ? "You’ll find it in the menu bar." : "Find it near the clock. You may need to show hidden icons.");
    // On a Mac, only an app in Applications can start at sign-in: say so
    // before Done instead of failing on it.
    if (desktop) invoke("can_launch_at_login").then(ok => {
      if (ok !== false || failedLogin) return;
      loginBlocked = true;
      $("setup-login").checked = false;
      $("setup-login").disabled = true;
      $("setup-login-hint").textContent = "To start Attestory when you sign in, move it to Applications first.";
      update(latest, paused);
    }).catch(() => {});
    $("setup-choose").onclick = () => folders.choose();
    $("setup-skip").onclick = () => {
      skipped = true;
      $("setup-error").textContent = "";
      update(latest, paused);
      $("setup-title").focus();
    };
    $("setup-retry").onclick = () => folders.retry();
    $("setup-change").onclick = async () => {
      $("setup-change").disabled = true;
      $("setup-error").textContent = "";
      try { await folders.refresh("change"); }
      finally { $("setup-change").disabled = false; }
    };
    $("setup-review").onclick = () => finish(true);
    $("setup-background").onclick = () => finish(false);
    $("dismiss-welcome").onclick = () => finish(false);
    update(latest, paused);
    $("setup-title").focus();
  }
  return {start, update, leave, get active() { return active; }};
}
