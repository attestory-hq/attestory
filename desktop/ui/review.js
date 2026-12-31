import {changedInputs} from "./vendor/attestory-core.mjs";
import {relative} from "./changes.js";
import {hiddenFirst} from "./words.js";
// Separate findings about the current workbook from findings about a single edit.
// Only a rerun of the same lint rule can establish that a finding was resolved.
const key = f => JSON.stringify([f.code || f.kind, f.location]);
const actionable = f => f.severity === "blocking" || f.severity === "review";
const content = c => c?.formula ?? c?.value ?? null;
const identity = c => c?.formula ? ["formula", c.formula] : [c?.value_type ?? "empty", content(c)];
const same = (a, b) => JSON.stringify(identity(a)) === JSON.stringify(identity(b));
const count = (n, word) => n + " " + word + (n === 1 ? "" : "s");

// The desktop review already shows the cell and the formulas. For a
// misaligned range keep the pairing explanation without the next step.
function evidence(f) {
  if (f.kind === "formula_changed") return "";
  if (f.kind === "ranges_misaligned") {
    const description = (f.explanation ?? "").replace(/ Check whether that offset is intentional[.]$/, "");
    const start = description.lastIndexOf("Each value is matched");
    if (start >= 0) return description.slice(start);
    return f.detail ? `The two ranges ${f.detail}.` : "";
  }
  if (f.stale) return f.explanation + " Saved results also differ at " + f.stale.join(", ") + ".";
  return f.explanation;
}

function savedResults(old, current) {
  if (old?.formula && current?.formula && old.value_type === "number" && current.value_type === "number" &&
      Number.isFinite(old.value) && Number.isFinite(current.value) && old.value !== current.value) {
    return [old.value, current.value];
  }
}

// Require corroboration on each affected sheet, independently of the edited
// cells. Use the same row, column and sheet mappings as the folder comparison.
// A matching filename or a matching value at the old address isn't evidence.
export function verifiedLocations(before, after, pending, alignment) {
  if (!before) return false;
  const sheet = address => address.slice(0, address.lastIndexOf("!"));
  const targets = new Set(pending.map(f => f.location));
  const evidence = new Map();
  const names = new Set(after.sheets);
  for (const address of targets) {
    const mapped = alignment ? alignment(address) : address;
    if (!mapped || !names.has(sheet(mapped))) return false;
    evidence.set(sheet(address), {total: 0, matches: 0, distinctive: false});
  }
  for (const address in before.cells) {
    const score = evidence.get(sheet(address));
    if (!score || targets.has(address)) continue;
    const old = before.cells[address];
    if (content(old) == null) continue;
    score.total++;
    const mapped = alignment ? alignment(address) : address;
    const cell = mapped && after.cells[mapped];
    if (!cell) continue;
    if (old.formula ? cell.formula && (old.formula === cell.formula ||
        relative(old.formula, address) === relative(cell.formula, mapped)) :
        !cell.formula && old.value_type === cell.value_type && old.value === cell.value) {
      score.matches++;
      if (old.formula || typeof old.value === "string") score.distinctive = true;
    }
  }
  return [...evidence.values()].every(s => s.distinctive && s.matches >= 2 && s.matches * 2 >= s.total);
}

