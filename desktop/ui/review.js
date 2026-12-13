// Separate findings about the current workbook from findings about a single edit.
// Only a rerun of the same lint rule can establish that a finding was resolved.
const key = f => JSON.stringify([f.code || f.kind, f.location]);
const actionable = f => f.severity === "blocking" || f.severity === "review";
const content = c => c?.formula ?? c?.value ?? null;
const identity = c => c?.formula ? ["formula", c.formula] : [c?.value_type ?? "empty", content(c)];
const same = (a, b) => JSON.stringify(identity(a)) === JSON.stringify(identity(b));
const count = (n, word) => n + " " + word + (n === 1 ? "" : "s");

export function buildReview(report, lint, previousLint, before, after) {
  const prior = new Map((previousLint?.findings ?? []).filter(actionable).map(f => [key(f), f]));
  const live = new Map(lint.findings.filter(actionable).map(f => [key(f), f]));
  const stopped = new Set([...lint.checks, ...(previousLint?.checks ?? [])]
    .filter(c => c.status === "incomplete").map(c => c.id));
  const findings = new Map(live);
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
    if (f.kind === "new_error" && ["ERR004", "ERR006"].some(code =>
      live.has(key({code, location: f.location})))) continue;
    if (actionable(f) && !findings.has(key(f))) findings.set(key(f), f);
  }
  const items = [];
  for (const [id, f] of findings) {
    const was = prior.get(id);
    const old = before?.cells[f.location];
    const current = after.cells[f.location];
    const members = f.locations ?? [f.location];
    const existing = !before || stopped.has(f.code) || before.sha256 && before.sha256 === after.sha256 ||
      (was && was.severity === f.severity && members.every(addr => same(before.cells[addr], after.cells[addr])));

    const signature = JSON.stringify([id, f.severity, identity(current), members.map(addr => [addr, identity(after.cells[addr])])]);
    items.push({
      section: existing ? "existing" : "new", signature,
      code: f.code || f.kind, location: f.location, severity: f.severity,
      title: f.title, text: f.stale ? f.explanation + " Saved results also differ at " + f.stale.join(", ") + "." : f.explanation, action: f.next_step,
      from: before ? content(f.before ?? old) : null, to: content(f.after ?? current),
      changed: !!before && !same(f.before ?? old, f.after ?? current),
    });
  }
  for (const [id, f] of prior) {
    if (!live.has(id) && !stopped.has(f.code) && lint.checks.some(c => c.id === f.code && c.status !== "incomplete")) {
      items.push({section: "resolved", code: f.code, location: f.location, title: f.title, severity: f.severity});
    }
  }
  const locations = new Set(items.filter(i => i.changed).map(i => i.location));
  for (const location of report.direct_edits) {
    if (locations.has(location)) continue;
    const f = edits.get(location);
    items.push({section: "other", code: "edit", title: "Cell edited", location, changed: true,
      from: content(f?.before ?? before?.cells[location]), to: content(f?.after ?? after.cells[location])});
  }
  return {items, compared: !!before, edits: report.direct_edits.length, sheets: after.sheets.length,
    incomplete: report.outcome === "INCOMPLETE" || lint.checks.some(c => c.status === "incomplete"),
    checks: report.checks.length, stopped: [...stopped]};
}

export function describeReview(review, ignored) {
  const open = review.items.filter(f => f.signature && !ignored.has(f.signature));
  const fresh = open.filter(f => f.section === "new");
  const errors = open.filter(f => f.severity === "blocking");
  const warnings = open.length - errors.length;
  const headline = review.incomplete ? "Some checks could not finish"
    : !review.compared ? "Opening check" : fresh.length ? count(fresh.length, "new issue") : "No new issues";
  const summary = [review.compared ? count(review.edits, "cell edit") : null,
    count(errors.length, "error"), count(warnings, "warning")].filter(Boolean).join(" · ");
  const problems = fresh.filter(f => f.severity === "blocking")
    .map(f => ({key: f.signature, title: f.title, severity: f.severity, location: f.location}));
  // Opening checks cover the whole workbook. Later verdicts cover changes,
  // while the summary and existing section still include inherited findings.
  const failed = review.compared ? problems.length > 0 : errors.length > 0;
  return {outcome: review.incomplete ? "INCOMPLETE" : failed ? "FAIL" : "PASS",
    headline, summary, issues: open.length, problems};
}

export function groupFindings(items) {
  const groups = new Map();
  for (const item of items) {
    const sheet = item.location.slice(0, item.location.lastIndexOf("!"));
    const id = JSON.stringify([sheet, item.code, item.severity]);
    if (!groups.has(id)) groups.set(id, {sheet, rows: []});
    groups.get(id).rows.push(item);
  }
  return [...groups.values()].sort((a, b) =>
    Number(b.rows[0].severity === "blocking") - Number(a.rows[0].severity === "blocking"));
}
