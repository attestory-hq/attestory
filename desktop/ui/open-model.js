// The file screen of a spreadsheet open in Excel: the same screen as a
// watched folder's file. Built from the review the window already keeps
// (review.js); findings, severities and codes don't change. Each possible
// mistake can be marked intentional on its own, as before.
import {consolidate} from "./review.js";
import {onHiddenSheet} from "./sheets.js";
import {arrange, changeCount, relative} from "./changes.js";
import {changePhrase, count, changeValues, hiddenFirst, locatedMistake, mistakeEdit, mistakeSentence, typedKind} from "./words.js";

// A review item keeps the old and new content as plain values.
const isFormula = v => typeof v === "string" && v.startsWith("=");
function state(v) {
  if (v == null) return {value_type: "empty", value: null};
  if (typeof v === "number") return {value_type: "number", value: v};
  if (typeof v === "boolean") return {value_type: "bool", value: v};
  if (/^\d{4}-\d\d-\d\dT/.test(String(v))) return {value_type: "date", value: v};
  return {value_type: "text", value: v};
}
// What words.js reads from a finding: its kind, title and new content.
const asFinding = f => ({kind: f.kind, title: f.title, from: f.from, to: f.to, sheet: f.missingSheet,
  after: state(f.savedError ?? f.to),
  locations: f.affected ? [f.location, ...f.affected] : undefined});

// A review item's sentence, for alerts and the tray.
export const itemSentence = f => mistakeSentence(asFinding(f));

export function openModel(review, ignored = new Set()) {
  const names = review?.names ?? {};
  const named = location => ({location, name: null, full: null, label: null, heading: null, ...names[location]});
  const hidden = new Set(review?.hiddenSheets ?? []);
  const items = consolidate((review?.items ?? []).map((f, index) => ({...f, index, ignored: ignored.has(f.signature)})));
  const mistakes = [];
  const taken = new Set();
  // Hidden mistakes first: they lead the sentence, the alerts and the list.
  for (const f of hiddenFirst(items)) {
    if (!f.signature || f.ignored || f.severity !== "blocking" || f.section === "resolved") continue;
    // Two findings about the same cell and the same edit are one row.
    const edit = JSON.stringify([f.location, f.from, f.to]);
    if (taken.has(edit)) continue;
    taken.add(edit);
    mistakes.push({...named(f.location), kind: f.kind, sentence: mistakeSentence(asFinding(f)), signature: f.signature,
      missingSheet: f.missingSheet, savedError: f.savedError,
      hiddenSheet: onHiddenSheet(f.location, hidden),
      oldFormula: !f.layoutChanged && isFormula(f.from) && !isFormula(f.to) ? f.from : null,
      ...(!f.layoutChanged && f.from != null && f.to !== undefined
        ? mistakeEdit(isFormula(f.from) ? f.from : null, state(f.from), isFormula(f.to) ? f.to : null, state(f.to))
        : {edit: null, editHover: null})});
  }
  const mistaken = new Set(mistakes.map(m => m.location));
  const rows = [];
  const seen = new Set();
  for (const f of items) {
    if ((f.section === "resolved" && !f.formulaRestored) || mistaken.has(f.location) || seen.has(f.location)) continue;
    if (!f.changed && !f.signature) continue;
    seen.add(f.location);
    let phrase = f.formulaRestored ? "Formula restored" : f.ignored ? "marked intentional" : f.signature ? changePhrase(asFinding(f)) : null;
    const formulas = isFormula(f.from) || isFormula(f.to);
    const kind = phrase ? "review" : formulas ? "formula" : typedKind(state(f.from), state(f.to));
    if (!phrase && isFormula(f.to) && isFormula(f.from) && f.to !== f.from) phrase = "formula changed";
    if (!phrase && isFormula(f.to) && !isFormula(f.from)) phrase = "new formula";
    if (!phrase && isFormula(f.from) && !isFormula(f.to)) phrase = f.to == null ? "formula deleted" : "formula replaced";
    rows.push({...named(f.location), kind, phrase, ...changeValues(state(f.from), state(f.to), phrase),
      formula: formulas ? JSON.stringify([relative(isFormula(f.from) ? f.from : null, f.location),
        relative(isFormula(f.to) ? f.to : null, f.location)]) : null});
  }
  const allResolved = !review?.incomplete && items.some(f => f.formulaRestored) &&
    !items.some(f => f.signature && !f.ignored);
  return {allResolved, unverified: !!review?.unverified, complete: !review?.incomplete, compared: !!review?.compared, mistakes, changes: arrange(rows)};
}

// The one sentence under the spreadsheet's name, in the window's list and
// in the tray: the first possible mistake, else how much changed.
export function openSentence(model) {
  const [first, ...rest] = model.mistakes;
  if (first) return locatedMistake(first.location, first.sentence) + (rest.length ? ", and " + rest.length + " more" : "") +
    (model.complete ? "" : ". Some checks couldn’t finish");
  if (model.unverified) return "Previous changes couldn’t be verified";
  if (model.allResolved) return "All issues resolved";
  const edits = changeCount(model.changes);
  const changed = !model.compared && !edits ? "No possible mistakes. Save to see what changed"
    : edits ? count(edits, "change", "changes") : "No changes";
  return model.complete ? changed : changed + ". Some checks couldn’t finish";
}
