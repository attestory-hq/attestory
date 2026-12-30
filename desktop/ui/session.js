// Retain only the fields needed by audit and combine. The encoded byte count
// is the cache budget, not an estimate of peak memory during a check.
export function pack(snapshot, lint, current = lint, sheetIndex, hiddenSheets) {
  const {cells, ...metadata} = snapshot;
  const rows = [];
  for (const address in cells) {
    const c = cells[address];
    rows.push([address, c.formula, c.formula_kind, c.normalized_formula, c.value, c.value_type]);
  }
  const findings = lint.findings.map(({code, kind, location, severity, title}) => ({code, kind, location, severity, title}));
  const errors = current.findings.filter(f => f.kind === "error_shown")
    .map(({code, kind, location, severity, title}) => ({code, kind, location, severity, title}));
  return new TextEncoder().encode(JSON.stringify({metadata, rows, findings, errors, sheetIndex, hiddenSheets, checks: lint.checks}));
}

export function unpack(bytes) {
  const {metadata, rows, findings, errors, sheetIndex, hiddenSheets, checks} = JSON.parse(new TextDecoder().decode(bytes));
  const cells = {};
  for (const [address, formula, formula_kind, normalized_formula, value, value_type] of rows) {
    cells[address] = {formula, formula_kind, normalized_formula, value, value_type};
  }
  const reviewLint = errors && {checks, findings: findings.filter(f => f.kind !== "error_shown").concat(errors)};
  return {snapshot: {...metadata, cells}, lint: {findings, checks}, reviewLint, sheetIndex, hiddenSheets};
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

// Compare every checker input, including cached results and workbook-wide
// settings. ZIP timestamps and other container-only changes are irrelevant.
export function sameWorkbook(before, after) {
  if (before === after) return true;
  const metadata = ({sha256, cells, ...rest}) => JSON.stringify(rest);
  if (metadata(before) !== metadata(after)) return false;
  const keys = Object.keys(before.cells);
  const other = Object.keys(after.cells);
  return keys.length === other.length && keys.every((key, i) => {
    if (key !== other[i]) return false;
    const a = before.cells[key], b = after.cells[key];
    return a.formula === b.formula && a.formula_kind === b.formula_kind &&
      a.normalized_formula === b.normalized_formula && a.value_type === b.value_type && Object.is(a.value, b.value);
  });
}

// Separate from report and snapshot eviction. Keep just unresolved direct
// edits in this process, never a workbook or a report on disk.
export class PendingEdits {
  constructor(limit = 2 * 1024 * 1024) { this.cache = new Cache(limit); }
  remember(path, review, ignored) {
    if (review?.unverified) return this.cache.forget(path);
    if (!review || review.incomplete) return;
    const edits = review.items.filter(f => f.pendingEdit && f.signature && !ignored.has(f.signature));
    if (!edits.length) return this.cache.forget(path);
    // Only use the fast path if the retained edits cover every finding.
    // Do not replay unrelated inputs, resolved changes or intentional choices.
    let summary;
    if (review.sha256 && !ignored.size && !review.items.some(f => f.signature && !f.pendingEdit)) {
      const {formulas, sheets, coverage, checks, stopped, excluded, hiddenSheets} = review;
      const names = Object.fromEntries(edits.map(f => [f.location, review.names?.[f.location]]));
      summary = {formulas, sheets, coverage, checks, stopped, excluded, hiddenSheets, names};
    }
    const bytes = new TextEncoder().encode(JSON.stringify({sha: review.sha256, edits, summary}));
    this.cache.set(path, bytes);
  }
  async unchanged(path, saved) {
    const entry = this.cache.get(path);
    if (!entry) return null;
    const {sha, edits, summary} = JSON.parse(new TextDecoder().decode(entry));
    if (!summary || !globalThis.crypto?.subtle) return null;
    const start = performance.now();
    const hash = await crypto.subtle.digest("SHA-256", saved);
    const hex = [...new Uint8Array(hash)].map(b => b.toString(16).padStart(2, "0")).join("");
    if (hex !== sha || this.cache.get(path) !== entry) return null;
    const items = edits.map(f => ({...f, section: "existing", changed: false}));
    return {...summary, sha256: sha, items, incomplete: false, edits: 0, compared: false,
      ms: performance.now() - start, timings: {reusedReopen: true}};
  }
  has(path) { return !!this.cache.get(path); }
  read(path) {
    const bytes = this.cache.get(path);
    if (!bytes) return [];
    const {sha, edits} = JSON.parse(new TextDecoder().decode(bytes));
    return edits.map(f => ({...f, lastSeenHash: sha}));
  }
}
