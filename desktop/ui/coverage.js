// The main window and tray use the same counts. Saved copies can also include
// missing files, so storage is never used as a proxy for live coverage.
export function coverage(c, paused = false) {
  if (!c) return {text: "", label: "", limited: false};
  if (c.index_unavailable) return {text: "We can’t open the saved list. In Settings, stop watching to delete the saved copies, then choose the folder again.",
    label: "Interrupted", limited: true};
  if (paused) return {text: "Checking paused. Resume in Settings.", label: "Paused", limited: true};
  if (c.scanning) {
    const text = c.progress ? "Getting started · " + c.progress[0] + " of " + c.progress[1] +
      (c.progress[1] === 1 ? " spreadsheet" : " spreadsheets") : "Finding spreadsheets…";
    return {text, label: "Setting up", limited: false};
  }
  if (c.offline) return {text: unreachable(c), label: "Interrupted", limited: true};
  const limited = !!(c.gaps || c.unavailable);
  const text = ["Watching " + c.covered + (c.covered === 1 ? " spreadsheet" : " spreadsheets")];
  if (c.pending) text.push(c.pending + (c.pending === 1 ? " new file to review" : " new files to review"));
  // The list's words: "38 spreadsheets are only online".
  const some = (n, one, many) => n + (n === 1 ? " spreadsheet " + one : " spreadsheets " + many);
  if (c.online) text.push(some(c.online, "is only online", "are only online"));
  if (c.protected) text.push(some(c.protected, "is password-protected", "are password-protected"));
  if (c.large) text.push(some(c.large, "is too large to check", "are too large to check"));
  if (c.unwatched || c.full) text.push(some((c.unwatched ?? 0) + (c.full ?? 0), "isn’t watched", "aren’t watched"));
  if (c.unavailable) text.push(some(c.unavailable, "couldn’t be read", "couldn’t be read"));
  if (c.gaps) text.push("Some checks couldn’t finish");
  if (!c.covered && !c.pending && !limited) text.push("Waiting for .xlsx or .xlsm files");
  return {text: text.join(" · "), label: c.needs ? "Needs a look" : limited ? "Some files couldn’t be checked" : "Watching", limited};
}

// The folder by name, and what to do if it was moved: "Change" is the
// button next to the folder in Settings.
const unreachable = c => "We can’t reach " + (c.name || "this folder") +
  ". If you moved or renamed it, choose it again with Change in Settings. We’ll keep trying.";

const spreadsheets = n => n + (n === 1 ? " spreadsheet" : " spreadsheets");

// How many spreadsheets the first look checks while it runs, 0 while the
// folder is still being read and the number isn't known; else null. Also
// right after a restart: until then, "Nothing to check" wouldn't be true.
function checking(c) {
  if (!c || c.index_unavailable) return null;
  if (c.scanning) return c.progress?.[1] ?? 0;
  return !c.offline && c.first ? c.first.total : null;
}

// The heading of the window and the tray: a possible mistake, then paused,
// then checking. The first look's count comes before "Some checks couldn’t
// finish": until it is done, more is coming. "Some checks couldn’t finish"
// is only for real failures: a comparison or first look that failed or
// stopped halfway, a file that can't be read, the saved list. Files only
// online, password-protected or too large are normal with OneDrive and
// don't go away: the list says they weren't checked. `partial`: a check of
// a spreadsheet open in Excel failed (openFailed).
export function folderHeading(c, {mistakes = 0, paused = false, partial = false, busy = false, waiting = false, disconnected = false} = {}) {
  if (mistakes) return spreadsheets(mistakes) + " to check";
  if (paused) return "Checking paused";
  const n = checking(c);
  if (n) return "Checking " + spreadsheets(n);
  if (n === 0) return "Checking spreadsheets…";
  if (c?.index_unavailable) return "Some checks couldn’t finish";
  if (c?.offline) return "Can’t reach " + c.name;
  if (partial || c?.gaps || c?.unavailable || c?.stopped) return "Some checks couldn’t finish";
  if (c?.awaiting_comparison) return spreadsheets(c.awaiting_comparison) + " waiting to be checked";
  if (disconnected) return "Waiting for Excel";
  if (waiting && !busy) return "Waiting for a save";
  return busy ? "Checking spreadsheets…" : "Nothing to check";
}

// A spreadsheet open in Excel whose check failed or stopped halfway. One
// not saved yet, or not .xlsx or .xlsm, isn't a failed check.
export const openFailed = w => ["INCOMPLETE", "ERROR"].includes(w?.last?.outcome);

// A spreadsheet open in Excel with no check yet.
export const waitingLine = paused => paused ? "Not checked while paused." : "Save it to check it.";

// The line under it: how many are left, else what is watched.
export function folderLead(c, paused = false, mistakes = 0) {
  if (!c) return "";
  if (paused) return "Checking is paused.";
  if (c.index_unavailable || c.scanning) return coverage(c).text;
  if (c.offline) return unreachable(c);
  const first = c.first;
  if (first && mistakes) {
    return first.left ? "Still checking: " + first.left + " of " + first.total + " left." : "Still comparing earlier versions.";
  }
  if (first) return first.left ? first.left + " left." : "Comparing earlier versions.";
  return "Watching " + spreadsheets(c.covered) + " in " + c.name + ".";
}

// Files only online are never downloaded. Say once how to include them,
// with the words of Microsoft's OneDrive menu (support.microsoft.com,
// "Save disk space with OneDrive Files On-Demand" for Windows and for Mac).
export function onlineOnly(c) {
  if (!c?.online) return "";
  const one = c.online === 1;
  return c.online + " of " + c.total + " spreadsheets " + (one ? "is" : "are") +
    " only online, so Attestory can’t check " + (one ? "it" : "them") + ". To include " + (one ? "it" : "them") +
    ", right-click the folder in " + (c.mac ? "Finder" : "File Explorer") + " and choose ‘Always keep on this device’.";
}

export function progress(bar, c, paused) {
  bar.hidden = !c?.scanning || paused;
  if (!c?.progress?.[1]) bar.removeAttribute("value");
  else { bar.max = c.progress[1]; bar.value = c.progress[0]; }
}

export function savedCopies(count, bytes) {
  const mb = bytes / 1_000_000;
  const size = bytes > 0 && mb < 0.1 ? "<0.1" : mb.toFixed(1);
  return count + (count === 1 ? " saved copy" : " saved copies") + " · " + size + " MB";
}

// An open spreadsheet with its own finding takes precedence. A clean
// open check must never displace a comparison against an older copy.
export function reviewRows(open, folder) {
  const same = p => String(p ?? "").replace(/^\\\\\?\\/, "").toLowerCase();
  const flagged = new Set(open.filter(r => r.mistake).map(r => same(r.path ?? r.hover)));
  const needs = folder.filter(r => r.needs && !flagged.has(same(r.path)));
  const paths = new Set(needs.filter(r => r.path).map(r => same(r.path)));
  const ordinary = open.filter(r => !r.mistake && !paths.has(same(r.path ?? r.hover)));
  const rows = [...open.filter(r => r.mistake), ...needs, ...ordinary];
  const titles = new Set(), duplicates = new Set();
  for (const row of rows) {
    const title = row.title?.toLowerCase();
    if (titles.has(title)) duplicates.add(title);
    titles.add(title);
  }
  for (const r of rows) {
    if (!r.place && r.title && duplicates.has(r.title.toLowerCase())) {
      r.place = r.path?.split(/[\\/]/).at(-2);
    }
  }
  return {needs, ordinary, rows};
}
