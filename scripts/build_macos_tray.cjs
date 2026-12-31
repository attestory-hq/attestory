// Render transparent menu icons at oversampled resolutions. macOS uses
// the alpha channel as a template. Windows uses its taskbar colour setting.
const path = require("node:path");
const sharp = require("sharp");
const dir = path.join(__dirname, "../desktop/src-tauri/icons/tray");

function artwork(state, ink) {
  const cue = {
    pass: "M13.8 16.3l1.9 2 3.8-4.3",
    // Something to review: "!" in the stroke of the other cues; its dot is a round cap.
    fail: "M16.6 13.5v3.1M16.6 19.05v0",
    paused: "M15 14v4.5M18 14v4.5",
  }[state];
  const phase = ["idle", "pulse1", "pulse2", "pulse3"].indexOf(state);
  const badge = cue
    ? `<path d="${cue}" stroke="black" stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round" fill="none"/>`
    : `<g transform="rotate(${Math.max(0, phase) * 90} 16.6 16.3)">
         <path d="M20 16.5a3.4 3.4 0 1 1-1.9-3.25" stroke="black" stroke-width="1.65" fill="none"/>
         <path d="M19.5 11.6L19.9 15.4L16 15Z"/>
       </g>`;
  // Keep the workbook still. Only the corner badge changes.
  return `<svg xmlns="http://www.w3.org/2000/svg" width="88" height="88" viewBox="0 0 22 22">
    <mask id="cut"><rect width="22" height="22" fill="white"/>
      <circle cx="16.6" cy="16.3" r="6.1"/></mask>
    <mask id="badge"><circle cx="16.6" cy="16.3" r="5.25" fill="white"/>${badge}</mask>
    <g stroke="${ink}" fill="none" mask="url(#cut)">
      <g transform="translate(-2 0) rotate(-11 11 11)">
        <rect x="4.4" y="2.6" width="13.2" height="16.8" rx="2" stroke-width="1.8"/>
        <path d="M7 6.5h6" stroke-width="1.8"/>
        <path d="M7 10h8v6H7ZM7 13h8M11 10v6" stroke-width="1.15"/>
      </g>
    </g>
    <rect width="22" height="22" fill="${ink}" mask="url(#badge)"/>
  </svg>`;
}

async function build() {
  for (const state of ["idle","busy","pass","fail","paused","pulse1","pulse2","pulse3"]) {
    for (const [prefix, ink, size] of [["mac-", "black", 88], ["win-", "black", 64],
      ["win-dark-", "white", 64], ["", "#767676", 64]]) {
      await sharp(Buffer.from(artwork(state, ink))).resize(size).png()
        .toFile(path.join(dir, prefix + state + ".png"));
    }
  }
}
module.exports = build;
if (require.main === module) build().catch(error => { console.error(error); process.exitCode = 1; });
