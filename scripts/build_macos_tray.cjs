// Render the first letter of the wordmark as a macOS menu bar template.
// AppKit supplies the foreground color for the current menu appearance.
const fs = require("node:fs");
const path = require("node:path");
const sharp = require("sharp");

async function build() {
  const desktop = path.join(__dirname, "../desktop");
  const logo = fs.readFileSync(path.join(desktop, "ui/attestory.svg"), "utf8");
  const letter = logo.match(/skewX\(-14\)" d="(M[^Z]+ZM[^Z]+Z)/)?.[1];
  if (!letter) throw new Error("Check the first glyph of the Attestory wordmark");
  const states = {
    idle: "",
    busy: '<circle cx="17" cy="15.5" r=".9"/><circle cx="20" cy="15.5" r=".9"/>',
    pass: '<path d="M15.8 14.6l1.65 1.65 3.3-4" fill="none" stroke="black" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"/>',
    fail: '<rect x="17.2" y="9" width="2.1" height="5" rx="1"/><circle cx="18.25" cy="16.2" r="1.13"/>',
  };
  const colors = {idle: "#e5fa39", busy: "#ffd06b", pass: "#79efa7", fail: "#ff876a"};
  for (const [state, cue] of Object.entries(states)) {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="88" height="88" viewBox="0 0 22 22">
      <path transform="translate(${cue ? 8.6 : 11} 11) scale(.7) translate(-54 -18.3) skewX(-14)" d="${letter}"/>
      ${cue}</svg>`;
    await sharp(Buffer.from(svg)).png().toFile(path.join(desktop, "src-tauri/icons/tray/mac-" + state + ".png"));
    // A solid tile keeps the wordmark visible on light and dark taskbars.
    const tile = svg.replace('viewBox="0 0 22 22">',
      `viewBox="0 0 22 22"><rect width="22" height="22" rx="5" fill="${colors[state]}"/>`);
    await sharp(Buffer.from(tile)).resize(64).png().toFile(path.join(desktop, "src-tauri/icons/tray/win-" + state + ".png"));
  }
}

module.exports = build;
if (require.main === module) build().catch(error => { console.error(error); process.exitCode = 1; });