// Only direct comparison findings survive across saves. Lint rechecks its
// own findings. A changed cell must be assessed again, never blindly carried.
export function retainEdits(review, pending, after, alignment) {
  if (!pending.length) return;
  const active = new Set(review.items.filter(f => f.signature).map(key));
  const edits = new Map(review.items.filter(f => f.changed && !f.signature).map(f => [f.location, f]));
  const flagged = new Set(review.items.filter(f => f.signature).map(f => f.location));
  const sheets = new Set(after.sheets);
  for (const f of pending) {
    const location = alignment ? alignment(f.location) : f.location;
    if (!location || !sheets.has(location.slice(0, location.lastIndexOf("!"))) ||
        active.has(key({...f, location}))) continue;
    const current = after.cells[location];
    const replacement = f.kind === "formula_replaced" || f.kind === "formula_removed" ||
      f.kind === "check_references";
    // Alignment maps cells, not the operands of the formula they used to
    // contain. References on another sheet can move even if this cell didn't.
    const reopened = !!f.lastSeenHash;
    // An identical saved version still has the same cell coordinates.
    // For an external edit, do not suggest copying a potentially stale formula.
    const unsafe = f.layoutChanged || review.layoutChanged || !!alignment ||
      (!review.compared && !(reopened && f.lastSeenHash === after.sha256));
    if (reopened && !unsafe && replacement && current?.formula && current.formula === f.from && !review.compared) continue;
    if (replacement && unsafe && current?.formula && current.formula === f.from) {
      if (active.has(key({code: "check_references", location}))) continue;
      active.add(key({code: "check_references", location}));
      const title = "Check the references in this formula after the layout changed";
      const signature = JSON.stringify(["check_references", location, current.formula]);
      review.items.push({...f, kind: "check_references", code: "check_references", title,
        section: "existing", location, signature, changed: false, layoutChanged: true,
        text: "", to: current.formula});
      continue;
    }
    // Only an actual formula matching the original is a restoration.
    const edit = edits.get(location);
    if (!unsafe && replacement && edit && !review.incomplete && review.compared && !flagged.has(location) &&
        current?.formula && current.formula === f.from && edit.from === f.to) {
      Object.assign(edit, {section: "resolved", formulaRestored: true, title: "Previous formula restored"});
    }
    if (replacement ? current?.formula : content(current) !== f.to) continue;
    // An intentional exception applies only to the exact content accepted.
    const signature = location === f.location && content(current) === f.to ? f.signature
      : JSON.stringify([f.code, location, f.from, identity(current)]);
    review.items.push({...f, location, signature, layoutChanged: unsafe, section: "existing", changed: false,
      kind: replacement ? (current ? "formula_replaced" : "formula_removed") : f.kind,
      to: content(current)});
  }
}

export function changedLayout(before, after, alignment) {
  return !!alignment || (!!before && JSON.stringify(before.sheets) !== JSON.stringify(after.sheets));
}

