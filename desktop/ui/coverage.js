// The main window and tray use the same counts. Saved copies can also include
// missing files, so storage is never used as a proxy for live coverage.
export function coverage(c, paused = false) {
  if (!c) return {text: "", label: "", limited: false};
  if (c.index_unavailable) return {text: "Can’t open the saved list. In Settings, stop watching to delete local copies, then choose the folder again.",
    label: "Interrupted", limited: true};
  if (paused) return {text: "Checking paused. Resume in Settings.", label: "Paused", limited: true};
  if (c.scanning) {
    const text = c.progress ? "Preparing " + c.progress[0] + " of " + c.progress[1] + " workbooks…" : "Finding workbooks…";
    return {text, label: "Setting up", limited: false};
  }
  if (c.offline) return {text: "Folder unavailable. Reconnect it or check access. Attestory will retry automatically.",
    label: "Interrupted", limited: true};
  const limited = !!(c.gaps || c.unavailable);
  const text = [c.covered + (c.covered === 1 ? " workbook watched" : " workbooks watched")];
  if (c.pending) text.push(c.pending + " awaiting a version choice");
  if (c.unavailable) text.push(c.unavailable + " unavailable");
  if (c.gaps) text.push("Some checks couldn’t finish");
  if (!c.covered && !c.pending && !limited) text.push("Waiting for .xlsx or .xlsm files");
  return {text: text.join(" · "), label: c.needs ? "Needs a look" : limited ? "Monitoring limited" : "Monitoring", limited};
}

export function progress(bar, c, paused) {
  bar.hidden = !c?.scanning || paused;
  if (!c?.progress?.[1]) bar.removeAttribute("value");
  else { bar.max = c.progress[1]; bar.value = c.progress[0]; }
}
