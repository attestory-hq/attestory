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
  <g transform="translate(5 5) scale(1.05)">${mark}</g>`);
const illustration = read("desktop/ui/caught-up.svg").replace("<svg ", '<svg x="0" y="0" width="120" height="96" ');
const appIcon = svg("128 128", `<rect width="128" height="128" rx="28" fill="#e5fa39"/>
  <g transform="translate(-8 7) scale(1.2)">${illustration}</g>`);
// macOS draws app icons on Apple's grid: an 824 px tile centred on a 1024 px
// canvas, with a soft shadow, so the Dock shows it at the size of other apps.
const macIcon = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <defs><filter id="shadow" x="-10%" y="-10%" width="120%" height="130%">
    <feDropShadow dx="0" dy="10" stdDeviation="10" flood-color="#000" flood-opacity="0.28"/></filter></defs>
  <g filter="url(#shadow)">${appIcon.replace("<svg ", '<svg x="100" y="100" width="824" height="824" ')}</g>
</svg>`;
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
    const png = await sharp(Buffer.from(width === 32 ? tile : appIcon), {density: 576}).resize(width).png().toBuffer();
    write(dir + name + ".png", png);
    if (name === "source") {
      const mac = await sharp(Buffer.from(macIcon), {density: 576}).resize(width).png().toBuffer();
      write(dir + "icon.icns", icons.createICNS(mac, icons.BICUBIC2, 0));
      write(dir + "icon.ico", icons.createICO(png, icons.BICUBIC2, 0, false, true));
    }
  }
  await require("./build_macos_tray.cjs")();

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
    await puzzle.evaluate(node => node.scrollIntoView({block:"center"}));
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
    await puzzle.evaluate(node => node.scrollIntoView({block:"center"}));
    const card = await puzzle.boundingBox();
    const footer = await puzzle.locator(".demofoot").boundingBox();
    const sheet = await page.screenshot({clip:{...card,height:footer.y-card.y}});
    write("web/social-preview.svg", branded(1200, 630, true));
    write("docs/assets/sales-example.svg", salesCard(sheet,
      ["Each sale uses", "the region one", "row above it."], "ERR001  /  SALES!E2", 60));
    await page.goto(pathToFileURL("web/social-preview.svg").href);
    await page.screenshot({path:"web/social-preview.png",scale:"css",clip:{x:0,y:0,width:1200,height:630}});
  } finally {
    await browser.close();
  }
}

function branded(width, height, social = false) {
  const logo = social ? "translate(82 91) scale(1.5)" : "translate(98 98) scale(3.4)";
  const art = social ? "translate(760 130) scale(2.89)" : "translate(1080 40) scale(1.875)";
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
  <rect width="100%" height="100%" fill="#f6f6ef"/>
  <g transform="${logo}">${placedLogo}</g>
  <g transform="${art}">
    <rect width="128" height="128" rx="28" fill="#e5fa39"/>
    <g transform="translate(-8 7) scale(1.2)">${illustration}</g>
  </g>
  ${social ? '<text font-family="Arial,sans-serif" font-size="76" font-weight="bold" letter-spacing="-3" fill="#121410" x="78" y="326">Trust the numbers<tspan x="78" dy="84">you work with.</tspan></text>' : ""}
</svg>\n`;
}

async function main() {
  syncHeaders();
  await desktopIcons();
  if (process.argv.includes("--icons-only")) return;
  await raster(branded(1536,320),1536).jpeg({quality:98,chromaSubsampling:"4:4:4"})
    .toFile("docs/assets/attestory-banner.jpg");
  const installer = svg("600 360", `<rect width="600" height="360" fill="#f6f6ef"/>
    <g transform="translate(198 34)">${placedLogo}</g>
    <path d="M252 180h96m-18-18 18 18-18 18" stroke="#121410" stroke-width="4" fill="none"/>`);
  await raster(installer,600).png().toFile("desktop/src-tauri/icons/install.png");
  await captures();
}
main().catch(error => {console.error(error); process.exitCode = 1;});
