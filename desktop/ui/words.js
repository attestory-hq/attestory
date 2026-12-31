// One vocabulary for the window, the tray menu and alerts: spreadsheet,
// possible mistake, changed, reviewed, seen, intentional. Each sentence says
// what the finding proves and no more. An unknown kind keeps its title.
// Display only: findings, severities and codes don't change.

const states = {number: "a number", text: "text", bool: "TRUE or FALSE", date: "a date"};

const plural = (n, one, many) => n + " " + (n === 1 ? one : many);

const rescaled = {x1000: "multiplied by 1,000", "/1000": "divided by 1,000", x100: "multiplied by 100", "/100": "divided by 100"};

// Describe the omitted cells only for a single, provable SUM contraction.
// Other functions, multiple ranges and names can have different semantics.
function narrowed(f) {
  const fallback = "A formula’s range got shorter";
  const parse = value => /^=SUM\(\$?([A-Z]{1,3})\$?([1-9]\d*):\$?([A-Z]{1,3})\$?([1-9]\d*)\)$/i.exec(value)?.slice(1).map(x => x.toUpperCase());
  const a = parse(f.before?.formula ?? f.from);
  const b = parse(f.after?.formula ?? f.to);
  if (!a || !b) return fallback;
  const column = x => [...x].reduce((n, c) => 26 * n + c.charCodeAt(0) - 64, 0);
  const bounds = ([l,t,r,d]) => [column(l), Number(t), column(r), Number(d)];
  const [left,top,right,bottom] = bounds(a);
  const [l,t,r,d] = bounds(b);
  if (l < left || t < top || r > right || d > bottom || l > r || t > d) return fallback;
  const edges = [l-left, t-top, right-r, bottom-d];
  if (edges.filter(Boolean).length !== 1) return fallback;
  const range = x => x[0] + x[1] + ":" + x[2] + x[3];
  const side = edges.indexOf(1);
  if (side < 0) return "The total now uses " + range(b) + " instead of " + range(a);
  const omitted = (side % 2 ? "row " : "column ") + a[side];
  return "The total now excludes " + omitted;
}

// A possible mistake, in one short sentence.
const MISTAKES = {
  formula_replaced: f => {
    const after = f.after ?? {};
    if (after.value_type === "text" && String(after.value).startsWith("=")) return "A formula was turned into text";
    return "A formula was replaced by " + (states[after.value_type] ?? "a typed value");
  },
  formula_removed: () => "A formula was deleted",
  number_stored_as_text: () => "A number is stored as text",
  input_rescaled: f => rescaled[f.detail] ? "An input was " + rescaled[f.detail] : null,
  constant_added: () => "A typed number was added to a formula",
  reference_replaced: () => "A cell reference was replaced by a typed number",
  limit_added: () => "A limit was added to a formula",
  range_narrowed: narrowed,
  references_not_updated: () => "A formula may still point to the old cells",
  lookup_columns_reordered: () => "A lookup reads columns that moved",
  total_misses_inserted: f => "A total leaves out the inserted " +
    (/^[A-Z]+:[A-Z]+$/.test(String(f.inserted ?? "").split("!").pop()) ? "columns" : "rows"),
  reads_empty_cells: () => "A formula now reads an empty cell",
  lookup_key_changed: () => "A lookup key no longer matches its row’s label",
  error_hidden: () => "A formula now hides an error",
  lookup_made_approximate: () => "A lookup was changed to an approximate match",
  new_error: f => f.after?.value ? "This cell now shows " + f.after.value : null,
  missing_sheet: f => f.sheet ? "This formula refers to a missing sheet called " + f.sheet : "A formula refers to a sheet that doesn’t exist",
  subtotal_counted_twice: () => "A total counts a subtotal twice",
  cell_counted_twice: () => "A sum adds some cells twice",
  name_redirected: () => "A named range now points elsewhere",
  name_removed: () => "A name that formulas use was deleted",
  inconsistent_with_neighbours: () => "A typed number is used where its neighbours use a cell",
  result_out_of_date: () => "The saved result doesn’t match its inputs",
  rule_failed: () => "One of your rules isn’t met",
  request_done_wrong: () => "A requested change was done differently",
  ranges_misaligned: () => "Ranges in a formula don’t line up",
  lookup_on_unsorted_data: () => "An approximate lookup reads unsorted data",
  deleted_reference_hidden: () => "A formula refers to deleted cells",
  circular_reference: () => "A formula uses its own result",
  spill_blocked: () => "A dynamic array is blocked (#SPILL!)",
  rule_not_checked: () => "One of your rules couldn’t be checked",
  no_baseline: () => "There’s no earlier version to compare with",
  not_calculated: () => "Some formulas have no saved result",
  error_shown: f => {
    const n = f.locations?.length ?? 1;
    const error = f.after?.value;
    if (!error) return null;
    return n === 1 ? "This cell shows " + error : plural(n, "cell shows", "cells show") + " " + error;
  },
};

// A change worth a look, in a few words, where a list shows old → new.
const CHANGES = {
  formula_changed: () => "formula changed",
  formula_added: () => "new formula",
  formula_deleted: () => "formula deleted",
  formula_replaced: () => "formula moved",
  formula_removed: () => "formula moved",
  sign_flipped: () => "sign flipped",
  reference_repointed: () => "reads other cells",
  range_not_extended: () => "range not extended",
  inconsistent_with_neighbours: () => "differs from its neighbours",
  partially_applied: () => "changed in only some cells",
  total_leaves_out_above: () => "may leave out a row",
  input_rescaled: f => rescaled[f.detail] ?? null,
  error_shown: f => f.after?.value ? "shows " + f.after.value : null,
  new_error: f => f.after?.value ? "shows " + f.after.value : null,
  lookup_on_unsorted_data: () => "lookup reads unsorted data",
  cell_counted_twice: () => "adds some cells twice",
  circular_reference: () => "uses its own result",
  date_typed_as_text: () => "date typed as text",
  sheet_name_in_text: () => "sheet name typed as text",
};

