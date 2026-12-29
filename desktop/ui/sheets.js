// Which sheets of a spreadsheet are hidden, from its own list of sheets
// (xl/workbook.xml). The shared checker doesn't keep this; the window uses
// it only to say "on a hidden sheet". Anything unexpected: none hidden.

const u16 = (b, i) => b[i] | b[i + 1] << 8;
const u32 = (b, i) => (b[i] | b[i + 1] << 8 | b[i + 2] << 16 | b[i + 3] << 24) >>> 0;

async function inflateRaw(data, inflate) {
  if (inflate) return inflate(data);
  const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

// The bytes of one part of the file, or null.
async function part(bytes, wanted, inflate) {
  const b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let end = -1;
  for (let i = b.length - 22; i >= Math.max(0, b.length - 65557); i--) {
    if (u32(b, i) === 0x06054b50) { end = i; break; }
  }
  if (end < 0) return null;
  let at = u32(b, end + 16);
  const entries = u16(b, end + 10);
  const decoder = new TextDecoder();
  for (let n = 0; n < entries && at + 46 <= b.length && u32(b, at) === 0x02014b50; n++) {
    const method = u16(b, at + 10), size = u32(b, at + 20);
    const nameLength = u16(b, at + 28), extra = u16(b, at + 30), comment = u16(b, at + 32);
    const local = u32(b, at + 42);
    const name = decoder.decode(b.subarray(at + 46, at + 46 + nameLength));
    if (name === wanted) {
      if (local + 30 > b.length || u32(b, local) !== 0x04034b50 || size > 16 << 20) return null;
      const start = local + 30 + u16(b, local + 26) + u16(b, local + 28);
      const data = b.subarray(start, start + size);
      if (method === 0) return data;
      if (method === 8) return inflateRaw(data, inflate);
      return null;
    }
    at += 46 + nameLength + extra + comment;
  }
  return null;
}

const ENTITIES = {amp: "&", lt: "<", gt: ">", quot: '"', apos: "'"};
const text = s => s.replace(/&(amp|lt|gt|quot|apos|#x[0-9a-f]+|#\d+);/gi, (_, e) =>
  ENTITIES[e] ?? String.fromCodePoint(e[1].toLowerCase() === "x" ? parseInt(e.slice(2), 16) : Number(e.slice(1))));

// The names of the hidden sheets, from the text of xl/workbook.xml.
export function hiddenIn(xml) {
  const hidden = new Set();
  for (const [tag] of xml.matchAll(/<(?:\w+:)?sheet\b[^>]*>/g)) {
    const name = /\bname="([^"]*)"/.exec(tag)?.[1];
    const state = /\bstate="([^"]*)"/.exec(tag)?.[1];
    if (name != null && (state === "hidden" || state === "veryHidden")) hidden.add(text(name));
  }
  return hidden;
}

export async function hiddenSheets(bytes, inflate) {
  try {
    const xml = await part(bytes, "xl/workbook.xml", inflate);
    return xml ? hiddenIn(new TextDecoder().decode(xml)) : new Set();
  } catch {
    return new Set();
  }
}

// "Plan!B2" or "'Cash flow'!B2": is its sheet hidden?
export function onHiddenSheet(location, hidden) {
  if (!location || !hidden?.size) return false;
  const bang = location.lastIndexOf("!");
  if (bang < 0) return false;
  let sheet = location.slice(0, bang);
  if (sheet.startsWith("'") && sheet.endsWith("'")) sheet = sheet.slice(1, -1).replace(/''/g, "'");
  return hidden.has(sheet);
}
