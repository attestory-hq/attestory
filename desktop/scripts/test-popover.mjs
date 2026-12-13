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
const script = read("popover.js").replace('import {coalesced} from "./redraw.js";', read("redraw.js"));
const mock = `
let count = 1;
window.__TAURI__ = {
  event: {listen: async () => {}},
  core: {invoke: async name => {
    if (name === "get_settings") return {platform: "windows"};
    if (name === "launch_at_login") return false;
    if (name === "fit_popover") return;
    if (name !== "tray_summary") throw Error(name);
    return {light: "fail", label: "Needs review", workbooks: Array.from({length: count}, () => ({
      name: "Quarterly forecast for the whole financial year with a very long filename.xlsx",
      label: "Active in Excel", last: {report: true, checked_ms: Date.now(), summary: "2 errors · 121 warnings"}
    }))};
  }}
};
`;
const test = `
document.body.style.width = "380px";
await document.fonts.ready;
for (count of [1, 6]) {
  await render();
  const card = document.querySelector(".card");
  const height = card.offsetHeight;
  const scrolls = $("lists").scrollHeight > $("lists").clientHeight;
  if ($("login").hidden || scrolls !== (count === 6) || height > 480 ||
      (count === 1 && height >= 320) || document.querySelectorAll(".link").length !== count)
    throw Error("Incorrect height, scrolling or controls");
  for (const item of document.querySelectorAll("button, .name, .detail")) {
    const rect = item.getBoundingClientRect();
    if (rect.left < 0 || rect.right > 380 || !rect.width) throw Error("Horizontal overflow");
  }
  if ($("open").getBoundingClientRect().bottom > height) throw Error("Footer clipped");
}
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
