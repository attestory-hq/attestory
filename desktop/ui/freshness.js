import {fileTitle} from "./words.js";
import {openFailed, waitingLine} from "./coverage.js";
export function age(ms, now = Date.now()) {
  const seconds = Math.max(0, Math.floor((now - ms) / 1000));
  if (seconds < 2) return "just now";
  if (seconds < 60) return seconds + "s ago";
  if (seconds < 3600) return Math.floor(seconds / 60) + " min ago";
  if (seconds < 86400) return Math.floor(seconds / 3600) + " h ago";
  return new Date(ms).toLocaleDateString();
}

export function timestamp(last, monitoring) {
  if (!Number.isFinite(last?.checked_ms)) return "";
  const label = last.outcome === "ERROR" ? "Failed" :
    last.outcome === "INCOMPLETE" ? "Limited check" :
    monitoring ? "Checked" : "Last checked";
  const ms = last.checked_ms;
  return label + ' <time data-ms="' + ms + '" title="' + new Date(ms).toLocaleString() + '">' + age(ms) + '</time>';
}

// Keep keyboard focus and scrolling intact. Never fetch status for a clock tick.
export function nextCheck(due, now = Date.now()) {
  const seconds = Math.ceil((due - now) / 1000);
  if (seconds <= 0) return "Waiting for the next check…";
  return "Checking automatically in " + seconds + (seconds === 1 ? " second" : " seconds");
}

export function startClock() {
  function tick() {
    if (document.hidden) return;
    for (const node of document.querySelectorAll("[data-due]")) {
      const value = nextCheck(Number(node.dataset.due));
      if (node.textContent !== value) node.textContent = value;
    }
    for (const time of document.querySelectorAll("time[data-ms]")) {
      const value = age(Number(time.dataset.ms));
      if (time.textContent !== value) time.textContent = value;
    }
  }
  document.addEventListener("visibilitychange", tick);
  setInterval(tick, 1000);
}

export function savePhase(w) {
  if (w.settling) return "Save detected · Checking shortly…";
  return w.checking ? "Checking latest save…" : "";
}

export function canCheck(w, monitoring) {
  return monitoring && !w.unavailable && !w.checking && (w.settling || !!w.last);
}

// Keep the same order while Excel switches focus or checks complete.
export function stableRows(list, previous) {
  const rank = new Map(previous.map((path, i) => [path, i]));
  list.sort((a, b) => (rank.get(a.path) ?? previous.length) - (rank.get(b.path) ?? previous.length));
  return list.map(w => w.path);
}

export function resultLabel(last) {
  if (!last) return "Waiting for first check";
  if (last.outcome === "ERROR") return last.headline || "Check failed";
  if (last.outcome === "INCOMPLETE") return "Not fully checked";
  if (last.headline === "No formulas to check") return last.headline;
  if (/^\d+ inputs? changed$/.test(last.headline)) return last.headline;
  if (last.headline === "Broken reference detected") return last.headline;
  if (last.headline?.endsWith(" resolved") || last.headline?.endsWith(" still open")) return last.headline;
  if (last.issues || last.outcome === "FAIL") {
    if (last.headline?.includes("new issue")) return last.headline;
    return last.summary || "Needs review";
  }
  return "";
}

// Both windows use the same saved version, including during a new save.
export function openRows(status, phases = new Map()) {
  const monitoring = !status.paused && !status.excel_message;
  const notices = status.notices ?? [];
  const reopened = new Map(notices.filter(n => n.reveal).map(n => [n.reveal, n]));
  const rows = status.workbooks.map(w => {
    const prior = reopened.get(w.id);
    const warning = w.last?.previous_warning || (prior?.outcome === "FAIL" && prior.message) ||
      (w.unavailable && w.last?.outcome === "FAIL" && w.last.headline);
    reopened.delete(w.id);
    if (warning && !w.last && !w.unavailable) {
      const progress = monitoring ? "Checking the latest version…" : "Last check";
      return {id: w.id, path: w.path, title: fileTitle(w.name), place: w.subfolder,
        sentence: progress + " · " + warning, mistake: true, checking: monitoring,
        monitoring, folderNeeds: w.folder_needs, firstNeeds: w.first_needs};
    }
    const phase = w.settling ? savePhase(w) : phases.get(w.path) || savePhase(w);
    const last = !phase && !w.unavailable && w.last;
    const waiting = w.unavailable === "Waiting for first save" || (!w.unavailable && !phase && !last);
    const stopped = !phase && warning && (w.unavailable || openFailed(w));
    return {
      id: w.id || w.path, title: fileTitle(w.name), hover: w.path, path: w.path, place: w.subfolder,
      sentence: stopped ? (w.unavailable || last.headline || "Not fully checked") + " · Last check found: " + warning
        : w.unavailable || phase || last?.headline || (status.excel_message ? "Waiting for Excel" : waitingLine(status.paused)),
      active: w.label?.startsWith("Active in ") ?? false,
      healthy: last?.outcome === "PASS" && !last.issues && !w.unavailable && !warning && !w.checking && !w.settling,
      mistake: last?.outcome === "FAIL", folderNeeds: w.folder_needs, firstNeeds: w.first_needs,
      // Excel has checked it: its row speaks for a file the first look found.
      result: !!w.last,
      unavailable: !!w.unavailable && !waiting, incomplete: !!last && openFailed(w), checking: !!phase, waiting,
      checked: last && !openFailed(w) ? last.checked_ms : null,
      monitoring, report: !!last?.report, canCheck: canCheck(w, monitoring) && !phases.has(w.path),
    };
  });
  // Closed notices carry no report or workbook bytes. Never treat a
  // stopped final check as a clean result after Excel releases the file.
  for (const n of notices) {
    if (n.reveal && !reopened.has(n.reveal)) continue;
    rows.push({title: fileTitle(n.name) + " (closed)", sentence: n.message, place: n.place, closed: true,
      id: n.reveal || n.name, reveal: n.reveal, mistake: n.outcome === "FAIL",
      incomplete: n.outcome === "INCOMPLETE"});
  }
  return rows;
}
