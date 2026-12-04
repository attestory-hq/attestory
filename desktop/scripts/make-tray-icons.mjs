// Draws the tray's four status dots into src-tauri/icons/tray/. The PNGs are
// committed and built into the app (include_bytes!); run this again only to
// change them: node scripts/make-tray-icons.mjs
import {mkdir, writeFile} from "node:fs/promises";
import {dirname, join} from "node:path";
import {fileURLToPath} from "node:url";
import {deflateSync} from "node:zlib";

const SIZE = 64;
// The glyph is a small spreadsheet (a grid with an "A" in its first cell),
// drawn in the state's colour so it reads on light and dark menu bars alike.
// Its bottom-right corner carries the state: a dot, or a check mark on PASS.
const STATES = {
  idle: {colour: [0x7c, 0x84, 0x91], mark: "dot"}, // gray: watching, nothing to report
  pass: {colour: [0x16, 0x9a, 0x5a], mark: "check"}, // green: the last check passed
  busy: {colour: [0xe3, 0x9b, 0x1b], mark: "dot"}, // amber: checking a save
  fail: {colour: [0xe0, 0x4a, 0x24], mark: "dot"}, // red-orange: something needs a look
};
const STROKE = 4;
const seg = (x1, y1, x2, y2) => [x1, y1, x2, y2];
const GRID = [
  // outline
  seg(6, 6, 57, 6), seg(57, 6, 57, 57), seg(57, 57, 6, 57), seg(6, 57, 6, 6),
  // two columns and two rows after the first
  seg(28, 6, 28, 57), seg(43, 6, 43, 57),
  seg(6, 27, 57, 27), seg(6, 42, 57, 42),
  // the "A" in the first cell
  seg(11, 22.5, 17, 10), seg(17, 10, 23, 22.5), seg(13.4, 18, 20.6, 18),
];
const DOT = {x: 51, y: 51, r: 9.5, clear: 14};
const CHECK = [seg(41, 50, 47, 56), seg(47, 56, 60, 41)];
const CHECK_STROKE = 5.5;

function distance(px, py, [x1, y1, x2, y2]) {
  const dx = x2 - x1, dy = y2 - y1;
  const t = Math.max(0, Math.min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)));
  return Math.hypot(px - x1 - t * dx, py - y1 - t * dy);
}

function covered(px, py, mark) {
  const near = (segments, width) => segments.some((s) => distance(px, py, s) <= width / 2);
  if (mark === "dot") {
    const d = Math.hypot(px - DOT.x, py - DOT.y);
    if (d <= DOT.r) return true;
    if (d <= DOT.clear) return false; // a gap between the grid and the dot
  } else {
    if (near(CHECK, CHECK_STROKE)) return true;
    if (near(CHECK, CHECK_STROKE + 7)) return false;
  }
  return near(GRID, STROKE);
}

function icon({colour: [r, g, b], mark}) {
  const raw = Buffer.alloc(SIZE * (SIZE * 4 + 1));
  for (let y = 0; y < SIZE; y++) {
    const row = y * (SIZE * 4 + 1);
    for (let x = 0; x < SIZE; x++) {
      // 4x4 supersampling for smooth edges.
      let inside = 0;
      for (let sy = 0; sy < 4; sy++) for (let sx = 0; sx < 4; sx++) {
        if (covered(x + (sx + 0.5) / 4, y + (sy + 0.5) / 4, mark)) inside++;
      }
      raw.set([r, g, b, Math.round((inside / 16) * 255)], row + 1 + x * 4);
    }
  }
  return png(raw);
}

const CRC = Array.from({length: 256}, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = (buf) => {
  let c = 0xffffffff;
  for (const b of buf) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
function chunk(type, data) {
  const out = Buffer.alloc(12 + data.length);
  out.writeUInt32BE(data.length, 0);
  out.write(type, 4, "ascii");
  data.copy(out, 8);
  out.writeUInt32BE(crc32(out.subarray(4, 8 + data.length)), 8 + data.length);
  return out;
}

function png(raw) {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(SIZE, 0);
  header.writeUInt32BE(SIZE, 4);
  header.set([8, 6, 0, 0, 0], 8); // 8-bit RGBA
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(raw, {level: 9})),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

const dir = join(dirname(fileURLToPath(import.meta.url)), "..", "src-tauri", "icons", "tray");
await mkdir(dir, {recursive: true});
for (const [name, state] of Object.entries(STATES)) {
  await writeFile(join(dir, `${name}.png`), icon(state));
  console.log(`Wrote ${join(dir, `${name}.png`)}`);
}