export function buildReview(report, lint, previousLint, before, after, alignment) {
  const layoutChanged = changedLayout(before, after, alignment);
  const prior = new Map();
  const origins = new Map();
  for (const f of (previousLint?.findings ?? []).filter(actionable)) {
    const location = alignment ? alignment(f.location) : f.location;
    if (!location) continue;
    if (alignment) {
      for (const addr of f.locations ?? [f.location]) {
        const mapped = alignment(addr);
        if (mapped) origins.set(mapped, addr);
      }
    }
    const aligned = {...f, location};
    prior.set(key(aligned), aligned);
  }
  const oldCell = addr => before?.cells[origins.get(addr) ?? addr];
  const direct = new Set(report.direct_edits);
  const live = new Map(lint.findings.filter(actionable).map(f => [key(f), f]));
  const stopped = new Set([...lint.checks, ...(previousLint?.checks ?? [])]
    .filter(c => c.status === "incomplete").map(c => c.id));
  const findings = new Map(live);
  const covered = new Set();
  const liveMembers = new Set(live.keys());
  for (const f of live.values()) {
    if (f.code === "ERR006" || f.code === "ERR004") {
      for (const address of f.locations ?? [f.location]) {
        covered.add(address);
        liveMembers.add(key({...f, location: address}));
      }
    }
  }
  // A loop can also make its own cached results stale. Show that evidence
  // under the loop, without turning unchanged members into new alerts.
  const loops = new Map();
  for (const [id, f] of live) {
    if (f.kind === "circular_reference") {
      for (const address of f.locations ?? [f.location]) loops.set(address, id);
    }
  }
  const edits = new Map();
  for (const f of report.findings) {
    if (f.before || f.after) edits.set(f.location, f);
    if (f.kind === "result_out_of_date" && loops.has(f.location)) {
      const id = loops.get(f.location);
      const loop = findings.get(id);
      findings.set(id, {...loop, stale: [...(loop.stale ?? []), f.location]});
      continue;
    }
    // Keep the specific Excel error from lint, including the dedicated spill rule.
    if (f.kind === "new_error" && covered.has(f.location)) continue;
    if (f.kind === "error_shown" && f.code === "ERR006") continue;
    if (actionable(f) && !findings.has(key(f))) findings.set(key(f), f);
  }
  const items = [];
  for (const [id, f] of findings) {
    const was = prior.get(id);
    const old = oldCell(f.location);
    const current = after.cells[f.location];
    const members = f.locations ?? [f.location];
    const existing = !before || stopped.has(f.code) || before.sha256 && before.sha256 === after.sha256 ||
      (was && was.severity === f.severity && members.every(addr =>
        same(oldCell(addr), after.cells[addr]) ||
        (alignment && origins.has(addr) && !direct.has(addr) && oldCell(addr)?.formula &&
          after.cells[addr]?.formula && oldCell(addr).value === after.cells[addr].value)));

    const signature = JSON.stringify([id, f.severity, identity(current), members.map(addr => [addr, identity(after.cells[addr])])]);
    items.push({
      section: existing ? "existing" : "new", signature,
      layoutChanged, pendingEdit: !live.has(id) && f.severity === "blocking" && direct.has(f.location),
      kind: f.kind, code: f.code || f.kind, location: f.location, severity: f.severity,
      title: f.title, text: evidence(f),
      broken: f.broken || f.kind === "deleted_reference_hidden", chain: f.chain, notify: f.notify ?? true,
      affected: f.kind === "error_shown" && members.length > 1 ? members.slice(1) : undefined,
      missingSheet: f.kind === "missing_sheet" ? f.sheet : undefined,
      savedError: current?.value_type === "error" ? current.value : undefined,
      results: savedResults(old, current),
      from: before ? content(f.before ?? old) : null, to: content(f.after ?? current),
      changed: !!before && !same(f.before ?? old, f.after ?? current),
    });
  }
  for (const [id, f] of prior) {
    if (!liveMembers.has(id) && !stopped.has(f.code) && lint.checks.some(c => c.id === f.code && c.status !== "incomplete")) {
      const old = oldCell(f.location), current = after.cells[f.location];
      items.push({section: "resolved", code: f.code, location: f.location, title: f.title, severity: f.severity,
        changed: !same(old, current), from: content(old), to: content(current),
        results: savedResults(old, current)});
    }
  }
  const locations = new Set(items.filter(i => i.changed).map(i => i.location));
  const inputs = new Set(changedInputs(report, after).map(f => f.location));
  for (const location of report.direct_edits) {
    if (locations.has(location)) continue;
    const f = edits.get(location);
    const input = inputs.has(location);
    items.push({section: input ? "inputs" : "other", code: input ? "input" : "edit",
      title: input ? "Input changed" : "Cell edited", location, changed: true,
      from: content(f?.before ?? before?.cells[location]), to: content(f?.after ?? after.cells[location])});
  }
  return {items, layoutChanged, compared: !!before, edits: report.direct_edits.length, sheets: after.sheets.length,
    incomplete: report.outcome === "INCOMPLETE" || lint.checks.some(c => c.status === "incomplete"),
    coverage: report.checks.map(({id, label, status}) => ({label: label || id, status})),
    excluded: report.not_inspected ?? [],
    checks: report.checks.length, stopped: [...stopped]};
}

// Lint and comparison can both diagnose the same edit. Preserve independent
// rules and cells, preferring the blocking diagnosis for a matching pair.
export function consolidate(items) {
  const diagnoses = new Map();
  const duplicates = new Set();
  for (const f of items) {
    if (!f.signature || !f.kind || !f.changed || f.ignored) continue;
    const id = JSON.stringify([f.location, f.section, f.kind]);
    const other = diagnoses.get(id);
    if (other && other.from === f.from && other.to === f.to && other.code !== f.code) {
      if (other.severity === "blocking" || f.severity !== "blocking") {
        duplicates.add(f);
        continue;
      }
      duplicates.add(other);
    }
    diagnoses.set(id, f);
  }
  const unique = items.filter(f => !duplicates.has(f));
  const primary = new Map();
  for (const f of unique) {
    if (f.signature && f.severity === "blocking" && f.changed && !f.ignored) {
      primary.set(f.location, {...f, related: []});
    }
  }
  return unique.filter(f => {
    const error = primary.get(f.location);
    if (!error || f.ignored || f.section !== error.section || f.severity !== "review" ||
        !f.changed || f.from !== error.from || f.to !== error.to) return true;
    const pattern = error.kind === "cell_counted_twice" && f.kind === "inconsistent_with_neighbours";
    if (!pattern && f.kind !== "formula_changed") return true;
    error.related.push(f);
    return false;
  }).map(f => {
    const error = primary.get(f.location);
    return error && error.signature === f.signature ? error : f;
  });
}

