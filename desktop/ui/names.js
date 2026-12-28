// Name a changed cell the way a reader would: its row label and, when there
// is one, its column heading, from the newer version. With no clear label,
// the address alone: never a guess. Display only; findings don't change.
// Labels come from workbooks: callers set them as text or escape them.

const LONGEST = 40;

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

// Text a person wrote as a label: with a letter, on one line, not too long.
function words(cell) {
  if (cell?.value_type !== "text") return null;
  const text = String(cell.value).replace(/[\u0000-\u001f\u007f\s]+/g, " ").trim();
  if (!/\p{L}/u.test(text)) return null;
  const chars = [...text];
  return chars.length > LONGEST ? chars.slice(0, LONGEST - 1).join("") + "…" : text;
}

// A column heading may also be a year or a date: 2027, 2027-12-31.
function heading(cell) {
  if (cell?.value_type === "number" && Number.isInteger(cell.value) && cell.value >= 1900 && cell.value <= 2200) {
    return String(cell.value);
  }
  if (cell?.value_type === "date") return shown(cell);
  return words(cell);
}

// A saved value as it is shown today; a date without its midnight time.
export function shown(state) {
  if (state?.value_type === "date") return String(state.value).replace(/T00:00:00$/, "");
  return String(state?.value ?? "");
}

export function cellName(cells, location) {
  const at = split(location);
  if (!at || !cells) return {name: null, place: location ?? "", label: null, heading: null};
  const [sheet, col, row] = at;
  const cell = (c, r) => cells[sheet + "!" + letters(c) + r];
  // The row label: the first text to the left, from the start of its run.
  let c = col - 1;
  while (c > 0 && !words(cell(c, row))) c--;
  while (c > 1 && words(cell(c - 1, row))) c--;
  const label = c > 0 ? words(cell(c, row)) : null;
  if (!label) return {name: null, place: location, label: null, heading: null};
  // The heading: the top of the filled block above the cell.
  let r = row - 1;
  while (r > 0 && !filled(cell(col, r))) r--;
  while (r > 1 && filled(cell(col, r - 1))) r--;
  const top = r > 0 ? heading(cell(col, r)) : null;
  const name = top && top !== label ? label + ", " + top : label;
  return {name, place: name + " (" + location + ")", label, heading: top !== label ? top : null};
}
