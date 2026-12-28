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
  if (c.offline) return {text: "We can’t reach this folder. We’ll keep trying.",
    label: "Interrupted", limited: true};
  const limited = !!(c.gaps || c.unavailable);
  const text = ["Watching " + c.covered + (c.covered === 1 ? " spreadsheet" : " spreadsheets")];
  if (c.pending) text.push(c.pending + (c.pending === 1 ? " new file to review" : " new files to review"));
  // The list's words: "38 spreadsheets are only online".
  const some = (n, one, many) => n + (n === 1 ? " spreadsheet " + one : " spreadsheets " + many);
  if (c.online) text.push(some(c.online, "is only online", "are only online"));
  if (c.protected) text.push(some(c.protected, "is password-protected", "are password-protected"));
  if (c.unavailable) text.push(some(c.unavailable, "couldn’t be read", "couldn’t be read"));
  if (c.gaps) text.push("Some checks couldn’t finish");
  if (!c.covered && !c.pending && !limited) text.push("Waiting for .xlsx or .xlsm files");
  return {text: text.join(" · "), label: c.needs ? "Needs a look" : limited ? "Some files couldn’t be checked" : "Watching", limited};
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
