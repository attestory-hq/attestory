// The pieces every screen is made of: rows on one background, thin lines
// between them, an outlined review indicator in lists, and text actions.
// Everything from a spreadsheet is set with textContent, never as HTML.
import {age, nextCheck} from "./freshness.js";
import {count, referenceEdits} from "./words.js";

export function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

// The list icon is a navigation cue. Inside a review the evidence leads.
export function tile() {
  const node = el("span", "review-indicator");
  node.setAttribute("role", "img");
  node.setAttribute("aria-label", "Possible mistake");
  return node;
}

// Keep Excel's copyable Sheet!A1 notation while making the cell stand out.
export function addressLabel(address, tag = "small", separator = "!") {
  const at = address.lastIndexOf(separator);
  const line = el(tag, "address");
  if (at <= 0) line.textContent = address;
  else {
    line.append(el("span", "sheet", address.slice(0, at) + separator),
      el("span", "coordinate", address.slice(at + separator.length)));
  }
  return line;
}

// The exact location stays visible even when a readable label is available.
export function cellLabel(item, className = "name") {
  const node = el("b", className);
  if (!item.name && item.location) node.append(addressLabel(item.location, "span"));
  if (item.name) {
    node.append(el("span", "cell-title", item.name));
    const where = item.locations?.join(", ") ?? item.location;
    // The full name on hover: a long label is cut on screen.
    node.title = (item.full ?? item.name) + " (" + where + ")";
    const last = item.locations?.at(-1);
    const address = last && item.locations.length > 1
      ? item.locations[0] + ":" + last.slice(last.lastIndexOf("!") + 1) : item.location;
    node.append(addressLabel(address));
  }
  return node;
}

// A row that opens something: the whole row is one button.
// `place`: the subfolder, under the name, as in the first look's rows.
export function showTime(copy, {checked, monitoring = true}, label) {
  if (!(checked > 0)) return;
  const line = el("small", "muted", label ?? (monitoring ? "Checked " : "Last checked "));
  const time = el("time", "", age(checked));
  time.dataset.ms = String(checked);
  time.title = new Date(checked).toLocaleString();
  line.append(time);
  copy.append(line);
}

export function linkRow({title, checked, monitoring, sentence = null, mistake = false, quiet = false, hover = null, place = "", onClick}) {
  const row = el("button", "row" + (quiet ? " quiet" : ""));
  row.type = "button";
  if (mistake) row.append(tile());
  const copy = el("span", "copy");
  const name = el("b", "", title);
  if (hover) name.title = hover;
  copy.append(name);
  if (place) copy.append(el("small", "muted", place));
  if (sentence) copy.append(el("small", "", sentence));
  showTime(copy, {checked, monitoring});
  const chevron = el("span", "chevron", "›");
  chevron.setAttribute("aria-hidden", "true");
  row.append(copy, chevron);
  row.onclick = onClick;
  return row;
}

// At most five rows of a kind, then "8 more".
export function capped(items, render, open = false, onMore = () => {}) {
  if (open || items.length <= 5) return items.map(render);
  const more = el("button", "row quiet", count(items.length - 5, "more", "more"));
  more.type = "button";
  more.onclick = onMore;
  return [...items.slice(0, 5).map(render), more];
}

export function textButton(label, onClick, className = "plain") {
  const node = el("button", className, label);
  node.type = "button";
  node.onclick = onClick;
  return node;
}

// A folder scan is not a successful check of the workbooks inside it.
export function freshness(node, c, open, paused, findings = false) {
  const folder = !c?.offline && !c?.index_unavailable && !c?.scanning;
  const scan = folder && c?.checked;
  const checked = folder && c?.latest_check_ms;
  // One clock: the latest check, in the folder or of a spreadsheet open in
  // Excel. A pending save has its own deadline, never a completed check time.
  if (folder && !paused && c?.settling && !c.awaiting_comparison && c.next_check_ms) {
    const countdown = el("span", "", nextCheck(c.next_check_ms));
    countdown.dataset.due = String(c.next_check_ms);
    node.replaceChildren(countdown);
    node.hidden = false;
    return;
  }
  const latest = Math.max(checked || 0, ...open.map(r => r.checked || 0));
  // Out of reach, reading the folder or without its saved list: no time
  // at all, not even Excel's, which would read as the folder's.
  node.hidden = paused || (!!c && !folder) || !!c?.awaiting_comparison || findings ||
    open.some(r => r.mistake) || !(latest || scan);
  if (node.hidden) return;
  node.replaceChildren();
  showTime(node, {checked: latest || scan}, latest ? "Last checked " : "Folder scanned ");
}

// Only the comparison model can supply a before value. Never infer one
// from a current finding, a cached result or an explanation.
export function findingEvidence(m) {
  const line = el("small", "edit");
  if (m.savedError && ["error_shown", "new_error", "spill_blocked"].includes(m.kind)) {
    line.append(el("mark", "", m.savedError));
    return line;
  }
  if (!m.edit || m.edit[0] === m.edit[1] || m.kind === "missing_sheet") return null;
  const [before, after] = m.edit;
  line.title = m.editHover;
  const parts = referenceEdits(before, after);
  if (parts) {
    parts.forEach((tokens, side) => {
      if (side) line.append(el("span", "", " → "));
      for (const {text, changed} of tokens) {
        if (text) line.append(el(changed && side ? "mark" : "span", changed && !side ? "previous" : "", text));
      }
    });
  } else if (!after.startsWith("=")) {
    line.append(el("span", "previous", before), el("span", "", " → "), el("mark", "", after));
  } else {
    line.textContent = before + " → " + after;
  }
  return line;
}
