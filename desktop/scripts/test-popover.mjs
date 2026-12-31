// Exercise the production popover in Edge with synthetic Excel status data.
// No workbook, credentials or real login item are needed.
import {once} from "node:events";
import {spawn} from "node:child_process";
import {mkdtempSync, readFileSync, writeFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";

const browser = process.env.BROWSER_EXE ||
  join(process.env["ProgramFiles(x86)"], "Microsoft/Edge/Application/msedge.exe");
const temp = mkdtempSync(join(tmpdir(), "attestory-menu-"));
const ui = new URL("../ui/", import.meta.url);
const read = name => readFileSync(new URL(name, ui), "utf8");
const page = read("popover.html").replace("<head>", `<head><base href="${ui.href}">`)
  .replace('src="popover.js"', "");
// A page opened from a file can't import a module by a relative path, and
// neither can a data: module. Each UI module becomes a data: module whose
// relative imports point at the others' data: modules, so modules that
// import each other still load once each.
const relative = /from "\.\/([\w./-]+)"/g;
const urls = new Map(), loading = new Set();
function moduleUrl(name) {
  if (urls.has(name)) return urls.get(name);
  if (loading.has(name)) throw Error("Import cycle through " + name);
  loading.add(name);
  const code = read(name).replace(relative, (_, dependency) => `from "${moduleUrl(dependency)}"`);
  urls.set(name, "data:text/javascript;base64," + Buffer.from(code).toString("base64"));
  return urls.get(name);
}
// popover.js itself stays in the page, so the test can call its functions.
const script = read("popover.js").replace(relative, (_, dependency) => `from "${moduleUrl(dependency)}"`);
const mock = `
// The page's own error, for the message below when it fails.
addEventListener("error", event => document.body.dataset.error = event.message);
addEventListener("unhandledrejection", event => document.body.dataset.error = String(event.reason));
let clean = false, paused = false, resumed = false, notices = [];
let count = 1, folder = null, excel = null, findings = [];
window.__TAURI__ = {
  event: {listen: async () => {}},
  core: {invoke: async (name, args) => {
    if (name === "set_paused") { resumed = args.paused === false; return; }
    if (name === "get_settings") return {platform: "windows"};
    if (name === "launch_at_login") return false;
    if (name === "fit_popover") return;
    if (name !== "tray_summary") throw Error(name);
    return {findings, folder, excel_message: excel, notices, paused, workbooks: Array.from({length: count}, (_, i) => ({
      name: "Quarterly forecast for the whole financial year with a very long filename.xlsx", path: "C:/Forecast " + i + ".xlsx",
      label: "Active in Excel", last: {issues: 123, outcome: clean ? "PASS" : "FAIL", report: true, checked_ms: Date.now(),
        headline: "A formula was replaced by a number, and 1 more"}
    }))};
  }}
};
`;
const view = moduleUrl("review-view.js");
const test = `
document.body.style.width = "380px";
await document.fonts.ready;
// At most four rows, and never more than fit above the footer: the rest
// are behind "View all".
for (count of [1, 6]) {
  await render();
  const card = document.querySelector(".card");
  const height = card.offsetHeight;
  const scrolls = $("lists").scrollHeight > $("lists").clientHeight + 1;
  const shown = document.querySelectorAll("[data-key^=report]").length;
  if (!$("settings") || scrolls || height > 480 || (count === 1 && height >= 320) ||
      (count === 1 ? shown !== 1 : shown < 1 || shown > 4) ||
      document.querySelectorAll(".review-indicator[aria-label]").length !== shown ||
      $("open").textContent !== (count === 1 ? "Open Attestory" : "View all (6)") ||
      $("tray-title").textContent !== count + (count === 1 ? " spreadsheet" : " spreadsheets") + " to check")
    throw Error("Incorrect height, scrolling or controls");
  if (!$("resume").hidden) throw Error("Resume visible while watching");
  for (const item of document.querySelectorAll("button:not([hidden]), .row b, .row small")) {
    const rect = item.getBoundingClientRect();
    if (rect.left < 0 || rect.right > 380 || !rect.width) throw Error("Horizontal overflow");
  }
  if ($("open").getBoundingClientRect().bottom > height) throw Error("Footer clipped");
  // Each row has a result to open: none offers "Check now".
  if ($("books").textContent.includes("Check now")) throw Error("Check now beside a result");
}
clean = true;
count = 7;
notices = [{name:"Final.xlsx", outcome:"INCOMPLETE", message:"Final save could not be fully checked"}];
await render();
if (!$("books").firstElementChild?.textContent.includes("Final save could not be fully checked"))
  throw Error("Incomplete check hidden behind clean workbooks");
notices = [];
clean = false;
// A possible mistake the folder found is listed too, and opens its review.
count = 1;
findings = [{path: "C:/Clients/Budget.xlsx", job: {id: "b", hash: "h", base: "s"}, message: "A formula was deleted", first: false, checked_ms: Date.now()}];
await render();
const first = [...$("books").children].find(n => n.textContent.includes("Budget"));
if (!first || !first.textContent.includes("A formula was deleted") ||
    !first.querySelector("[data-key^=review-folder]") || $("tray-title").textContent !== "2 spreadsheets to check")
  throw Error("Folder finding");
findings = [];
// The tray's heading agrees with the window's: files only online,
// protected or too large are normal. Excel not answering says so, unless
// the folder's own progress comes first.
count = 0;
const quiet = "Excel isn’t answering. Attestory will try again.";
for (const [cover, message, heading] of [
  [{name: "Clients", covered: 0, total: 5, online: 5}, null, "No spreadsheets checked in this folder"],
  [{name: "Clients", covered: 0, total: 1, protected: 1}, null, "No spreadsheets checked in this folder"],
  [{name: "Clients", covered: 6, total: 11, online: 3, protected: 1, large: 1}, null, "Watching 6 spreadsheets"],
  [{name: "Clients", covered: 6, total: 6}, quiet, "Waiting for Excel"],
  [{name: "Clients", covered: 6, total: 6, first: {total: 6, left: 2, compares: 0}}, quiet, "Checking 6 spreadsheets"],
  [{name: "Clients", offline: true}, null, "Can’t reach Clients"],
  [{name: "Clients", covered: 6, total: 7, unavailable: 1}, null, "Some checks couldn’t finish"],
  [{name: "Clients", covered: 6, total: 6, stopped: 1}, null, "Some checks couldn’t finish"],
]) {
  folder = cover;
  excel = message;
  await render();
  if ($("tray-title").textContent !== heading) throw Error("Tray heading: " + $("tray-title").textContent + ", not " + heading);
  if (message && [...$("books").children].filter(n => n.textContent === message).length !== 1) throw Error("Excel line");
}
// One open spreadsheet's row: its sentence, its name as text, and "Check
// now" only when a check can start.
const sample = {name: "Book.xlsx", path: "/Book.xlsx", last: {outcome: "PASS", headline: "3 changes", checked_ms: Date.now() - 10000}};
const one = (w, paused = false) => row(openRows({workbooks: [w], paused, excel_message: null})[0]);
if (!one(sample).textContent.includes("3 changes") || one(sample).querySelector("b").textContent !== "Book") throw Error("Sentence");
const named = one({...sample, name: "<b>x</b>.xlsx"});
if (named.querySelector("b").textContent !== "<b>x</b>" || named.querySelectorAll("b").length !== 1) throw Error("Escaping");
const pending = one({...sample, settling: true}).textContent;
if (!pending.includes("Save detected") || pending.includes("3 changes") || !pending.includes("Check now")) throw Error("Settling");
if (one({...sample, checking: true}).textContent.includes("Check now") ||
    one({...sample, last: null}, true).textContent.includes("Check now")) throw Error("Check availability");
const {renderReview, revealFinding} = await import("${view}");
const report = document.createElement("div");
document.body.append(report);
const items = ["A1", "A2"].map(cell => ({
  location: "Sales!" + cell, code: "ERR001", title: "Range", severity: "blocking", section: "existing", signature: cell
}));
const data = {items, compared: true, edits: 0, stopped: [], formulas: 2, checks: 1, sheets: 1, ms: 10};
report.innerHTML = renderReview({review: data, checkedLabel:"now", html:""}, new Set(), [], true);
if (!revealFinding(report, data, JSON.stringify(["ERR001", "Sales!A2"])) ||
    document.activeElement.dataset.finding !== "1" || report.querySelector("details.group:not([open])") ||
    revealFinding(report, data, "stale")) throw Error("Notification target");
folder = null;
excel = null;
paused = true;
await render();
const resume = $("resume").getBoundingClientRect();
if (!resume.width || resume.left < 0 || resume.right > 380 || $("tray-lead").textContent ||
    $("pill").textContent || $("tray-title").textContent !== "Checking paused") throw Error("Paused layout");
await $("resume").onclick();
if (!resumed) throw Error("Resume action");
paused = false;
notices = [{name:"Forecast.xlsx", outcome:"INCOMPLETE", message:"Final save could not be fully checked", reveal:"notice"}];
await render();
const locate = $("books").querySelector("button.plain")?.getBoundingClientRect();
if (!locate?.width || locate.right > 380 || $("tray-title").textContent !== "Some checks couldn’t finish" ||
    $("tray-lead").textContent) throw Error("Closed workbook layout");
document.body.dataset.result = "passed";
`;
try {
  const file = join(temp, "menu.html");
  writeFileSync(file, page.replace("</script>", () => mock + script + test + "</script>"));
  for (const scale of [1, 1.25, 1.5]) {
    const child = spawn(browser, ["--headless", "--no-first-run", "--disable-gpu",
      "--disable-background-networking", "--no-default-browser-check", "--window-size=800,800",
      "--user-data-dir=" + join(temp, "profile-" + scale), "--force-device-scale-factor=" + scale,
      "--virtual-time-budget=2000", "--dump-dom", pathToFileURL(file).href],
      {timeout: 45000, killSignal: "SIGKILL", stdio: ["ignore", "pipe", "inherit"]});
    const closed = once(child, "close");
    let html = "";
    for await (const data of child.stdout) {
      html += data;
      if (process.platform === "darwin" && html.includes("</body></html>")) {
        child.kill();
        break;
      }
    }
    await closed;
    if (!/<body[^>]* data-result="passed"/.test(html)) {
      const error = html.match(/<body[^>]* data-error="([^"]*)"/)?.[1];
      throw Error("Popover layout failed at scale " + scale + (error ? ": " + error : ""));
    }
    console.log("Popover passed at " + scale * 100 + "%");
  }
} finally {
  rmSync(temp, {recursive: true, force: true, maxRetries: 10});
}
