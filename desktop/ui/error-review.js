// Present the saved errors separately from the portable, sheet-based lint report.
import {traceErrors} from "./vendor/attestory-core.mjs";

export function errorReview(snapshot, lint) {
  const errors = lint.findings.filter(f => f.kind === "error_shown" && f.detail !== "non_excel_error");
  // Grouping changes how errors are shown, not how serious they are: the
  // verdict stays lint's, as in the CLI and the browser.
  const severities = new Map(errors.flatMap(f => (f.locations ?? [f.location]).map(at => [at, f.severity])));
  if (!errors.length) return lint;
  const cells = errors.flatMap(f => f.locations ?? [f.location]);
  const {parents, causes} = traceErrors(snapshot, cells);
  // Iterative path compression keeps long chains linear. A cycle has no
  // identifiable source, so leave its members in the ordinary sheet group.
  const roots = new Map();
  for (const cell of cells) {
    const path = new Set();
    let at = cell;
    while (parents.has(at) && !roots.has(at) && !path.has(at)) {
      path.add(at);
      at = parents.get(at);
    }
    const root = path.has(at) ? null : roots.has(at) ? roots.get(at) : at;
    for (const member of path) roots.set(member, root);
  }
  const chains = new Set(roots.values());
  const groups = new Map();
  for (const address of cells) {
    const location = roots.get(address) ?? address;
    const error = snapshot.cells[location].value;
    const broken = causes.get(location) === "lost_reference";
    const chain = chains.has(location);
    const sheet = location.slice(0, location.lastIndexOf("!"));
    const key = JSON.stringify([chain ? location : null, sheet, error, broken]);
    if (!groups.has(key)) groups.set(key, {location, error, broken, chain, locations: [location]});
    if (address !== groups.get(key).location) groups.get(key).locations.push(address);
  }
  const findings = lint.findings.filter(f => f.kind !== "error_shown" || f.detail === "non_excel_error");
  for (const {location, error, broken, chain, locations} of groups.values()) {
    const n = locations.length;
    const title = broken ? "Broken reference" : "Saved error · " + error;
    const evidence = broken ? "The formula contains #REF!." : "The saved result shows " + error + ".";
    const detail = chain
      ? " " + (n - 1) + " dependent " + (n === 2 ? "cell shows" : "cells show") + " the same error."
      : n > 1 ? " " + n + " cells on this sheet have the same issue." : "";
    // #N/A is often deliberate (lookups, gaps in charts): still an error, never a notification.
    findings.push({code: "ERR006", kind: "error_shown", title, location, locations, broken, chain,
      notify: error !== "#N/A", severity: severities.get(location) ?? "blocking", explanation: evidence + detail});
  }
  return {...lint, findings};
}
