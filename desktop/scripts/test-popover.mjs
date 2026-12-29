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
// Each import is replaced by the module itself; one that doesn't match stops
// the test here rather than as a page that never loads.
const inline = (code, name) => {
  const line = new RegExp('^import \\{[^}]*\\} from "\\./' + name.replace(".", "\\.") + '";$', "m");
  if (!line.test(code)) throw Error("popover.js doesn't import " + name);
  return code.replace(line, () => read(name));
};
const script = ["redraw.js", "freshness.js", "coverage.js"].reduce(inline, read("popover.js"));
const mock = `
let count = 1, folder = null, excel = null;
window.__TAURI__ = {
  event: {listen: async () => {}},
  core: {invoke: async name => {
    if (name === "get_settings") return {platform: "windows"};
    if (name === "launch_at_login") return false;
    if (name === "fit_popover") return;
    if (name !== "tray_summary") throw Error(name);
    return {light: "fail", label: "Needs review", folder, excel_message: excel, workbooks: Array.from({length: count}, () => ({
      name: "Quarterly forecast for the whole financial year with a very long filename.xlsx", path: "C:/Forecast.xlsx",
      label: "Active in Excel", last: {issues: 123, outcome: "FAIL", report: true, checked_ms: Date.now(),
        headline: "A formula was replaced by a number, and 1 more"}
    }))};
  }}
};
`;
const moduleUrl = code => "data:text/javascript;base64," + Buffer.from(code).toString("base64");
// A data: module can't import by a relative path: hand review.js the core
// and the words the same way.
const core = moduleUrl(read("vendor/attestory-core.mjs"));
const words = moduleUrl(read("words.js"));
const review = moduleUrl(read("review.js").replace("./vendor/attestory-core.mjs", core).replace("./words.js", words));
const view = moduleUrl(read("review-view.js").replace("./review.js", review));
const test = `
document.body.style.width = "380px";
await document.fonts.ready;
for (count of [1, 6]) {
  await render();
  const card = document.querySelector(".card");
  const height = card.offsetHeight;
  const scrolls = $("lists").scrollHeight > $("lists").clientHeight;
  if (!$("settings") || scrolls !== (count === 6) || height > 480 ||
      (count === 1 && height >= 320) || document.querySelectorAll("[data-action=report]").length !== count ||
      document.querySelectorAll(".tile[aria-label]").length !== count || $("tray-title").textContent !== count + (count === 1 ? " spreadsheet" : " spreadsheets") + " to check")
    throw Error("Incorrect height, scrolling or controls");
  for (const item of document.querySelectorAll("button, .row b, .row small")) {
    const rect = item.getBoundingClientRect();
    if (rect.left < 0 || rect.right > 380 || !rect.width) throw Error("Horizontal overflow");
  }
  if ($("open").getBoundingClientRect().bottom > height) throw Error("Footer clipped");
}
// The tray's heading agrees with the window's: files only online,
// protected or too large, and Excel not answering, are normal.
count = 0;
const quiet = "Excel isn’t answering. Attestory will try again.";
for (const [cover, message, heading] of [
  [{name: "Clients", covered: 6, total: 11, online: 3, protected: 1, large: 1}, null, "Nothing to check"],
  [{name: "Clients", covered: 6, total: 6}, quiet, "Nothing to check"],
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
const sample = {name: "Book.xlsx", path: "/Book.xlsx", last: {outcome: "PASS", headline: "3 changes", checked_ms: Date.now() - 10000}};
if (!row(sample, true).includes("3 changes") || !row(sample, true).includes(">Book<")) throw Error("Sentence");
if (!row({...sample, name: "<b>x</b>.xlsx"}, true).includes("&lt;b&gt;x&lt;/b&gt;")) throw Error("Escaping");
const pending = row({...sample, settling: true}, true);
if (!pending.includes("Save detected") || pending.includes("3 changes") || !pending.includes("Check now")) throw Error("Settling");
if (row({...sample, checking: true}, true).includes("Check now") || row(sample, false).includes("Check now")) throw Error("Check availability");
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
    if (!/<body[^>]* data-result="passed"/.test(html))
      throw Error("Popover layout failed at scale " + scale);
    console.log("Popover passed at " + scale * 100 + "%");
  }
} finally {
  rmSync(temp, {recursive: true, force: true, maxRetries: 10});
}
