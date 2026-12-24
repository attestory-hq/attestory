// Maintenance only. See CONTRIBUTING.md for dependencies and regeneration.
const fs = require("node:fs");
const {execFileSync} = require("node:child_process");
const sharp = require("sharp");
const icons = require("png2icons");
const {chromium} = require("playwright-core");
const {pathToFileURL} = require("node:url");

process.chdir(__dirname + "/..");
const read = path => fs.readFileSync(path, "utf8");
const write = fs.writeFileSync;
const logo = read("desktop/ui/attestory.svg").trim();
const inline = logo.replace(/xmlns="[^"]+"/, 'class="wordmark" role="img"')
  .replace(/\s*\n\s*/g, "");
const placedLogo = inline.replace('<svg ', '<svg width="204" height="36" ');
const mark = logo.match(/<g id="mark"[^>]*>([\s\S]*?)<\/g>/)[1].trim();
const svg = (size, body) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${size}" fill="#121410">${body}</svg>`;
const tile = svg("48 48", `<rect width="48" height="48" rx="10" fill="#e5fa39"/>
  <g transform="translate(6 14.5)">${mark}</g>`);
const raster = (source, width) => sharp(Buffer.from(source), {density: 576}).resize(width);

function syncHeaders() {
  for (const file of ["web/index.template.html", "src/attestory/core/receipt.py",
    "web/attestory-core.mjs", "docs/examples/sample_report.html"]) {
    const content = read(file);
    const pattern = /<svg class="wordmark".*?<\/svg>/s;
    if (!pattern.test(content)) throw new Error("Missing wordmark in " + file);
    let updated = content.replace(pattern, () => inline);
    if (file === "web/index.template.html") {
      const data = encodeURIComponent(tile.replace(/\s*\n\s*/g, ""));
      updated = updated.replace(/<link rel="icon".*?>/, `<link rel="icon" href="data:image/svg+xml,${data}">`);
    }
    write(file, updated);
  }
}

async function desktopIcons() {
  const dir = "desktop/src-tauri/icons/";
  for (const [name, width] of Object.entries({"32x32":32, "128x128":128, "128x128@2x":256, icon:512, source:1024})) {
    const png = await sharp(Buffer.from(tile), {density: 2304}).resize(width).png().toBuffer();
    write(dir + name + ".png", png);
    if (name === "source") {
      write(dir + "icon.icns", icons.createICNS(png, icons.BICUBIC2, 0));
      write(dir + "icon.ico", icons.createICO(png, icons.BICUBIC2, 0, false, true));
    }
  }
  await require("./build_macos_tray.cjs")();
  // Linux uses the grid tray assets.
  for (const [name, color] of Object.entries({idle:"#7c8491", busy:"#e39b1b", fail:"#e04a24", pass:"#169a5a"})) {
    const badge = name === "pass"
      ? '<path d="M39 48l7 7 14-16" fill="none" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'
      : '<circle cx="51" cy="48" r="10" stroke="none"/>';
    const tray = svg("64 64", `<g fill="${color}" stroke="${color}">
      <g transform="translate(3 6) scale(1.6)" stroke="none">${mark}</g>${badge}</g>`);
    await raster(tray, 64).png().toFile(dir + "tray/" + name + ".png");
  }
}

function salesCard(sheet, lines, label, size) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">
  <rect width="1200" height="630" fill="#e5fa39"/>
  <g transform="translate(60 56) scale(1.3)">${placedLogo}</g>
  <g font-family="Arial,sans-serif" fill="#121410" font-weight="bold" font-size="${size}" letter-spacing="-3">
    <text x="56" y="240">${lines[0]}</text>
    <text x="56" y="314">${lines[1]}</text>
    <text x="56" y="388">${lines[2]}</text>
  </g>
  <text x="60" y="550" font-family="monospace" font-weight="bold" font-size="22">${label}</text>
  <rect x="590" y="79" width="560" height="490" rx="14" fill="#121410"/>
  <clipPath id="sheet"><rect x="582" y="71" width="560" height="490" rx="14"/></clipPath>
  <image x="582" y="71" width="560" height="490" preserveAspectRatio="none" clip-path="url(#sheet)" href="data:image/png;base64,${sheet.toString("base64")}"/>
  <rect x="582" y="71" width="560" height="490" rx="14" fill="none" stroke="#121410" stroke-width="2"/>
</svg>\n`;
}

async function captures() {
  const pageHTML = execFileSync(process.env.PYTHON || "python",
    ["-c", "from scripts.build_web import build_page; print(build_page())"], {encoding:"utf8"});
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM});
  try {
    const page = await browser.newPage({viewport:{width:1280,height:1000}, deviceScaleFactor:2});
    await page.setContent(pageHTML);
    const puzzle = page.locator("#puzzle");
    const {x,y,width,height} = await puzzle.boundingBox();
    await page.screenshot({path:"docs/assets/sales-checker.png",
      clip:{x:x-24,y:y-24,width:width+48,height:height+48}});
    await page.goto(pathToFileURL("docs/examples/sample_report.html").href);
    await page.setViewportSize({width:1200,height:900});
    await page.screenshot({path:"docs/assets/html-report.png"});
    // Share the real puzzle's formula, cells and result, without the interactive buttons.
    await page.setContent(pageHTML);
    const headings = await puzzle.locator('[role="columnheader"]').allTextContents();
    if (headings.join("|") !== "|A · Region|B · Amount") throw new Error("Unexpected Sales.xlsx columns");
    const card = await puzzle.boundingBox();
    const footer = await puzzle.locator(".demofoot").boundingBox();
    const sheet = await page.screenshot({clip:{...card,height:footer.y-card.y}});
    write("web/social-preview.svg", salesCard(sheet,
      ["Can you spot", "why the North", "total is wrong?"], "SALES.XLSX  /  SUMIFS PUZZLE", 65));
    write("docs/assets/sales-example.svg", salesCard(sheet,
      ["Each sale uses", "the region one", "row above it."], "ERR001  /  SALES!E2", 60));
    await page.goto(pathToFileURL("web/social-preview.svg").href);
    await page.screenshot({path:"web/social-preview.png",scale:"css",clip:{x:0,y:0,width:1200,height:630}});
  } finally {
    await browser.close();
  }
}

async function main() {
  syncHeaders();
  await desktopIcons();
  // A slim banner (4.8:1) so the README's install command shows on the first screen.
  const banner = svg("1536 320", `<rect width="1536" height="320" fill="#e5fa39"/>
    <g transform="translate(360 88) scale(4)">${placedLogo}</g>`);
  await raster(banner,1536).jpeg({quality:98,chromaSubsampling:"4:4:4"}).toFile("docs/assets/attestory-banner.jpg");
  await captures();
}
main().catch(error => {console.error(error); process.exitCode = 1;});