const title = f => String(f.title ?? "").replace(/\.$/, "");

// A possible mistake anyone sees on opening the spreadsheet: the cell shows
// an error. The others (a total counting a cell twice, a formula replaced by
// a number) are why Attestory is worth having, so they are named first.
const SEEN = new Set(["error_shown", "new_error", "spill_blocked"]);
export const visible = f => SEEN.has(f?.kind);
// Hidden mistakes first, otherwise in the order given.
export const hiddenFirst = list => [...list.filter(f => !visible(f)), ...list.filter(visible)];

// Split at the final separator so sheet names containing ! stay intact.
export function locatedMistake(location, sentence) {
  const at = location?.lastIndexOf("!");
  if (!(at > 0) || !/^\$?[A-Z]{1,3}\$?\d+$/i.test(location.slice(at + 1))) return sentence;
  return location.slice(0, at) + " · " + location.slice(at + 1) + " — " + sentence;
}

export function mistakeSentence(f) {
  return MISTAKES[f.kind]?.(f) ?? title(f);
}

export function changePhrase(f) {
  return CHANGES[f.kind]?.(f) ?? (f.title ? title(f).toLowerCase() : null);
}

export const BLOCKING_KINDS = Object.keys(MISTAKES);

// A value as a person would read it: never a long decimal. Number formats
// aren't read from the file yet, so 0.065 stays 0.065.
export function value(state) {
  if (!state || state.value_type === "empty" || state.value == null) return "empty";
  const v = state.value;
  if (state.value_type === "number" && typeof v === "number") {
    const digits = Math.abs(v) >= 100 ? 2 : Math.abs(v) >= 1 ? 3 : 4;
    return Number(v.toPrecision(12)).toLocaleString("en-US", {maximumFractionDigits: digits});
  }
  if (state.value_type === "date") return String(v).replace(/T00:00:00$/, "");
  if (state.value_type === "bool") return v ? "TRUE" : "FALSE";
  const text = String(v).replace(/[\u0000-\u001f\u007f]+/g, " ");
  return [...text].length > 30 ? [...text].slice(0, 29).join("") + "…" : text;
}

// Use compact formatting until it would conceal an edit. Show the original
// numbers then, without inventing a difference through further rounding.
export function changeValues(old, now, phrase) {
  if (phrase) return {before: null, after: null, hover: null};
  const left = fullValue(old), right = fullValue(now);
  const before = value(old), after = value(now);
  const hover = left + " → " + right;
  if (before === after && old?.value_type === "number" && now?.value_type === "number") {
    return {before: left, after: right, hover};
  }
  return {before, after, hover};
}

// A possible mistake's edit, old → new, as a person reads it: a formula as
// written, cut at 40 characters, a value as in a change row. In full on
// hover. None when the content didn't change, as for a saved result that
// is out of date.
const clip = text => [...text].length > 40 ? [...text].slice(0, 39).join("") + "…" : text;
export function mistakeEdit(oldFormula, old, newFormula, now) {
  const full = [oldFormula || fullValue(old), newFormula || fullValue(now)];
  if (full[0] === full[1]) return {edit: null, editHover: null};
  const edit = [oldFormula ? clip(oldFormula) : value(old), newFormula ? clip(newFormula) : value(now)];
  return {edit: edit[0] === edit[1] ? full : edit, editHover: full.join(" → ")};
}

// The same value in full, for hover: nothing shortened, nothing rounded.
export function fullValue(state) {
  if (!state || state.value_type === "empty" || state.value == null) return "empty";
  if (state.value_type === "date") return String(state.value).replace(/T00:00:00$/, "");
  if (state.value_type === "bool") return state.value ? "TRUE" : "FALSE";
  return String(state.value).replace(/[\u0000-\u001f\u007f]+/g, " ");
}

// What kind of change a cell's old and new contents make: a typed number
// (or date) is an input, anything else typed is text.
export function typedKind(old, now) {
  const numeric = s => s?.value_type === "number" || s?.value_type === "date";
  return numeric(old) || numeric(now) ? "input" : "text";
}

export const count = plural;

// "Budget v4.xlsx" is shown as "Budget v4"; the full name stays on hover.
export const fileTitle = name => String(name ?? "").replace(/\.(xlsx|xlsm)$/i, "");

// A reference is safe to call out only if all surrounding tokens match.
// Leave text, sheet names, tables and function names intact.
export function referenceEdits(before, after) {
  if (![before, after].every(v => typeof v === "string" && v.startsWith("=") && !/[\[\]…]/.test(v))) return null;
  const split = formula => formula.split(/("(?:[^"]|"")*"|'(?:[^']|'')*'|[\w.$]+!?)/g);
  const parts = [split(before), split(after)];
  const cell = /^\$?[A-Z]{1,3}\$?[1-9]\d{0,6}$/i;
  if (parts[0].length !== parts[1].length || parts[0].some((v, i) =>
    v !== parts[1][i] && (!cell.test(v) || !cell.test(parts[1][i]) || /^\s*\(/.test(parts[0][i+1])))) return null;
  return parts.map((tokens, n) => tokens.map((text, i) => ({text, changed: text !== parts[1-n][i]})));
}
