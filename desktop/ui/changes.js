// The other changes of a spreadsheet, one line each, for the file screen of
// a watched folder's file and of one open in Excel alike. The most useful
// first: changes worth a look, changed numeric inputs, new or changed
// formulas, then text and labels folded into one row, "12 text changes".
// Each kind keeps the sheets' order. Display only.

export const where = location => {
  if (!location) return null;
  const at = location.lastIndexOf("!");
  if (at < 1) return null;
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
  return String(formula).replace(/(^|[^A-Za-z0-9_.])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(A-Za-z_])/g,
    (_, prefix, fixedCol, letters, fixedRow, digits) => {
      let col = 0;
      for (const ch of letters) col = col * 26 + ch.charCodeAt(0) - 64;
      return prefix + (fixedCol ? "C" + col : "C[" + (col - at.col) + "]") + (fixedRow ? "R" + digits : "R[" + (digits - at.row) + "]");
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
    // A change must still count when its abbreviated labels coincide.
    if (!row.phrase && row.before === row.after) {
      const phrase = row.kind === "text" ? "text changed" : "value changed";
      row = {...row, before: null, after: null, phrase};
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

// One family per sheet and reason. Choose the shorter exact cover of
// horizontal or vertical runs, without filling gaps between affected cells.
export function relatedFindings(items) {
  const groups = new Map();
  for (const item of items) {
    const at = where(item.location);
    const sheet = at?.sheet ?? "";
    const key = JSON.stringify([sheet, item.kind, item.sentence]);
    if (!groups.has(key)) groups.set(key, {key, sheet, sentence: item.sentence, entries: []});
    groups.get(key).entries.push({item, at});
  }
  return Array.from(groups.values(), ({entries, ...group}) => {
    function runs(axis, along) {
      const sorted = [...entries].sort((a, b) => a.at[axis] - b.at[axis] || a.at[along] - b.at[along]);
      const ranges = [];
      let last;
      for (const {at, item} of sorted) {
        const cell = item.location.slice(item.location.lastIndexOf("!") + 1);
        if (last && last[axis] === at[axis] && last[along] + 1 === at[along]) {
          ranges.at(-1).end = cell;
        } else ranges.push({start: cell});
        last = at;
      }
      return {items: sorted.map(e => e.item), ranges: ranges.map(r => r.end ? r.start + ":" + r.end : r.start)};
    }
    if (items.length <= 5 || entries.length === 1 || !group.sheet) return {...group, items: entries.map(e => e.item), ranges: []};
    const vertical = runs("col", "row"), horizontal = runs("row", "col");
    return {...group, ...(horizontal.ranges.length < vertical.ranges.length ? horizontal : vertical)};
  });
}
