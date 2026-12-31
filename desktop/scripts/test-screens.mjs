// Open the real file screen, list and setup with the longest texts, in Edge
// or Chrome, at 360 px and at full width. Fails when a name is narrower than
// 120 px, a row is higher than 120 px or anything leaves the window. The
// pages come from this machine only; nothing is fetched from the network.
import {once} from "node:events";
import {spawn} from "node:child_process";
import {createServer} from "node:http";
import {mkdtempSync, readFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {extname, join, normalize, sep} from "node:path";
import {fileURLToPath} from "node:url";

const browser = process.env.BROWSER_EXE ||
  join(process.env["ProgramFiles(x86)"] ?? "", "Microsoft/Edge/Application/msedge.exe");
const ui = fileURLToPath(new URL("../ui/", import.meta.url));
const temp = mkdtempSync(join(tmpdir(), "attestory-screens-"));

const test = `
import {createSetup} from "./setup.js";
import {createFolder} from "./folder.js";
const $ = id => document.getElementById(id);
const problems = [];
const check = (ok, what) => { if (!ok) problems.push(what); };
const box = node => node.getBoundingClientRect();
const width = document.documentElement.clientWidth;
const inside = (node, what) => check(box(node).right <= width + 0.5 && box(node).left >= -0.5, what + " leaves the window");

const long = "Why, The deal is dilutive in Year 1 (-8.6%, compared with the plan agreed with the lenders in March)";
const word = "Pneumonoultramicroscopicsilicovolcanoconiosis".repeat(3);
const text = "The deal is dilutive in Year 1 because the purchase price is paid in new shares at a discount";
const changes = [
  {location: "LBO!C3", name: long, before: text, after: text + " and debt", phrase: null},
  {location: "LBO!C4", name: word, before: word, after: word + "s", phrase: null},
  {location: "LBO!C5", name: "Price", before: word, after: "2", phrase: null},
  {location: "LBO!C6", name: long + " " + long, before: null, after: null, phrase: "formula changed"},
  {location: "LBO!C7", name: "Share price", before: "46.97", after: "48.1", phrase: null},
  {name: "12 text changes", kind: "text", rows: [{location: "LBO!A9", name: null, before: text, after: word, phrase: null}]},
];
const mistakes = [{location: "LBO!F57", name: long, full: long, sentence: "A formula was replaced by a number",
  oldFormula: "=F55-F56", signature: "s"}];
const view = {name: "Clients", coverage: {covered: 3, total: 3}, supported: true,
  choices: [["v3.x", "Budget for the whole group, final version with comments v3.xlsx"]],
  rows: [{name: "Budget for the whole group, final version with comments v4.xlsx", parent: "",
    job: {id: "b4", hash: "h", base: "b"}, new_file: true, suggested: "v3.x", likely: ["v3.x"]}]};
const ui = createFolder(async cmd => cmd === "folder_action" ? view : null, async () => {}, () => {}, () => {});
ui.setPlatform("windows");
await ui.start();
// What app.js does once it knows the list is the screen it needs.
$("workspace").hidden = false;
await document.fonts.ready;

// The list: "Compare", "No" and "Choose another earlier file" sit under the text.
[...$("folder-rows").querySelectorAll("button.row")].find(b => /changed|new spreadsheet/.test(b.textContent))?.click();
const suggestion = [...$("folder-rows").children].find(r => /Compare with/.test(r.textContent));
check(suggestion, "no suggestion row");
if (suggestion) {
  check(box(suggestion.querySelector(".folder-copy")).width >= box(suggestion).width * 0.7, "the file name is squeezed");
  inside(suggestion, "the suggestion row");
}

// A file screen: every change row keeps a readable name and a short height.
ui.showOpen({id: "x", name: "Dallas acquisition model.xlsx", path: "C:/Dallas.xlsx",
  model: {complete: true, compared: true, mistakes: [], changes}, details: "", onIntentional() {}});
$("folder-items").querySelector("button.row.quiet")?.click();
const rows = [...$("folder-items").querySelectorAll(".row.change")];
check(rows.length === changes.length, "change rows: " + rows.length);
for (const row of rows) {
  const name = row.querySelector("b");
  check(box(name).width >= 120, "name " + Math.round(box(name).width) + " px: " + name.textContent.slice(0, 30));
  check(box(row).height <= 120, "row " + Math.round(box(row).height) + " px: " + name.textContent.slice(0, 30));
  // A named cell has its full name and address on hover; an address alone needs none.
  const own = name.firstChild.textContent;
  check(name.title ? name.title.length >= own.length : /!/.test(own), "full name on hover: " + own.slice(0, 30));
  inside(row, "a change row");
}
// A possible mistake with a long name.
ui.showOpen({id: "y", name: "Dallas acquisition model.xlsx", path: "C:/Dallas.xlsx",
  model: {complete: true, compared: true, mistakes, changes: []}, details: "", onIntentional() {}});
const mistake = $("folder-items").querySelector(".row.mistake");
check(box(mistake.querySelector("b")).width >= 120, "mistake name too narrow");
inside(mistake, "a possible mistake");

// Exercise the same first-run transitions as the main window.
const setup = createSetup(async () => {}, ui, () => {});
setup.start("windows");
inside($("setup-skip"), "Skip for now");
const sentence = $("setup-folder").querySelector("p");
check(box($("setup-choose")).top - box(sentence).bottom >= 18, "no space above Choose folder…");

setup.update({name:word,scanning:true,progress:[3,40]}, false);
inside($("setup-background"), "Continue in background");
setup.update({name:word,total:40,covered:37,online:3}, false);
inside($("setup-name"), "folder name");
inside($("setup-review"), "review details");
check(document.documentElement.scrollWidth <= width + 1, "setup scrolls sideways");

document.body.dataset.result = problems.length ? "failed: " + problems.join("; ") : "passed";
`;

const page = readFileSync(join(ui, "index.html"), "utf8")
  .replace('<script type="module" src="app.js"></script>', '<script type="module" src="/__test.js"></script>');
const types = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"};
const server = createServer((request, response) => {
  const path = decodeURIComponent(new URL(request.url, "http://localhost").pathname);
  if (path === "/test.html") return response.end(page);
  if (path === "/__test.js") return response.writeHead(200, {"content-type": "text/javascript"}).end(test);
  const file = normalize(join(ui, path));
  if (!file.startsWith(ui.endsWith(sep) ? ui : ui + sep)) return response.writeHead(404).end();
  try {
    const body = readFileSync(file);
    response.writeHead(200, {"content-type": types[extname(file)] ?? "application/octet-stream"}).end(body);
  } catch {
    response.writeHead(404).end();
  }
});
server.listen(0, "127.0.0.1");
await once(server, "listening");
const url = `http://127.0.0.1:${server.address().port}/test.html`;

let failed = false;
try {
  for (const width of [360, 1000]) {
    const child = spawn(browser, ["--headless", "--no-first-run", "--disable-gpu",
      "--disable-background-networking", "--no-default-browser-check", `--window-size=${width},1000`,
      "--user-data-dir=" + join(temp, "profile-" + width), "--virtual-time-budget=8000", "--dump-dom", url],
      {timeout: 60000, killSignal: "SIGKILL", stdio: ["ignore", "pipe", "inherit"]});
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
    const result = /<body[^>]* data-result="([^"]*)"/.exec(html)?.[1] ?? "no result";
    console.log(`${width} px: ${result}`);
    if (result !== "passed") failed = true;
  }
} finally {
  server.close();
  rmSync(temp, {recursive: true, force: true, maxRetries: 10});
}
if (failed) process.exit(1);
