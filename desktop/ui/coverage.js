// The main window and tray use the same counts. Saved copies can also include
// missing files, so storage is never used as a proxy for live coverage.
export function coverage(c, paused = false) {
  if (!c) return {text: "", label: "", limited: false};
  if (c.index_unavailable) return {text: "We can’t open the saved list. In Settings, stop watching to delete the saved copies, then choose the folder again.",
    label: "Interrupted", limited: true};
  if (paused) return {text: "Checking paused. Resume in Settings.", label: "Paused", limited: true};
  if (c.scanning) return {text: checkingLine(c), label: "Setting up", limited: false};
  if (c.offline) return {text: unreachable(c), label: "Interrupted", limited: true};
  const limited = !!(c.gaps || c.unavailable);
  const text = noCoverage(c) ? [] : ["Watching " + c.covered + (c.covered === 1 ? " spreadsheet" : " spreadsheets")];
  if (c.pending) text.push(c.pending + (c.pending === 1 ? " new file to review" : " new files to review"));
  // The list's words: "38 spreadsheets are only online".
  const some = (n, one, many) => n + (n === 1 ? " spreadsheet " + one : " spreadsheets " + many);
  if (c.online) text.push(some(c.online, "is only online", "are only online"));
  if (c.protected) text.push(some(c.protected, "is password-protected", "are password-protected"));
  if (c.large) text.push(some(c.large, "is too large to check", "are too large to check"));
  if (c.unwatched || c.full) text.push(some((c.unwatched ?? 0) + (c.full ?? 0), "isn’t watched", "aren’t watched"));
  if (c.unavailable) text.push(some(c.unavailable, "couldn’t be read", "couldn’t be read"));
  if (c.gaps) text.push("Some checks couldn’t finish");
  if (!c.covered && !c.pending && !limited && !c.total) text.push("Waiting for .xlsx or .xlsm files");
  return {text: text.join(" · "), label: noCoverage(c) ? "Waiting" : c.needs ? "Needs a look" : limited ? "Some files couldn’t be checked" : "Watching", limited};
}

// The folder by name, and what to do if it was moved: "Change" is the
// button next to the folder in Settings.
// Under the heading "Can’t reach Clients", only what to do: the heading
// already says it.
const whatToDo = "If you moved or renamed it, choose it again with Change folder in Settings. We’ll keep trying.";
const unreachable = c => "We can’t reach " + (c.name || "this folder") + ". " + whatToDo;

const spreadsheets = n => n + (n === 1 ? " spreadsheet" : " spreadsheets");

// How many spreadsheets the first look checks while it runs, 0 while the
// folder is still being read and the number isn't known; else null. Also
// right after a restart: until then, "You’re up to date" wouldn't be true.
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
export function batchChecking(c) {
  return !!(c?.awaiting_comparison && c.changed > 5 && !c.first && !c.offline && !c.index_unavailable && !c.scanning);
}

export const currentHeading = "You’re up to date";
export function folderHeading(c, {checked = false, mistakes = 0, paused = false, partial = false, busy = false, waiting = false, disconnected = false, unavailable = false, closed = false, discovering = false} = {}) {
  if (!paused && batchChecking(c)) return "Checking saved spreadsheets…";
  if (mistakes) return spreadsheets(mistakes) + " to check";
  if (paused) return "Checking paused";
  if (closed) return "Review a closed spreadsheet";
  const n = checking(c);
  if (n) return "Checking " + spreadsheets(n);
  if (n === 0) return "Checking spreadsheets…";
  if (c?.index_unavailable) return "Some checks couldn’t finish";
  if (c?.offline) return "Can’t reach " + c.name;
  if (partial || c?.gaps || c?.unavailable || c?.stopped) return "Some checks couldn’t finish";
  if (c?.awaiting_comparison) return spreadsheets(c.awaiting_comparison) + " waiting to be checked";
  if (disconnected) return "Waiting for Excel";
  if (waiting && !busy) return "Waiting for a save";
  if (busy) return "Checking spreadsheets…";
  if (discovering) return "Looking for open spreadsheets…";
  if (unavailable) return "Some spreadsheets couldn’t be checked";
  if (c?.pending) return spreadsheets(c.pending) + " to review";
  if (noCoverage(c)) return "No spreadsheets checked in this folder";
  if (c?.covered === 0 && c.total === 0) return "Waiting for spreadsheets";
  if (c?.covered > 0 && exclusions(c)) return "Watching " + spreadsheets(c.covered);
  if (c?.settling) return c.settling_count ? spreadsheets(c.settling_count) + " saved" : "Checking saved spreadsheets soon";
  if (c?.missing) return "Some spreadsheets are missing";
  return c?.covered || checked ? currentHeading : "Ready to check your next save";
}

// A spreadsheet open in Excel whose check failed or stopped halfway. One
// not saved yet, or not .xlsx or .xlsm, isn't a failed check.
export const openFailed = w => ["INCOMPLETE", "ERROR"].includes(w?.last?.outcome);

export function noCoverage(c) {
  return c?.covered === 0 && c.total > 0 && !c.scanning && !c.first && !c.offline && !c.index_unavailable;
}

// A spreadsheet open in Excel with no check yet.
export const waitingLine = paused => paused ? "Not checked while paused." : "Save it to check it.";