// A comparison can flag the reverse edit too. Only recognize a restoration
// when the exact formula returned and the same cell has no live lint error.
export function recognizeRestoration(review, previous) {
  if (!previous || review.layoutChanged || review.incomplete || previous.incomplete || !review.compared) return;
  const old = new Map(previous.items.filter(f => !f.layoutChanged && (f.pendingEdit || (f.changed && f.section === "new")) &&
    (f.kind === "formula_changed" || f.kind === "range_narrowed")).map(f => [f.location, f]));
  const live = new Set(review.items.filter(f => f.signature && f.kind !== "formula_changed").map(f => f.location));
  const cleared = new Map(review.items.filter(f => f.section === "resolved").map(f => [f.location, f]));
  for (const f of review.items) {
    const prior = old.get(f.location);
    if (!prior || live.has(f.location) || f.severity !== "review" || f.kind !== "formula_changed" || f.section !== "new" ||
        f.from !== prior.to || f.to !== prior.from || typeof f.to !== "string") continue;
    const resolved = cleared.get(f.location);
    if (resolved) {
      Object.assign(resolved, {formulaRestored: true, changed: true, from: f.from, to: f.to});
      f.restored = true;
      continue;
    }
    f.section = "resolved";
    f.formulaRestored = true;
    f.title = "Previous formula restored";
    delete f.signature;
    delete f.text;

  }
  review.items = review.items.filter(f => !f.restored);
}

export const alertKey = f => JSON.stringify([f.code, f.location]);

export function describeReview(review, ignored) {
  const open = consolidate(review.items.filter(f => f.signature && !ignored.has(f.signature)));
  const fresh = open.filter(f => f.section === "new");
  const errors = open.filter(f => f.severity === "blocking");
  const warnings = open.length - errors.length;
  const resolved = new Set(review.items.filter(f => f.section === "resolved").map(f => f.location)).size;
  const broken = errors.filter(f => f.broken).length;
  // After a save, errors the workbook already had are still open: say so
  // rather than "No new issues" alone, so a red verdict always has a reason.
  const still = review.compared && !fresh.length && !broken && errors.length
    ? " · " + count(errors.length, "error") + " still open" : "";
  const inputs = review.items.filter(f => f.section === "inputs").length;
  const headline = review.unverified ? "Previous changes couldn’t be verified" : review.incomplete ? "Some checks could not finish"
    : review.formulas === 0 && !open.length && !resolved ? "No formulas to check"
    : review.compared && fresh.length ? count(fresh.length, "new issue")
    : broken ? "Broken reference detected"
    : !review.compared ? "Opening check"
    : inputs && !open.length && !resolved ? count(inputs, "input") + " changed"
    : (resolved ? count(resolved, "issue") + " resolved" : "No new issues") + still;
  const summary = [review.compared ? count(review.edits, "cell edit") : null,
    count(errors.length, "error"), count(warnings, "warning")].filter(Boolean).join(" · ");
  const freshErrors = fresh.filter(f => f.severity === "blocking");
  // The verdict counts every error. Notifications leave out those that
  // shouldn't interrupt, and name a mistake nobody sees on opening first.
  const problems = hiddenFirst(freshErrors).filter(f => f.notify !== false)
    .map(f => ({key: alertKey(f), title: f.title, severity: f.severity, location: f.location}));
  // The verdict is the saved workbook's state, as `attestory lint` gives it:
  // an error it still shows keeps it red on every save, new or not. The
  // comparison's own verdict (did these edits break anything, as
  // `attestory compare` gives it) only decides when a pinned baseline moves on.
  const changesFailed = broken > 0 || (review.compared ? freshErrors.length > 0 : errors.length > 0);
  const state = outcome => review.incomplete ? "INCOMPLETE" : outcome ? "FAIL" : "PASS";
  return {outcome: state(errors.length > 0), comparedOutcome: state(changesFailed),
    headline, summary, issues: open.length, problems};
}

export function groupFindings(items) {
  const groups = new Map();
  for (const item of items) {
    const sheet = item.location.slice(0, item.location.lastIndexOf("!"));
    const id = JSON.stringify([sheet, item.code, item.severity, item.code === "ERR006" ? item.title : null]);
    if (!groups.has(id)) groups.set(id, {sheet, rows: []});
    groups.get(id).rows.push(item);
  }
  return [...groups.values()].sort((a, b) =>
    Number(b.rows[0].severity === "blocking") - Number(a.rows[0].severity === "blocking"));
}
