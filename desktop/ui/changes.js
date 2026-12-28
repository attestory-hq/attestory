// The other changes of a spreadsheet, one line each, for the file screen of
// a watched folder's file and of one open in Excel alike. The most useful
// first: changes worth a look, changed numeric inputs, new or changed
// formulas, then text and labels folded into one row, "12 text changes".
// Each kind keeps the sheets' order. Display only.

export const where = location => {
  const at = location.lastIndexOf("!");
  const m = /^\$?([A-Z]{1,3})\$?(\d+)$/.exec(location.slice(at + 1));
  if (!m) return null;
  let col = 0;
  for (const ch of m[1]) col = col * 26 + ch.charCodeAt(0) - 64;
  return {sheet: location.slice(0, at), col, row: Number(m[2])};
};

export const KINDS = ["review", "input", "formula", "text"];

// A formula as its neighbours would write it: "=B3*B4" in B5 and "=C3*C4"
// in C5 are the same formula. Absolute references stay as they are.
export function relative(formula, location) {
  const at = where(location);
  if (!formula || !at) return formula ?? null;
  return String(formula).replace(/(?<![A-Za-z0-9_.])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(A-Za-z_])/g,
    (_, fixedCol, letters, fixedRow, digits) => {
      let col = 0;
      for (const ch of letters) col = col * 26 + ch.charCodeAt(0) - 64;
      return (fixedCol ? "C" + col : "C[" + (col - at.col) + "]") + (fixedRow ? "R" + digits : "R[" + (digits - at.row) + "]");
    });
}

const span = members => {
  const years = members.every(m => /^(19|20|21)\d\d$/.test(m.heading ?? ""));
  const headed = members.every(m => m.heading);
  return years ? members.length + " years" : headed ? members[0].heading + "–" + members.at(-1).heading : members.length + " cells";
};

// Neighbours on one line with the same label: inputs with no phrase, or
// formulas with the same edit and the same relative formula.
function together(a, b) {
  if (a.kind !== b.kind || !a.label || a.label !== b.label || a.at.sheet !== b.at.sheet) return false;
  if (a.at.row !== b.at.row || a.at.col + 1 !== b.at.col) return false;
  if (a.kind === "input") return !a.phrase && !b.phrase;
  if (a.kind === "formula") return a.phrase === b.phrase && a.formula != null && a.formula === b.formula;
  return false;
}

// rows: {location, name, full, label, heading, before, after, phrase, kind,
// formula, hover}. Strings are display text, set with textContent.
export function arrange(rows, sheets = []) {
  const order = sheet => {
    const i = sheets.indexOf(sheet);
    return i < 0 ? sheets.length : i;
  };
  const rank = kind => {
    const i = KINDS.indexOf(kind);
    return i < 0 ? KINDS.length : i;
  };
  rows = rows.flatMap(row => {
    // Both sides look the same once shortened: "-72 → -72". A text that
    // differs only after the cut says so; anything else is left out here,
    // and stays in the full report.
    if (!row.phrase && row.before === row.after) {
      if (row.kind !== "text") return [];
      row = {...row, before: null, after: null, phrase: "text changed"};
    }
    return [{...row, at: where(row.location) ?? {sheet: "", row: 0, col: 0}}];
  });
  rows.sort((a, b) => rank(a.kind) - rank(b.kind) || (order(a.at.sheet) - order(b.at.sheet)) ||
    a.at.sheet.localeCompare(b.at.sheet) || a.at.row - b.at.row || a.at.col - b.at.col);
  const changes = [];
  for (const row of rows) {
    const last = changes.at(-1);
    if (last && together(last.members?.at(-1) ?? last, row)) {
      (last.members ??= [{...last}]).push(row);
      continue;
    }
    changes.push(row);
  }
  for (const row of changes) {
    if (!row.members) continue;
    row.name = row.label + ", " + span(row.members);
    row.full = row.name;
    row.locations = row.members.map(m => m.location);
    // One old → new only when every cell had the same change.
    if (row.members.some(m => m.before !== row.before || m.after !== row.after)) {
      row.before = row.after = row.hover = null;
      row.phrase ??= "changed";
    }
    row.more = true;
    delete row.members;
  }
  // The same name on other sheets, as in workbooks with one sheet per
  // region: the sheet tells the rows apart.
  const sheetsOf = new Map();
  for (const row of changes) {
    if (row.name) sheetsOf.set(row.name, (sheetsOf.get(row.name) ?? new Set()).add(row.at.sheet));
  }
  for (const row of changes) {
    if (row.name && row.at.sheet && sheetsOf.get(row.name).size > 1) {
      row.full = (row.full ?? row.name) + " (" + row.at.sheet + ")";
      row.name += " (" + row.at.sheet + ")";
    }
  }
  const out = changes.map(({at, label, heading, formula, ...row}) => row);
  // Text and labels: one row, unfolded on request.
  const text = out.filter(row => row.kind === "text");
  if (!text.length) return out;
  const n = changeCount(text);
  return [...out.filter(row => row.kind !== "text"),
    {kind: "text", name: n + (n === 1 ? " text change" : " text changes"), rows: text}];
}

// How many cells the rows show, everything unfolded: "Volume growth,
// 4 years" is 4 changes. This is the number in "58 changes".
export function changeCount(rows) {
  return rows.reduce((n, row) => n + (row.rows ? changeCount(row.rows) : row.locations?.length ?? 1), 0);
}

// A file with many possible mistakes: the cells of one sheet with the same
// mistake are one row, "DEFS: 43 cells", in the place of the first of
// them. Five or fewer stay one row each. Display only: every cell is still
// a possible mistake, and unfolding the row shows each one.
export const GROUP_AFTER = 5;
export function groupMistakes(mistakes) {
  if (mistakes.length <= GROUP_AFTER) return mistakes;
  const sheet = m => where(m.location)?.sheet ?? "";
  const kinds = new Map();
  for (const m of mistakes) {
    const key = JSON.stringify([sheet(m), m.sentence]);
    kinds.set(key, [...kinds.get(key) ?? [], m]);
  }
  const out = [];
  for (const [key, members] of kinds) {
    if (members.length === 1) { out.push(members[0]); continue; }
    const [first] = members;
    out.push({key, location: first.location, members, name: sheet(first) + ": " + members.length + " cells",
      sentence: /^This cell /.test(first.sentence) ? first.sentence.replace(/^This cell /, "Each ") : first.sentence + " in each"});
  }
  // Each row in the place of its first cell.
  const place = new Map(mistakes.map((m, i) => [m, i]));
  return out.sort((a, b) => place.get(a.members?.[0] ?? a) - place.get(b.members?.[0] ?? b));
}
