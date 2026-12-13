// Retain only the fields needed by audit and combine. The encoded byte count
// is the cache budget, not an estimate of peak memory during a check.
export function pack(snapshot, lint) {
  const {cells, ...metadata} = snapshot;
  const rows = [];
  for (const address in cells) {
    const c = cells[address];
    rows.push([address, c.formula, c.formula_kind, c.normalized_formula, c.value, c.value_type]);
  }
  const findings = lint.findings.map(({code, kind, location, severity, title}) => ({code, kind, location, severity, title}));
  return new TextEncoder().encode(JSON.stringify({metadata, rows, findings, checks: lint.checks}));
}

export function unpack(bytes) {
  const {metadata, rows, findings, checks} = JSON.parse(new TextDecoder().decode(bytes));
  const cells = {};
  for (const [address, formula, formula_kind, normalized_formula, value, value_type] of rows) {
    cells[address] = {formula, formula_kind, normalized_formula, value, value_type};
  }
  return {snapshot: {...metadata, cells}, lint: {findings, checks}};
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