export function exclusions(c) {
  return (c.online || 0) + (c.protected || 0) + (c.large || 0) + (c.unwatched || 0) + (c.full || 0);
}

// Whether the line under the heading gives the reasons files weren't checked:
// only when nothing else needs saying. The list then names just the files.
export function leadSaysWhy(c, paused = false, mistakes = 0) {
  return !!c && !paused && !c.index_unavailable && !c.scanning && !c.offline && !noCoverage(c) && !c.first &&
    !!(c.covered || c.total) && exclusions(c) + (c.unavailable || 0) > 0 && !c.pending && !mistakes && !c.awaiting_comparison;
}

// The line under it: how many are left, else what is watched.
export function folderLead(c, paused = false, mistakes = 0) {
  if (!c) return "";
  if (paused) return "";
  if (c.index_unavailable || c.scanning) return coverage(c).text;
  if (c.offline) return whatToDo;
  if (noCoverage(c)) {
    if (c.online === c.total) return c.online === 1 ? "The spreadsheet is only online." : "All " + c.online + " spreadsheets are only online.";
    if (c.pending === c.total) return "Choose earlier versions to compare in " + c.name + ".";
    return coverage(c).text;
  }
  // The same line with or without a possible mistake in the heading.
  if (batchChecking(c)) return c.awaiting_comparison + " left to check" +
    (mistakes ? " · " + mistakes + " to review so far" : "");
  if (c.first) return checkingLine(c);
  if (!c.covered && c.total === 0 && !mistakes) return "Add .xlsx or .xlsm files to " + c.name + ".";
  // Every reason, once: the list below names the files, not the reasons again.
  const unread = c.unavailable || 0;
  if (leadSaysWhy(c, paused, mistakes)) {
    const n = exclusions(c) + unread;
    const files = spreadsheets(n) + (n === 1 ? " is " : " are ");
    if (c.online === n) return files + "only online.";
    if (c.protected === n) return files + "password-protected.";
    if (c.large === n) return files + "too large to check.";
    if ((c.unwatched || 0) + (c.full || 0) === n) return files + "over Attestory’s limits.";
    if (unread === n) return spreadsheets(n) + " couldn’t be read.";
    // A mix: why, in the list's words, without repeating its row.
    const why = [c.online && "only online", c.protected && "password-protected", c.large && "too large",
      (c.unwatched || c.full) && "over Attestory’s limits", unread && "couldn’t be read"].filter(Boolean);
    return spreadsheets(n) + (n === 1 ? " wasn’t" : " weren’t") + " checked: " + why.join(", ") + ".";
  }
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

// The scan, from the first file read to the last check, as one line that
// counts up: "Reading the folder · 56 of 136", then "44 of 134 checked ·
// about 2 min left". The window, the tray and setup all say it this way.
export function checkingLine(c) {
  if (c?.scanning) return c.progress?.[1] ? "Reading the folder · " + c.progress[0] + " of " + c.progress[1] : "Finding spreadsheets…";
  const f = c?.first;
  if (!f) return "";
  const done = f.left ? (f.total - f.left) + " of " + f.total + " checked" : "Comparing earlier versions";
  return [done, timeLeft(f.eta_ms)].filter(Boolean).join(" · ");
}

// Rust estimates from the pace of the latest checks; rounded, never exact.
export function timeLeft(ms) {
  if (!(ms > 0)) return "";
  if (ms < 60000) return "less than a minute left";
  const minutes = Math.round(ms / 60000);
  return minutes < 90 ? "about " + minutes + " min left" : "about " + Math.round(minutes / 60) + " h left";
}

// One bar for the whole scan: moving while the folder is read and while
// earlier versions are compared, then filling as each spreadsheet is checked.
export function progress(bar, c, paused) {
  bar.hidden = paused || !c || c.offline || c.index_unavailable || !(c.scanning || c.first);
  const f = !c?.scanning && c?.first;
  if (!f?.left || !f.total) bar.removeAttribute("value");
  else { bar.max = f.total; bar.value = f.total - f.left; }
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
  // Keep the reason for an incomplete check in the tray's visible rows.
  const priority = r => r.incomplete || r.unavailable || r.closed ? 0 : r.checking ? 1 : 2;
  ordinary.sort((a, b) => priority(a) - priority(b));
  const rows = [...open.filter(r => r.mistake), ...needs, ...ordinary];
  // Compare suffixes within each name group, including the parent
  // folders above identically named directories (North/Reports, etc.).
  const groups = new Map();
  for (const row of rows) {
    if (!row.title || !row.path) continue;
    const key = row.title.toLowerCase();
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    const parents = group.map(r => r.path.split(/[\\/]/).filter(Boolean).slice(0, -1));
    const counts = new Map();
    for (const parts of parents) {
      let suffix = "";
      for (let i = parts.length - 1; i >= 0; i--) {
        suffix = parts[i].toLowerCase() + "/" + suffix;
        counts.set(suffix, (counts.get(suffix) ?? 0) + 1);
      }
    }
    group.forEach((r, index) => {
      const parts = parents[index];
      for (let i = parts.length - 1; i >= 0; i--) {
        const place = parts.slice(i).join("/");
        if (counts.get(place.toLowerCase() + "/") === 1) {
          r.place = place;
          return;
        }
      }
      r.place = r.path;
    });
  }
  return {needs, ordinary, rows};
}
