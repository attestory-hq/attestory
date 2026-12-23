// Retain only the fields needed by audit and combine. The encoded byte count
// is the cache budget, not an estimate of peak memory during a check.
export function pack(snapshot, lint, current = lint) {
  const {cells, ...metadata} = snapshot;
  const rows = [];
  for (const address in cells) {
    const c = cells[address];
    rows.push([address, c.formula, c.formula_kind, c.normalized_formula, c.value, c.value_type]);
  }
  const findings = lint.findings.map(({code, kind, location, severity, title}) => ({code, kind, location, severity, title}));
  const errors = current.findings.filter(f => f.kind === "error_shown")
    .map(({code, kind, location, severity, title}) => ({code, kind, location, severity, title}));
  return new TextEncoder().encode(JSON.stringify({metadata, rows, findings, errors, checks: lint.checks}));
}

export function unpack(bytes) {
  const {metadata, rows, findings, errors, checks} = JSON.parse(new TextDecoder().decode(bytes));
  const cells = {};
  for (const [address, formula, formula_kind, normalized_formula, value, value_type] of rows) {
    cells[address] = {formula, formula_kind, normalized_formula, value, value_type};
  }
  const reviewLint = errors && {checks, findings: findings.filter(f => f.kind !== "error_shown").concat(errors)};
  return {snapshot: {...metadata, cells}, lint: {findings, checks}, reviewLint};
}

export class Cache {
  constructor(limit) {
    this.limit = limit;
    this.entries = new Map();
    this.bytes = 0;
  }
  get(key) { return this.entries.get(key); }
  forget(key) {
    this.bytes -= this.entries.get(key)?.byteLength ?? 0;
    this.entries.delete(key);
  }
  set(key, value) {
    this.forget(key);
    if (value.byteLength > this.limit) return false;
    while (this.bytes + value.byteLength > this.limit) this.forget(this.entries.keys().next().value);
    this.entries.set(key, value);
    this.bytes += value.byteLength;
    return true;
  }
}

// Checking the same saved contents again should preserve the comparison
// that revealed a regression. A limited check never replaces a full one here.
export function matchingReport(previous, next, cached) {
  if (!cached || !previous || !next || previous.length !== next.length) return null;
  for (let i = 0; i < next.length; i++) {
    if (previous[i] !== next[i]) return null;
  }
  const entry = JSON.parse(new TextDecoder().decode(cached));
  return entry.review && !entry.review.incomplete ? entry : null;
}
