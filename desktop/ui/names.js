// Name a changed cell the way a reader would: its row label and, when there
// is one, its column heading, from the newer version. With no clear label,
// the address alone, and with no clear heading, the label alone: never a
// guess. Display only; findings don't change.
// Labels come from workbooks: callers set them as text or escape them.

const LONGEST = 40;
// A heading is short: a year, a date or a few words ("2029E", "Q1 2027").
const HEADING = 20;
// How far up a heading row may be.
const ABOVE = 200;

function column(letters) {
  let n = 0;
  for (const ch of letters) n = n * 26 + ch.charCodeAt(0) - 64;
  return n;
}

function letters(n) {
  let out = "";
  for (; n > 0; n = Math.floor((n - 1) / 26)) out = String.fromCharCode(65 + (n - 1) % 26) + out;
  return out;
}

function split(location) {
  const at = location?.lastIndexOf("!") ?? -1;
  const match = at > 0 ? /^\$?([A-Z]{1,3})\$?(\d+)$/.exec(location.slice(at + 1)) : null;
  return match ? [location.slice(0, at), column(match[1]), Number(match[2])] : null;
}

const filled = cell => cell != null && cell.value_type !== "empty";

// Text a person wrote as a label: with a letter, on one line.
function words(cell) {
  if (cell?.value_type !== "text") return null;
  const text = String(cell.value).replace(/[\u0000-\u001f\u007f\s]+/g, " ").trim();
  return /\p{L}/u.test(text) ? text : null;
}

// Shortened at a word, never inside a parenthesis: "Early repayment of
// senior debt…", not "Early repayment of senior debt (cash sw…".
export function shorten(text, longest = LONGEST) {
  const chars = [...text];
  if (chars.length <= longest) return text;
  let cut = chars.slice(0, longest - 1).join("");
  const space = cut.lastIndexOf(" ");
  if (space > longest / 3) cut = cut.slice(0, space);
  const open = cut.lastIndexOf("(");
  if (open > cut.lastIndexOf(")") && open > longest / 3) cut = cut.slice(0, open);
  return cut.replace(/[\s,;:(–—-]+$/u, "") + "…";
}

// A column heading: a year, a date, or short text of at most three words
// that isn't a sentence.
function heading(cell) {
  if (cell?.value_type === "number" && Number.isInteger(cell.value) && cell.value >= 1900 && cell.value <= 2200) {
    return String(cell.value);
  }
  if (cell?.value_type === "date") return shown(cell);
  const text = words(cell);
  if (!text || [...text].length > HEADING || text.split(" ").length > 3 || /[.?!…:]$/.test(text)) return null;
  return text;
}

// Each row's filled columns, built once per workbook.
const rowsOf = new WeakMap();
function filledColumns(cells, sheet, row) {
  let index = rowsOf.get(cells);
  if (!index) {
    index = new Map();
    for (const [address, cell] of Object.entries(cells)) {
      const at = split(address);
      if (!at || !filled(cell)) continue;
      const key = at[0] + "!" + at[2];
      if (!index.has(key)) index.set(key, []);
      index.get(key).push(at[1]);
    }
    rowsOf.set(cells, index);
  }
  return index.get(sheet + "!" + row) ?? [];
}

// The heading row: the nearest row above with a heading over most of the
// row's filled columns, which may be far above other rows of text and
// numbers. Years must run in order. When that isn't clear: no heading.
function headingAbove(cell, columns, col, row) {
  for (let r = row - 1; r > 0 && r >= row - ABOVE; r--) {
    const own = heading(cell(col, r));
    if (!own) continue;
    const found = columns.map(c => [c, heading(cell(c, r))]).filter(([, h]) => h);
    if (found.length * 2 <= columns.length) continue;
    const years = found.filter(([, h]) => /^\d{4}$/.test(h)).map(([, h]) => Number(h));
    if (years.some((year, i) => i && year !== years[i - 1] + 1)) return null;
    return own;
  }
  return null;
}

// A saved value as it is shown today; a date without its midnight time.
export function shown(state) {
  if (state?.value_type === "date") return String(state.value).replace(/T00:00:00$/, "");
  return String(state?.value ?? "");
}

export function cellName(cells, location) {
  const at = split(location);
  const none = {name: null, full: null, place: location ?? "", label: null, heading: null};
  if (!at || !cells) return none;
  const [sheet, col, row] = at;
  const cell = (c, r) => cells[sheet + "!" + letters(c) + r];
  // The row label: the first text to the left, from the start of its run.
  let c = col - 1;
  while (c > 0 && !words(cell(c, row))) c--;
  while (c > 1 && words(cell(c - 1, row))) c--;
  // "Date:" names the row "Date".
  const full = c > 0 ? words(cell(c, row))?.replace(/\s*:$/, "") || null : null;
  if (!full) return {...none, place: location};
  const label = shorten(full);
  const columns = filledColumns(cells, sheet, row).filter(n => n > c);
  if (!columns.includes(col)) columns.push(col);
  columns.sort((a, b) => a - b);
  const top = headingAbove(cell, columns, col, row);
  const head = top && top !== full && top !== label ? top : null;
  const name = head ? label + ", " + head : label;
  return {name, full: head ? full + ", " + head : full, place: name + " (" + location + ")", label, heading: head};
}
