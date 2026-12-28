// The other changes of a spreadsheet, one line each, for the file screen of
// a watched folder's file and of one open in Excel alike: sorted as the
// sheets are, and neighbouring inputs with the same label as one row,
// "Volume growth, 4 years". Display only.

export const where = location => {
  const at = location.lastIndexOf("!");
  const m = /^\$?([A-Z]{1,3})\$?(\d+)$/.exec(location.slice(at + 1));
  if (!m) return null;
  let col = 0;
  for (const ch of m[1]) col = col * 26 + ch.charCodeAt(0) - 64;
  return {sheet: location.slice(0, at), col, row: Number(m[2])};
};

// rows: {location, name, label, heading, before, after, phrase}.
export function arrange(rows, sheets = []) {
  const order = sheet => {
    const i = sheets.indexOf(sheet);
    return i < 0 ? sheets.length : i;
  };
  rows = rows.map(row => ({...row, at: where(row.location) ?? {sheet: "", row: 0, col: 0}}));
  rows.sort((a, b) => (order(a.at.sheet) - order(b.at.sheet)) || a.at.sheet.localeCompare(b.at.sheet) || a.at.row - b.at.row || a.at.col - b.at.col);
  // Neighbouring inputs with the same label are one row: "Volume growth, 4 years".
  const changes = [];
  for (const row of rows) {
    const last = changes.at(-1);
    const prev = last?.members?.at(-1) ?? last;
    if (last && !row.phrase && !last.phrase && row.label && row.label === last.label && row.at.sheet === prev.at.sheet &&
        row.at.row === prev.at.row && row.at.col === prev.at.col + 1) {
      (last.members ??= [{...last}]).push(row);
      continue;
    }
    changes.push(row);
  }
  for (const row of changes) {
    if (!row.members) continue;
    const years = row.members.every(m => /^(19|20|21)\d\d$/.test(m.heading ?? ""));
    const headed = row.members.every(m => m.heading);
    row.name = row.label + ", " + (years ? row.members.length + " years"
      : headed ? row.members[0].heading + "–" + row.members.at(-1).heading : row.members.length + " cells");
    row.locations = row.members.map(m => m.location);
    // One old → new only when every cell had the same change.
    if (row.members.some(m => m.before !== row.before || m.after !== row.after)) {
      row.before = row.after = null;
      row.phrase = "changed";
    }
    row.more = true;
    delete row.members;
  }
  return changes.map(({at, label, heading, ...row}) => row);
}
