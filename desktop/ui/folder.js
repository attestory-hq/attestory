import {relayInflate} from "./inflate.js";
import {compareFolder, lintFolder} from "./folder-report.js";
import {currentHeading, leadSaysWhy, reviewRows, coverage, batchChecking, folderHeading, folderLead, onlineOnly, progress, savedCopies} from "./coverage.js";
import {findingEvidence, freshness, showTime, capped, addressLabel, cellLabel, el, linkRow, textButton, tile} from "./screens.js";
import {count as plural, fileTitle} from "./words.js";
import {changeCount, relatedFindings, where} from "./changes.js";
// Only Rust knows paths. Keep the job that produced a displayed receipt,
// even when a subsequent scan has already discovered another save.
const $ = id => document.getElementById(id);
function element(tag, text, style = "") {
  const node = document.createElement(tag);
  node.className = style;
  node.textContent = text;
  return node;
}

export function createFolder(invoke, listen, back, notify) {
  // Nodes that move between the list and their place: keep them by reference.
  const kept = new Map(["folder-all", "folder-online", "folder-retry", "folder-confirm", "folder-confirm-text",
    "folder-accept", "folder-keep"].map(id => [id, document.getElementById(id)]));
  const $ = id => kept.get(id) ?? document.getElementById(id);
  let task, review, reviewedSummary, stale, revision = 0;
  const receipt = $("folder-report").attachShadow({mode: "open"});
  const action = (action, args = {}) => invoke("folder_action", {action, ...args});
  function interrupt() {
    if (!task) return;
    // An interrupted first-scan check runs again later.
    if (task.first) tried.delete(task.first);
    task.worker?.terminate();
    task.cancel?.();
    task = null;
    if (review && $("folder-seen").disabled) {
      $("folder-progress").textContent = "Checking Excel first. Reopen this comparison in a moment.";
    }
  }
  function clearReport() {
    reviewedSummary = null;
    file = null;
    receipt.replaceChildren();
    $("folder-report").hidden = true;
    $("open-report").hidden = true;
    $("open-report").replaceChildren();
    $("folder-shown").textContent = "";
    $("folder-full").setAttribute("aria-expanded", "false");
    $("folder-items").replaceChildren();
    $("folder-full").hidden = true;
    $("folder-seen").hidden = $("folder-seen").disabled = true;
    $("folder-confirm").hidden = $("folder-latest").hidden = true;
    $("folder-latest").onclick = null;
  }
  function close() {
    if (task?.show) interrupt();
    review = null;
    $("folder-details").hidden = true;
    $("folder-back").hidden = true;
    $("settings").hidden = false;
    clearReport();
    $("folder-name").textContent = "";
  }
  // Run one job in a worker, or in the window where WebKit has no module
  // workers. The only copies of the bytes are transferred.
  function work(run, message, transfer, fallback) {
    try { run.worker = new Worker("./folder-worker.js", {type: "module"}); }
    catch { run.worker = null; }
    const worker = run.worker;
    if (!worker) return fallback();
    return new Promise((resolve, reject) => {
      let ready = false;
      run.cancel = () => resolve(null);
      run.timer = setTimeout(() => reject(Error("Comparison timed out.")), 120000);
      worker.onmessage = ({data}) => {
        if (task !== run) return;
        if (data.ready) {
          ready = true;
          worker.postMessage(message, transfer);
        } else if (data.inflate) {
          relayInflate(worker, data.inflate, invoke);
        } else if (data.error) reject(Error(data.error));
        else resolve(data);
      };
      worker.onerror = () => {
        if (ready) reject(Error("Comparison unavailable."));
        else resolve(fallback());
      };
    });
  }
  // A save of a watched file against its saved copy (job), or for the first
  // scan's summary two starting copies (pair), which only reads Attestory's
  // own copies and never offers "Mark as reviewed".
  async function compare(job, show, pair = null) {
    const run = task = {show, started: Date.now()};
    try {
      const bytes = async prior => new Uint8Array(pair
        ? await invoke("folder_copy", {token: prior ? pair.older : pair.newer})
        : await invoke("folder_bytes", {job, prior}));
      const original = await bytes(true);
      if (task !== run) return;
      const edited = await bytes(false);
      if (task !== run) return;
      const result = await work(run, {original, edited, show}, [original.buffer, edited.buffer],
        () => compareFolder(original, edited, show));
      if (task !== run) return;
      if (show) {
        // "Details": the full report as it is today, every finding included.
        receipt.innerHTML = '<link rel="stylesheet" href="vendor/receipt.css">' + result.html;
        $("folder-full").hidden = false;
        file = {source: "folder", screen: result.screen, pair, othersOpen: false, allChanges: false, paired: !pair && paired};
        if (!pair) {
          reviewedSummary = result.summary;
          await action("preview", {job, summary: reviewedSummary});
          if (task !== run) return;
        }
        drawFile();
      } else if (pair) {
        await action("first-compared", {token: pair.newer, earlier: pair.older, text: result.summary.text ?? ""});
      } else {
        await action("finish", {job, summary: result.summary});
      }
    } catch (e) {
      if (task !== run) return;
      if (show) {
        $("folder-progress").textContent = String(e);
        $("file-progress").hidden = true;
      }
      // Without a text: the comparison failed.
      else if (pair) await action("first-compared", {token: pair.newer, earlier: pair.older}).catch(() => {});
      else await action("failed", {job}).catch(() => {});
    } finally {
      clearTimeout(run.timer);
      run.worker?.terminate();
      if (task === run) {
        if (pair && !show) rest(run.started);
        task = null;
        refresh();
      }
    }
  }
  // The first look runs gently, so a laptop stays quiet: after each of its
  // checks it rests twice as long as the check took, about a third of one
  // processor core. It may take longer. A changed file never waits.
  let restUntil = 0, restTimer = null;
  function rest(started) {
    const took = Date.now() - started;
    restUntil = Date.now() + Math.min(30000, Math.max(250, 2 * took));
  }
  // The first scan's check of one starting copy. The result is only
  // recorded: it never alerts.
  async function lintCopy(token) {
    const run = task = {show: false, started: Date.now()};
    let found = {complete: false, blocking: 0, text: ""};
    try {
      const edited = new Uint8Array(await invoke("folder_copy", {token}));
      if (task !== run) return;
      const result = await work(run, {lint: true, edited}, [edited.buffer], async () => ({found: await lintFolder(edited)}));
      if (task !== run) return;
      if (result?.found) found = result.found;
    } catch {
      if (task !== run) return;
    } finally {
      clearTimeout(run.timer);
      run.worker?.terminate();
    }
    try { if (task === run) await action("first-found", {token, found}); }
    catch {}
    finally {
      if (task === run) {
        rest(run.started);
        task = null;
        refresh();
      }
    }
  }
  // A spreadsheet's screen: each possible mistake, what it was and what it
  // is now, with "Show in Excel" as quiet text, then
  // every other change in one line. Only a file without a possible mistake
  // offers "Mark as reviewed"; accepting one with a possible mistake asks
  // once, in the same place.
  let file = null, canShow = true, appName = "Excel";
  // "Show in Excel": only the file's ID, the sheet and the cell go to Rust,
  // which holds the path. Its answer is one line, or nothing when the cell
  // is selected.
  async function showCell(item, target = null, line = $("folder-shown")) {
    const location = item.location;
    const at = location.lastIndexOf("!");
    const where = {sheet: location.slice(0, at), cell: location.slice(at + 1)};
    target ??= file.source === "open" ? {source: "open", id: file.id, hash: null}
      : file.pair ? {source: "folder", id: file.pair.newer.split(".")[0], hash: file.pair.newer.split(".")[1] ?? null}
      : {source: "folder", id: review.id, hash: review.hash};
    line.textContent = "Opening in " + appName + "…";
    try {
      line.textContent = await invoke("show_cell", {...target, ...where});
    } catch (e) {
      line.textContent = String(e);
    }
  }
  function copyFormula(button, formula) {
    navigator.clipboard?.writeText(formula).then(() => { button.textContent = "Old formula copied"; },
      () => { $("folder-shown").textContent = "Couldn’t copy the old formula."; });
  }
  // One change: its name on at least half of the row, its old and new value
  // on the rest, each at most two lines. The full text is on hover.
  function changeRow(change) {
    const row = el("button", "row change");
    row.type = "button";
    row.dataset.reviewKey = JSON.stringify(["change", change.location]);
    row.append(cellLabel(change));
    const shown = el("span", "value");
    if (change.phrase) shown.append(el("span", "was", change.phrase));
    else shown.append(el("span", "was", change.before + " → "), change.after);
    if (change.hover) shown.title = change.hover;
    row.append(shown);
    if (canShow && where(change.location)) row.onclick = () => showCell(change);
    else row.disabled = true;
    return row;
  }
  function drawFile() {
    if (!file) return;
    const {screen, pair} = file;
    const {mistakes, changes, complete} = screen;
    // A file open in Excel: each possible mistake on its own, as before. A
    // folder file: the whole version, asked once.
    const open = file.source === "open";
    const items = [];
    // Changes counted by cell: "Volume growth, 4 years" is 4 changes, and
    // "12 text changes" 12. Unfolded, the screen shows each of them.
    const edits = changeCount(changes);
    const hiddenNote = m => m.hiddenSheet ? " · on a hidden sheet" : "";
    const mistakeRow = m => {
      const row = el("div", "row mistake");
      const copy = el("div", "copy");
      row.dataset.reviewKey = JSON.stringify([m.location, m.kind, m.sentence]);
      copy.append(cellLabel(m));
      const explanation = el("small");
      if (m.missingSheet) {
        explanation.append(el("span", "", "This formula refers to a missing sheet called "),
          el("strong", "", m.missingSheet), el("span", "", hiddenNote(m)));
      } else if (m.savedError && ["error_shown", "new_error", "spill_blocked"].includes(m.kind)) {
        const reason = m.savedError === "#DIV/0!" ? "Excel saved a division-by-zero error here."
          : m.savedError === "#REF!" ? "Excel saved a broken reference here."
          : m.kind === "spill_blocked" ? "A dynamic array is blocked." : "Excel saved an error here.";
        explanation.textContent = reason + hiddenNote(m);
      } else {
        explanation.textContent = m.sentence + hiddenNote(m);
      }
      copy.append(explanation);
      const evidence = findingEvidence(m);
      if (evidence) copy.append(evidence);
      const actions = el("div", "actions");
      if (canShow && where(m.location)) actions.append(textButton("Show in " + appName, () => showCell(m)));
      if (m.oldFormula) {
        const copyButton = textButton("Copy old formula", () => copyFormula(copyButton, m.oldFormula));
        actions.append(copyButton);
      }
      if (open) actions.append(textButton("It’s intentional", () => file.onIntentional(m.signature)));
      copy.append(actions);
      row.append(copy);
      return row;
    };
    const pageSize = 10;
    const navigate = (group, page) => {
      file.group = group.key;
      file.page = page;
      drawFile();
      $("folder-items").querySelector?.('[aria-expanded="true"].family')?.focus();
    };
    for (const group of relatedFindings(mistakes)) {
      if (!group.ranges.length) {
        items.push(...group.items.map(mistakeRow));
        continue;
      }
      const expanded = file.group === group.key && file.page >= 0;
      const n = group.items.length;
      const start = Math.min(file.page || 0, Math.floor((n - 1) / pageSize)) * pageSize;
      const range = group.ranges.length <= 3 ? group.ranges.join(", ") : group.ranges.length + " ranges";
      const row = el("div", "row mistake");
      const copy = el("div", "copy");
      row.dataset.reviewKey = group.key;
      copy.append(addressLabel(group.sheet + " · " + range, "b", " · "),
        el("small", "", group.sentence + " · " + n + " cells" + hiddenNote(group.items[0])));
      const actions = el("div", "actions");
      if (canShow) actions.append(textButton("Show in " + appName, () => showCell(group.items[0])));
      const label = n <= pageSize ? "Show all " + n : "Review cells";
      const toggle = textButton(expanded ? "Hide" : label, () => navigate(group, expanded ? -1 : 0), "plain family");
      toggle.setAttribute("aria-expanded", String(expanded));
      actions.append(toggle);
      copy.append(actions);
      row.append(copy);
      items.push(row);
      if (!expanded) continue;
      if (n <= pageSize) {
        items.push(...group.items.map(mistakeRow));
        continue;
      }
      const end = Math.min(start + pageSize, n);
      const nav = el("div", "row actions");
      nav.append(el("span", "", (start + 1) + "–" + end + " of " + n));
      if (n > pageSize * 2) {
        const jump = el("select");
        jump.setAttribute("aria-label", "Jump to cells on " + group.sheet);
        const address = i => group.items[i].location.slice(group.sheet.length + 1);
        for (let i = 0; i < n; i += pageSize) {
          const last = Math.min(i + pageSize, n) - 1;
          const option = el("option", "", address(i) + (last > i ? " … " + address(last) : ""));
          option.value = String(i / pageSize);
          option.selected = i === start;
          jump.append(option);
        }
        jump.onchange = () => navigate(group, Number(jump.value));
        nav.append(jump);
      }
      if (start) nav.append(textButton("Previous", () => navigate(group, start / pageSize - 1)));
      if (end < n) nav.append(textButton("Next", () => navigate(group, start / pageSize + 1)));
      items.push(nav, ...group.items.slice(start, end).map(mistakeRow));
    }
    // At most five rows, then "8 more"; text and labels last, in one row.
    const list = () => {
      const rows = capped(changes.filter(c => !c.rows), changeRow, file.allChanges, () => { file.allChanges = true; drawFile(); });
      for (const fold of changes.filter(c => c.rows)) {
        const toggle = linkRow({title: fold.name, quiet: true, onClick: () => { file.textOpen = !file.textOpen; drawFile(); }});
        toggle.setAttribute("aria-expanded", String(!!file.textOpen));
        rows.push(toggle);
        if (file.textOpen) rows.push(...capped(fold.rows, changeRow, file.allText, () => { file.allText = true; drawFile(); }));
      }
      return rows;
    };
    if (mistakes.length && changes.length) {
      items.push(linkRow({title: plural(edits, "other change", "other changes"), quiet: true,
        onClick: () => { file.othersOpen = !file.othersOpen; drawFile(); }}));
      if (file.othersOpen) items.push(...list());
    } else items.push(...list());
    // Compared with an earlier file the person chose: undo it here.
    if (!open && !pair && file.paired) {
      const undo = el("div", "row actions");
      undo.append(textButton("Not the same file", () => refresh("unpair", {job: review})));
      items.push(undo);
    }
    $("folder-items").replaceChildren(...items);
    $("file-progress").hidden = true;
    const lead = screen.allResolved ? "All issues resolved." : mistakes.length ? plural(mistakes.length, "possible mistake", "possible mistakes") + "."
      : changes.length ? plural(edits, "change", "changes") + (canShow ? (changes.length === 1 ? ". Click it" : ". Click one") + " to see it in " + appName + "." : ".")
      : open && !screen.compared ? "Save it to see what changed." : "No changes to show.";
    $("folder-progress").textContent = screen.unverified
      ? "Previous changes couldn’t be verified. This spreadsheet was checked on its own."
      : [lead, complete ? "" : "Some checks couldn’t finish."].filter(Boolean).join(" ");
    // A folder file is reviewed as a whole version: one button, asked once
    // when it keeps a possible mistake.
    $("folder-seen").textContent = "Mark as reviewed";
    $("folder-seen").hidden = $("folder-seen").disabled = open || !!pair || !complete;
    $("folder-confirm-text").textContent = "Mark as reviewed? " + (mistakes.length === 1
      ? "The possible mistake stays in this version." : "The " + mistakes.length + " possible mistakes stay in this version.");
  }

  const breadcrumb = (...parts) => parts.filter(Boolean).join("/").split(/[\\/]+/).join(" / ");
  function showScreen(title, hover, place = "") {
    if (!$("workbooks-section").hidden) returnY = window.scrollY || 0;
    $("review-place").textContent = place;
    $("review-place").hidden = !place;
    $("confirm-book").textContent = [place, title].filter(Boolean).join(" / ");
    $("confirm-book").hidden = !place;
    $("folder-name").textContent = title;
    $("folder-name").title = hover;
    $("workbooks-section").hidden = true;
    $("folder-details").hidden = false;
    $("folder-back").hidden = false;
    $("settings").hidden = true;
  }
  // A spreadsheet open in Excel, on the same screen. "Details" is its full
  // report as before, with "It’s intentional" and "Restore finding".
  // Redrawn in place after each save; the place on the page stays.
  function showOpen({id, name, path, model, details, onIntentional}) {
    const same = file?.source === "open" && file.id === id && !$("folder-details").hidden;
    if (!same) {
      close();
      const row = openRows.find(r => r.path === path || (id && r.id === id));
      showScreen(fileTitle(name), path, breadcrumb(row?.place || path?.split(/[\\/]/).at(-2)));
    }
    file = {source: "open", id, group: same ? file.group : null, page: same ? file.page : 0, screen: model, onIntentional,
      othersOpen: same ? file.othersOpen : false, allChanges: same ? file.allChanges : false,
      textOpen: same ? file.textOpen : false, allText: same ? file.allText : false};
    $("open-report").innerHTML = details;
    $("folder-full").hidden = false;
    drawFile();
    if (!same) {
      $("folder-name").focus();
      window.scrollTo(0, 0);
    }
  }
  const openId = () => file?.source === "open" ? file.id : null;

  let paired = false;
  function open(row) {
    interrupt();
    clearReport();
    stale = false;
    review = row.job;
    paired = !!row.paired;
    showScreen(fileTitle(row.name), row.name, breadcrumb(folderName, row.parent));
    $("folder-progress").textContent = "Comparing with your saved copy…";
    $("file-progress").hidden = false;
    $("folder-name").focus();
    window.scrollTo(0, 0);
    compare(review, true);
  }
  // A pair from the first scan's summary: the normal report, nothing to accept.
  function openPair(pair) {
    interrupt();
    clearReport();
    stale = false;
    review = null;
    showScreen(pairName(pair), pair.name + ", compared with " + pair.older_name, breadcrumb(folderName, pair.parent));
    $("folder-progress").textContent = "Comparing…";
    $("file-progress").hidden = false;
    $("folder-name").focus();
    window.scrollTo(0, 0);
    return compare(null, true, pair);
  }
  // Named as everywhere else, without ".xlsx"; the full names on hover.
  const pairName = pair => fileTitle(pair.name) + ", compared with " + fileTitle(pair.older_name);
  const spreadsheets = (n, one, many) => n + (n === 1 ? " spreadsheet " + one : " spreadsheets " + many);

  // After the first scan, once: earlier versions, then possible mistakes.
  // A line with nothing to say is left out; with neither, nothing changes.
  // Rows are added in the order results arrive, so nothing jumps.
  let earlierOpen = false, earlierLimit = 5, mistakesLimit = 5, firstShown;
  const tried = new Set();
  const firstRows = new Map();
  // A spreadsheet the first look found that Excel has checked since: Excel's
  // full check speaks for it, in its own row, counted once (as the tray).
  const pathKey = path => String(path ?? "").replace(/^\\\\\?\\/, "").toLowerCase();
  function firstMistakes(first) {
    const checked = new Set(openRows.filter(r => r.result).map(r => pathKey(r.path)));
    return (first?.mistakes ?? []).filter(m => !checked.has(m.key));
  }
  // The row shows the first cell with a possible mistake in Excel.
  function firstRow(m, line = $("first-shown")) {
    const show = canShow && m.location;
    const li = el(show ? "button" : "div", "row mistake");
    if (show) {
      li.type = "button";
      li.title = "Show " + m.location + " in " + appName;
      li.onclick = () => showCell(m, {source: "folder", id: m.id, hash: m.hash}, line);
    }
    li.append(tile());
    const copy = element("div", "", "folder-copy");
    copy.append(element("strong", fileTitle(m.name)));
    if (m.parent) copy.append(element("small", m.parent, "muted"));
    if (m.location && !m.text.includes(m.location)) copy.append(addressLabel(m.location));
    copy.append(element("div", m.text));
    // No time on each row: they were all checked by the same first look,
    // and the heading's clock says when.
    li.append(copy);
    if (show) {
      const chevron = el("span", "chevron", "›");
      chevron.setAttribute("aria-hidden", "true");
      li.append(chevron);
    }
    return li;
  }
  function firstLook(first) {
    const mistakes = firstMistakes(first);
    const show = !current?.offline && !current?.index_unavailable && !!first && !first.done && (first.earlier.length > 0 || mistakes.length > 0);
    $("first-look").hidden = !show;
    if (!show) return;
    // What wasn't checked has its own row in the list, with the reasons.
    $("first-status").textContent = paused && first.waiting ? "Checking paused." : "";
    $("first-done").textContent = first.waiting ? "Hide" : "Done";
    const data = JSON.stringify([first.earlier, mistakes, earlierOpen, earlierLimit, mistakesLimit, paused]);
    if (firstShown === data) return;
    firstShown = data;
    firstRows.clear();
    const more = (rows, limit, expand) => {
      if (rows.length <= limit) return [];
      const button = element("button", Math.min(10, rows.length - limit) + " more", "row quiet");
      button.onclick = () => { expand(); firstLook(first); };
      return [button];
    };
    const lines = [];
    if (first.earlier.length) {
      const line = element("div", "", "first-line");
      const words = element("p", "");
      words.append(element("span", spreadsheets(first.earlier.length, "has an earlier version.", "have an earlier version.")));
      const see = element("button", earlierOpen ? "Hide" : "See what changed", "link");
      see.setAttribute("aria-expanded", String(earlierOpen));
      see.onclick = () => { earlierOpen = !earlierOpen; firstLook(first); };
      words.append(see);
      line.append(words);
      if (earlierOpen) {
        const list = element("div", "", "rows");
        for (const pair of first.earlier.slice(0, earlierLimit)) {
          const li = el("div", "row");
          const copy = element("div", "", "folder-copy");
          const name = element("button", pairName(pair), "link pair");
          name.onclick = () => openPair(pair);
          copy.append(name);
          if (pair.parent) copy.append(element("small", pair.parent, "muted"));
          if (pair.text) copy.append(element("div", pair.text));
          const differ = element("button", "Not the same file", "plain");
          differ.onclick = () => refresh("not-same", {key: pair.key});
          li.append(copy, differ);
          list.append(li);
        }
        line.append(list, ...more(first.earlier, earlierLimit, () => { earlierLimit += 10; }));
      }
      lines.push(line);
    }
    if (mistakes.length) {
      const line = element("div", "", "first-line");
      // The heading already counts them ("12 spreadsheets to check"): then
      // the list is only labelled, not counted twice.
      const counted = $("folder-heading").textContent.startsWith(mistakes.length + " ");
      line.append(element("p", counted ? "Possible mistakes"
        : spreadsheets(mistakes.length, "has a possible mistake", "have a possible mistake")));
      const list = element("div", "", "rows");
      for (const m of mistakes.slice(0, mistakesLimit)) {
        const li = firstRow(m);
        firstRows.set(m.id, li);
        list.append(li);
      }
      line.append(list, ...more(mistakes, mistakesLimit, () => { mistakesLimit += 10; }));
      lines.push(line);
    }
    $("first-lines").replaceChildren(...lines);
  }

  function rowNode(row, choices) {
    if (row.comparable && !row.suggested) {
      const node = linkRow({title: fileTitle(row.name), hover: row.name, place: row.parent, sentence: row.message,
        quiet: !row.needs && !row.incomplete, mistake: row.needs, onClick: () => open(row)});
      node.dataset.key = "folder " + row.job.id;
      return node;
    }
    // The file's name on its own line, the choices under it.
    const li = el("div", "row choose");
    const copy = element("div", "", "folder-copy");
    li.append(copy);
    const button = (label, click, style = "plain") => {
      const node = element("button", label, style);
      node.onclick = click;
      li.append(node);
      return node;
    };
    const title = element("strong", fileTitle(row.name));
    title.title = row.name;
    copy.append(title);
    const when = row.changed ? new Date(row.changed).toLocaleString(undefined, {dateStyle:"medium",timeStyle:"short"}) : "";
    copy.append(element("small", [row.parent, when].filter(Boolean).join(" · "), "muted"));
    const pair = earlier => refresh("pair", {job: row.job, earlier});
    // Another earlier file, the most likely ones first. Never compared
    // without the person's choice.
    const another = label => {
      const node = button(label, () => {
        const select = document.createElement("select");
        select.setAttribute("aria-label", "Earlier version of " + row.name);
        select.add(new Option("Choose earlier file…", ""));
        const likely = (row.likely ?? []).filter(id => choices.has(id));
        for (const id of likely) select.add(new Option(choices.get(id), id));
        for (const [id, label] of choices) if (!likely.includes(id)) select.add(new Option(label, id));
        select.onchange = () => { if (select.value) pair(select.value); };
        node.replaceWith(select);
        select.focus();
      });
    };
    if (row.suggested) {
      copy.append(element("div", "Compare with " + choices.get(row.suggested) + "?"));
      button("Compare", () => pair(row.suggested), "dark");
      button("No", () => pair(null));
      if (choices.size > 1) another("Choose another earlier file");
    } else {
      copy.append(element("div", row.message, row.needs ? "needs" : ""));
      if (row.missing) button("Remove from list", () => refresh("remove", {job: row.job}));
      if (row.new_file) {
        if (choices.size) another("Choose earlier file");
        button("Treat as new", () => pair(null));
      }
    }
    return li;
  }
  let current, paused = false, folderName = "";
  function health(c, notice = "") {
    current = c;
    notify(c, paused);
    const state = coverage(c, paused);
    // "Watching 46 spreadsheets in Clients.", or while the first look runs
    // "320 left.". What wasn't checked has its own line.
    // The heading's own count: the line under it never disagrees with it.
    const mistakes = headingState.mistakes ?? (c?.needs ?? 0) + openRows.filter(r => r.mistake && !r.folderNeeds).length;
    $("folder-notice").setAttribute("aria-live", batchChecking(c) ? "off" : "polite");
    if (c) $("folder-notice").textContent = paused ? pausedLine() : folderLead(c, paused, mistakes);
    $("folder-notice").classList.toggle("limited", state.limited);
    $("folder-health").textContent = state.text;
    if (!c || !state.limited) $("folder-error").textContent = "";
    for (const id of ["settings-progress", "list-progress"]) progress($(id), c, paused);
    $("folder-retry").hidden = $("settings-retry").hidden = paused || !state.limited || c?.index_unavailable;
    $("folder-manage").hidden = true;
  }
  // A new file isn't a changed one: "1 other new spreadsheet",
  // "3 others changed", "4 others, new or changed".
  function othersTitle(others, total) {
    const n = others.length, fresh = others.filter(r => r.new_file).length;
    if (fresh === n) return total ? plural(n, "other new spreadsheet", "other new spreadsheets") : plural(n, "new spreadsheet", "new spreadsheets");
    if (fresh) return total ? plural(n, "other", "others") + ", new or changed" : n + " new or changed";
    return total ? plural(n, "other changed", "others changed") : plural(n, "changed", "changed");
  }
  // The list: spreadsheets with a possible mistake, each with its outlined
  // indicator and one sentence; everything else folded into "3 others changed";
  // and one line whenever anything wasn't checked, even with nothing else.
  let order = [], query = "", returnY = 0;
  const limits = new Map(), expanded = new Set();
  const home = {othersOpen: false, uncheckedOpen: false, overOpen: false, foundOpen: false};
  // Paused: said under the heading too, whatever the heading, with Resume.
  const pausedLine = () => $("folder-heading").textContent === "Checking paused"
    ? "Nothing is checked until you resume." : "Checking paused. Nothing is checked until you resume.";
  // Whole sentences: "2 spreadsheets are only online, so they aren’t checked".
  function uncheckedParts(c, issues) {
    const parts = [];
    const some = (n, one, many) => [n, plural(n, "spreadsheet", "spreadsheets") + " " + (n === 1 ? one : many)];
    if (c?.online) parts.push(some(c.online, "is only online, so it isn’t checked", "are only online, so they aren’t checked"));
    if (c?.protected) parts.push(some(c.protected, "is password-protected, so it isn’t checked", "are password-protected, so they aren’t checked"));
    // Too large to check: not unreadable. Over the limits: they can be
    // read, there are just too many. Said once, with what to do.
    const large = issues.filter(r => r.large).length;
    if (large) parts.push(some(large, "is too large to check", "are too large to check"));
    if (issues.length > large) parts.push(some(issues.length - large, "couldn’t be read", "couldn’t be read"));
    const over = (c?.unwatched ?? 0) + (c?.full ?? 0);
    if (over) {
      const why = [c.unwatched ? "Attestory watches up to 500, the most recently changed." : "",
        c.full ? "Attestory keeps up to 2 GB of copies." : "", "To watch the others, choose a smaller folder in Settings."];
      parts.push([...some(over, "isn’t watched", "aren’t watched"), why.filter(Boolean).join(" "), "over"]);
    }
    if (c?.gaps) parts.push([0, "Some checks couldn’t finish"]);
    if (c?.index_unavailable) parts.push([0, "The saved list can’t be opened"]);
    return parts;
  }
  // Spreadsheets open in Excel join the same list: those with a possible
  // mistake among the folder's, the others right after, one line each.
  let discovering = false, disconnected = false, openRows = [], openNotes = [], homeArgs = [[], new Map(), null], homeKey, headingState = {};
  function setOpen(rows, notes = [], offlineExcel = false, stopped = paused, starting = false) {
    discovering = starting;
    paused = stopped;
    disconnected = offlineExcel;
    openRows = rows;
    openNotes = notes;
    drawHome(...homeArgs);
    firstLook(homeArgs[3]);
  }
  function openNode(r) {
    if (r.onClick) {
      const node = linkRow({checked: r.checked, monitoring: r.monitoring, title: r.title, hover: r.hover, place: r.place, sentence: r.sentence, mistake: r.mistake, onClick: r.onClick});
      node.dataset.key = "open " + r.id;
      return node;
    }
    const node = el("div", "row");
    node.dataset.key = "open " + r.id;
    const copy = el("span", "copy");
    const name = el("b", "", r.title);
    name.title = r.hover || r.title;
    copy.append(name);
    if (r.place) copy.append(el("small", "muted", r.place));
    copy.append(el("small", "", r.sentence));
    showTime(copy, r);
    if (r.mistake) node.append(tile());
    node.append(copy);
    if (r.onReveal) node.append(textButton("Show in folder", r.onReveal));
    if (r.onCheck) node.append(textButton("Check now", r.onCheck));
    return node;
  }
  let watched = [], rosterKey, supported = false;
  function watchedFiles() {
    if (!$("watched").open) return;
    const limit = limits.get("roster") ?? 10;
    const files = watched.slice(0, limit).map(([name, checked]) => {
      const file = el("div", "file-line");
      file.append(el("span", "", name));
      showTime(file, {checked, monitoring: !paused});
      return file;
    });
    if (watched.length > limit) {
      files.push(textButton("Show " + Math.min(10, watched.length - limit) + " more", () => {
        limits.set("roster", limit + 10);
        watchedFiles();
      }));
    }
    $("watched-files").replaceChildren(...files);
  }

  // No persistent activity log. Derive recent results from the same
  // current versions as the review list and discard them on folder changes.
  function overview(c, rows, heading, first) {
    const available = !c?.offline && !c?.index_unavailable && !c?.scanning;
    const ready = heading === currentHeading;
    $("home-art").hidden = !ready;
    $("home-status").classList.toggle("current", ready && !!c?.latest_check_ms);
    $("home-choose").hidden = !!c || !supported || paused || discovering || disconnected || !!openRows.length;
    const interrupted = paused || disconnected || !!c?.offline || !!c?.index_unavailable;
    $("pause-art").hidden = !interrupted || !!headingState.mistakes;
    $("skip-art").hidden = interrupted || ready || !!c || !!openRows.length || discovering || !!openNotes.length;
    freshness($("home-time"), c, openRows, paused, rows.some(r => r.needs));
    const list = $("watched");
    list.hidden = !available || !watched.length;
    if (list.hidden) list.open = false;
    $("watched-label").textContent = plural(watched.length, "watched spreadsheet", "watched spreadsheets");
    if (list.open) watchedFiles();
    else $("watched-files").replaceChildren();

    const recent = [];
    const add = (name, checked) => {
      if (checked > 0) recent.push({name, checked});
    };
    // A file listed above, with its own words, is never repeated here:
    // what needs a look, a change, a save waiting. Names as the window
    // shows them.
    const title = (...parts) => fileTitle(parts.filter(Boolean).join("/").replaceAll("\\", "/"));
    const names = new Set(rows.map(r => title(r.parent, r.name)));
    for (const m of first?.mistakes ?? []) names.add(title(m.parent, m.name));
    // Open books already have a live row. Don’t echo them in Recent activity.
    for (const r of openRows) names.add(title(r.place, r.title));
    if (available) for (const [path, checked, unchanged] of watched) {
      if (unchanged) continue;
      const key = path.replaceAll("\\", "/");
      const name = fileTitle(key);
      if (!names.has(name)) add(name, checked);
    }
    recent.sort((a, b) => b.checked - a.checked);
    $("recent").hidden = paused || !recent.length;
    const lines = recent.slice(0, 3).map(({name, checked}) => {
      const line = el("div", "file-line");
      // In the window's own words for a place: "Team / Headcount plan".
      line.append(el("span", "", name.split("/").join(" / ")));
      showTime(line, {checked}, "");
      return line;
    });
    $("recent-files").replaceChildren(...lines);
  }

  function drawHome(rows, labels, c, first) {
    homeArgs = [rows, labels, c, first];
    // One spreadsheet, one row: open in Excel and flagged by the folder, it
    // is Excel's row when Excel's own check found a possible mistake, and
    // the folder's otherwise. The tray counts it the same way.
    const interrupted = !!(c?.offline || c?.index_unavailable);
    const historical = interrupted ? rows.filter(r => r.needs) : [];
    if (interrupted) {
      rows = [];
      first = null;
    }
    const {needs, ordinary} = reviewRows(openRows, rows.filter(r => r.needs)
      .map(r => ({...r, title: fileTitle(r.name), place: r.parent})));
    const issues = rows.filter(r => !r.needs && !r.comparable && !r.new_file && !r.missing && !r.suggested);
    // Open in Excel, a change is Excel's row: not a second row below it, as
    // "Saved. Waiting to be checked.". A row asking something stays.
    const inExcel = new Set(openRows.map(r => pathKey(r.path ?? r.hover)));
    const asks = r => r.new_file || r.suggested || r.missing;
    const candidates = rows.filter(r => !r.needs && !issues.includes(r) && (asks(r) || !inExcel.has(pathKey(r.path))));
    // A filesystem write alone says nothing about cell changes.
    const waiting = candidates.filter(r => r.waiting_until != null);
    const others = candidates.filter(r => r.waiting_until == null);
    // Only the rows shown: nobody opened these, accepted with the same words
    // as one file.
    const batch = others.filter(r => r.bulk).map(r => r.job);
    $("folder-all").hidden = !batch.length;
    $("folder-all").textContent = batch.length === 1 ? "Mark as reviewed"
      : batch.length === rows.length ? "Mark all as reviewed" : "Mark " + batch.length + " as reviewed";
    $("folder-all").onclick = () => refresh("all", {batch});
    const openMistakes = openRows.filter(r => r.mistake);
    // Listed by the first look until Excel has checked it (firstNeeds).
    const openOthers = first ? ordinary.filter(r => !r.firstNeeds) : ordinary;
    const found = firstMistakes(first);
    const done = !!first?.done;
    const key = JSON.stringify([rows, historical, c, home, openRows, openNotes, paused, disconnected, discovering, found, done, first?.waiting]);
    if (key === homeKey) return;
    homeKey = key;
    const focused = document.activeElement?.dataset?.key;
    const anchor = window.scrollY && !$("workbooks-section").hidden
      ? [...$("folder-rows").children].find(n => n.dataset.key && n.getBoundingClientRect().bottom > 0) : null;
    const anchorTop = anchor?.getBoundingClientRect().top;
    // One count per spreadsheet: one open in Excel, or with a possible
    // mistake after a save, that the first look lists is counted there.
    // After "Done" what it found is listed quietly below, not counted.
    const counted = done ? [] : found;
    const firstIds = new Set(counted.map(m => m.id));
    const total = needs.filter(r => !firstIds.has(r.job?.id)).length +
      openMistakes.filter(r => !(first && r.firstNeeds)).length + counted.length;
    const parts = c?.offline && !c.index_unavailable ? [] : uncheckedParts(c, issues);
    // Only a check that failed: the folder's counts are read by
    // folderHeading, as for the tray. Files only online, protected, too
    // large or over the limits, and Excel not answering, are normal.
    const partial = issues.some(r => !r.large) || rows.some(r => r.incomplete) || openRows.some(r => r.incomplete);
    const busy = first?.waiting || openRows.some(r => r.checking);
    headingState = {checked: openRows.some(r => r.checked), mistakes: total, paused, partial, busy, disconnected, discovering,
      closed: openOthers.some(r => r.closed && !r.incomplete),
      unavailable: openOthers.some(r => r.unavailable), waiting: openOthers.some(r => r.waiting)};
    $("folder-heading").textContent = folderHeading(c, headingState);
    overview(c, rows, $("folder-heading").textContent, first);
    $("folder-notice").textContent = paused ? pausedLine() : c ? folderLead(c, paused, total) :
      discovering || openRows.length || openNotes.length ? "" : "Save a spreadsheet in " + appName + " to check it.";
    $("home-resume").hidden = !paused;
    const now = $("folder-now");
    now.hidden = paused || !c?.settling || !waiting.length || c.offline || c.scanning;
    now.onclick = async () => {
      if (now.disabled || now.hidden) return;
      now.disabled = true;
      try { await refresh("check-now", {batch: waiting.map(r => r.job)}); }
      finally { now.disabled = false; }
    };
    const folderRow = r => {
      const node = linkRow({title: r.title, hover: r.name, place: r.place, checked: r.checked_ms, monitoring: !paused, sentence: r.message, mistake: true, onClick: () => open(r)});
      node.dataset.key = "folder " + r.job.id;
      return node;
    };
    const search = $("workbook-search");
    search.hidden = !query && Math.max(watched.length, c?.covered || 0, rows.length + historical.length, openRows.length) <= 10;
    const matches = name => !query || name.toLowerCase().includes(query);
    const visible = r => matches([r.parent, r.place, r.name, r.title].filter(Boolean).join("/"));
    const redraw = () => { homeKey = null; drawHome(...homeArgs); };
    search.oninput = () => {
      query = search.value.trim().toLowerCase();
      limits.clear();
      redraw();
    };
    const page = (key, list, render, initial = 5) => {
      const limit = limits.get(key) ?? initial;
      const result = list.slice(0, limit).map(render);
      if (list.length > limit) {
        // The count left only when it differs from what the button shows.
        const left = list.length - limit;
        const more = textButton("Show " + Math.min(10, left) + " more" + (left > 10 ? " (" + left + " left)" : ""), () => {
          limits.set(key, limit + 10);
          redraw();
        }, "row quiet");
        more.dataset.key = "more-" + key;
        result.push(more);
      }
      return result;
    };
    const fold = (key, title, sentence, list, render, initial = 5) => {
      // A group of possible mistakes is marked as each of its rows is.
      const button = linkRow({title, sentence, quiet: !sentence, mistake: !!sentence, onClick: () => {
        if (expanded.has(key)) expanded.delete(key);
        else expanded.add(key);
        redraw();
      }});
      button.dataset.key = key;
      button.setAttribute("aria-expanded", String(expanded.has(key)));
      return expanded.has(key) ? [button, ...page(key, list, render, initial)] : [button];
    };
    const ranked = [...openMistakes.map(r => ({r, key: "open " + r.id, draw: openNode})),
      ...needs.map(r => ({r, key: "folder " + r.job.id, draw: folderRow}))];
    const rank = new Map(order.map((id, i) => [id, i]));
    // Keep existing rows in place while the next checks finish.
    const reading = anchor || focused || $("folder-rows").matches?.(":hover");
    ranked.sort((a, b) => (reading ? 0 : Number(!!b.r.active) - Number(!!a.r.active))
      || (rank.get(a.key) ?? order.length) - (rank.get(b.key) ?? order.length));
    order = ranked.map(entry => entry.key);
    const patterns = new Map(), entries = [];
    for (const entry of ranked) {
      const {r} = entry;
      if (!visible(r)) continue;
      if (!r.pattern || query || r.active) { entries.push([entry]); continue; }
      if (!patterns.has(r.pattern)) {
        patterns.set(r.pattern, []);
        entries.push(patterns.get(r.pattern));
      }
      patterns.get(r.pattern).push(entry);
    }
    const times = ranked.map(({r}) => r.checked_ms || r.checked);
    const shared = !first && !disconnected && !query && !paused && !interrupted && !c?.awaiting_comparison && !c?.settling &&
      times.length > 1 && times.every(t => t > 0) && Math.max(...times) - Math.min(...times) < 30000;
    if (shared) {
      const clock = $("home-time");
      clock.replaceChildren();
      clock.hidden = false;
      showTime(clock, {checked: Math.max(...times)}, "Last checked ");
    }
    const draw = ({r, draw}) => draw(shared ? {...r, checked: null, checked_ms: null} : r);
    // The group already explains the edit. Each workbook still opens its own review.
    const member = entry => {
      const node = draw({...entry, r: {...entry.r, message: ""}});
      node.className += " group-member";
      return node;
    };
    const items = page("issues", entries, group => group.length === 1 ? [draw(group[0])] :
      fold("group-" + group[0].r.pattern, group.length + " spreadsheets with the same formula change",
        group[0].r.message, group, member), 5).flat();
    items.push(...openNotes.map(text => {
      const note = el("div", "row quiet");
      note.setAttribute("role", "status");
      note.append(el("small", "", text));
      return note;
    }));
    const healthy = [];
    openOthers.sort((a,b) => Number(!!b.active) - Number(!!a.active));
    for (const r of openOthers.filter(visible)) {
      if (!r.active && r.healthy && !query) healthy.push(r);
      else items.push(openNode(r));
    }
    if (healthy.length > 5 || (total > 0 && healthy.length > 1)) items.push(...fold("healthy", healthy.length + " open spreadsheets with no issues", "", healthy, openNode));
    else items.push(...healthy.map(openNode));
    const past = historical.filter(visible);
    if (past.length) {
      const oldRow = r => {
        const line = el("div", "row quiet");
        const copy = el("div", "copy");
        copy.append(el("b", "", breadcrumb(r.parent, fileTitle(r.name))), el("small", "", r.message));
        showTime(copy, {checked: r.checked_ms, monitoring: false});
        line.append(copy);
        return line;
      };
      if (query) items.push(el("h2", "", "Last known findings"), ...page("history", past, oldRow));
      else items.push(...fold("history", "Last known findings (" + past.length + ")", "", past, oldRow));
    }
    if (query) {
      $("recent").hidden = true;
      $("watched").hidden = true;
      const extra = rows.filter(r => !r.needs && visible(r) && !inExcel.has(pathKey(r.path)));
      const listed = new Set(rows.map(r => [r.parent, r.name].filter(Boolean).join("/").replaceAll("\\", "/")));
      for (const r of openRows) listed.add([r.place, r.path?.split(/[\\/]/).pop() || r.title].filter(Boolean).join("/"));
      const rest = interrupted ? [] : watched.filter(([name]) => matches(name) && !listed.has(name.replaceAll("\\", "/")));
      items.push(...page("matches", [...extra, ...rest], r => {
        if (!Array.isArray(r)) {
          if (r.waiting_until == null) return rowNode(r, labels);
          return el("div", "row quiet", breadcrumb(r.parent, fileTitle(r.name)) + " · Waiting to be checked");
        }
        const line = el("div", "row quiet");
        line.append(el("span", "", r[0]));
        showTime(line, {checked: r[1], monitoring: !paused});
        return line;
      }));
      if (items.length === openNotes.length) items.push(el("p", "quiet", "No matching spreadsheets"));
      $("folder-rows").replaceChildren(...items);
      return;
    }
    if (waiting.length && (!batchChecking(c) || paused)) {
      // One quiet line, nothing to open: how many, in the heading's words,
      // and which. Check now sits beside the time.
      const line = el("div", "row quiet");
      line.dataset.key = "waiting";
      const copy = el("div", "copy");
      const names = waiting.slice(0, 3).map(r => breadcrumb(r.parent, fileTitle(r.name)));
      if ($("folder-heading").textContent !== plural(waiting.length, "spreadsheet", "spreadsheets") + " saved") {
        copy.append(el("b", "", waiting.length + " waiting to be checked"));
      }
      copy.append(el("small", "", names.join(", ") + (waiting.length > 3 ? " and " + (waiting.length - 3) + " more" : "")));
      line.append(copy);
      items.push(line);
    }
    if (others.length) {
      // One spreadsheet is named on its own row: a fold of one hides only
      // its name. Two or more fold into "3 changed".
      const single = others.length === 1;
      if (!single) {
        items.push(linkRow({title: othersTitle(others, total), quiet: true,
          onClick: () => { home.othersOpen = !home.othersOpen; drawHome(...homeArgs); }}));
        items.at(-1).dataset.key = "other-changes";
        items.at(-1).setAttribute("aria-expanded", String(home.othersOpen));
      }
      if (single || home.othersOpen) {
        items.push(...page("other", others, r => rowNode(r, labels)));
        if (!$("folder-all").hidden) {
          const bulk = el("div", "row actions");
          bulk.append($("folder-all"));
          items.push(bulk);
        }
      }
    }
    // After "Done": what the first look found, still there to look at, quietly.
    if (done && found.length) {
      items.push(linkRow({title: plural(found.length, "spreadsheet already had a possible mistake", "spreadsheets already had a possible mistake"),
        quiet: true, onClick: () => { home.foundOpen = !home.foundOpen; drawHome(...homeArgs); }}));
      items.at(-1).setAttribute("aria-expanded", String(!!home.foundOpen));
      if (home.foundOpen) items.push(...page("found", found, m => firstRow(m, $("home-shown"))));
    }
    // Over the limits, and not checked: each its own line, as each asks
    // something different of the user.
    const groups = [[parts.filter(p => p[3] !== "over"), "uncheckedOpen"], [parts.filter(p => p[3] === "over"), "overOpen"]];
    for (const [group, flag] of groups) {
      if (!group.length) continue;
      const total = group.reduce((n, [k]) => n + k, 0);
      const title = group.length === 1 ? group[0][1]
        : total ? plural(total, "spreadsheet wasn’t checked", "spreadsheets weren’t checked") : "Some checks couldn’t finish";
      items.push(linkRow({title, quiet: true, onClick: () => { home[flag] = !home[flag]; drawHome(...homeArgs); }}));
      items.at(-1).setAttribute("aria-expanded", String(home[flag]));
      if (home[flag]) {
        const why = el("div", "row note");
        // The hint on files only online already says they aren't checked.
        const hint = flag === "uncheckedOpen" && !$("folder-online").hidden;
        // When the line under the heading gave the reasons, and each file
        // says its own, only what to do about them; else the reasons too.
        // One reason is the line's own title: opened, only what to do.
        const said = (flag === "uncheckedOpen" && leadSaysWhy(c, paused, headingState.mistakes)) || group.length === 1;
        why.append(...group.filter(([, text, more]) => (said ? more : !(hint && text.includes("only online"))))
          .map(([, text, more]) => el("p", "", said ? more : text + "." + (more ? " " + more : ""))));
        if (hint) why.append($("folder-online"));
        if (flag === "uncheckedOpen" && !$("folder-retry").hidden) why.append($("folder-retry"));
        items.push(...(why.children?.length ? [why] : []), ...(flag === "uncheckedOpen" ? issues.map(r => rowNode(r, labels)) : []));
      }
    }
    $("folder-rows").replaceChildren(...items);
    if (anchor) {
      const current = items.find(n => n.dataset?.key === anchor.dataset.key);
      if (current) window.scrollBy(0, current.getBoundingClientRect().top - anchorTop);
    }
    // Keep the keyboard where it was when a row is redrawn.
    if (focused) items.find(n => n.dataset?.key === focused)?.focus?.({preventScroll: true});
  }
  function render(view) {
    const {name, rows, choices, notice, count, bytes} = view;
    if (notice === "Checking paused" && task && !task.show) interrupt();
    if (review) {
      const latest = rows.find(row => row.job.id === review.id && row.comparable);
      if (stale || !latest || latest.job.hash !== review.hash || latest.job.base !== review.base) {
        // A worker for the previous save must never restore its verdict.
        if (task?.show) interrupt();
        if (!stale) {
          clearReport();
          $("folder-name").focus();
          window.scrollTo(0, 0);
        }
        stale = true;
        $("folder-progress").textContent = view.coverage?.offline ? "We can’t reach " + (folderName || "the folder") + ". We’ll keep trying."
          : latest ? "A newer version is available."
          : "This version is no longer available. Return to the list to check again.";
        $("folder-latest").hidden = !latest;
        $("folder-latest").onclick = latest ? () => open(latest) : null;
      }
    }
    // Settings: one row for the folder, its name and "Change".
    $("folder-settings").hidden = !view.supported;
    $("folder-row-name").textContent = name ? name + " folder" : "No folder";
    $("watch-folder").hidden = !!name;
    $("change-folder").hidden = !name || !!view.coverage?.index_unavailable;
    $("stop-folder").hidden = !name;
    const changedFolder = view.switched || folderName !== name;
    folderName = name;
    $("folder-storage").textContent = name ? name + " · " + savedCopies(count, bytes) : "";
    if (view.coverage || notice) paused = notice === "Checking paused";
    health(view.coverage, view.coverage?.scanning ? "" : notice);
    const c = view.coverage;
    $("folder-online").textContent = c?.scanning ? "" : onlineOnly(c);
    $("folder-online").hidden = !$("folder-online").textContent;
    supported = !!view.supported;
    if (changedFolder) {
      $("watched").open = false;
      earlierLimit = mistakesLimit = 5;
      order = [];
      query = $("workbook-search").value = "";
      limits.clear();
      expanded.clear();
    }
    const nextKey = JSON.stringify([supported, view.watched]);
    if (nextKey !== rosterKey) {
      rosterKey = nextKey;
      watched = (view.watched || []).slice().sort(([a], [b]) => a.localeCompare(b));
      homeKey = null;
    }
    drawHome(rows, new Map(choices), c, view.first);
    firstLook(view.first);
    if (view.next && !task) compare(view.next, false);
    else if (view.first?.next && !task) {
      const wait = restUntil - Date.now();
      if (wait > 0) {
        restTimer ??= setTimeout(() => { restTimer = null; refresh(); }, wait);
        return;
      }
      // Once per session: a result that can't be saved isn't retried in a loop.
      const next = view.first.next, id = next.token + " " + next.older;
      if (tried.has(id)) return;
      tried.add(id);
      if (next.older) compare(null, false, {newer: next.token, older: next.older});
      else lintCopy(next.token);
      task.first = id;
    }
  }
  async function refresh(kind = "status", args = {}) {
    const ticket = ++revision;
    try {
      if (kind !== "status") $("folder-error").textContent = "";
      if (kind === "stop") interrupt();
      const view = await action(kind, args);
      if (view.switched) interrupt();
      // Another folder: what the first look tried in this one starts over.
      if (view.switched || kind === "choose" || kind === "stop") { tried.clear(); restUntil = 0; }
      if ((["seen", "intentional", "unpair"].includes(kind) && review === args.job) || ((kind === "stop" || view.switched) && review)) back();
      if (ticket === revision) { render(view); return true; }
      else if (kind !== "status") refresh();
    } catch (e) {
      const id = !$("welcome").hidden ? "setup-error" : !$("preferences").hidden ? "folder-error" : review ? "folder-progress" : "folder-notice";
      $(id).textContent = String(e);
    }
  }
  async function choose() {
    $("setup-choose").disabled = $("setup-skip").disabled = $("watch-folder").disabled = true;
    $("setup-error").textContent = "";
    try { await refresh("choose"); }
    finally { $("setup-choose").disabled = $("setup-skip").disabled = $("watch-folder").disabled = false; }
  }
  async function retry() {
    $("setup-error").textContent = "";
    await refresh("retry");
  }
  async function start() {
    $("watched").ontoggle = watchedFiles;
    $("choose-home").onclick = async () => {
      $("choose-home").disabled = true;
      try { await choose(); }
      finally { $("choose-home").disabled = false; }
    };
    $("watch-folder").onclick = choose;
    const switching = $("switch-progress");
    let changing = false;
    await listen("folder-switch-progress", ({payload: [done, total]}) => {
      if (!changing) return;
      switching.hidden = false;
      switching.textContent = total ? "Preparing the new folder · " + done + " of " + total : "Preparing the new folder…";
    });
    $("change-folder").onclick = async () => {
      changing = true;
      $("change-folder").disabled = $("stop-folder").disabled = $("settings-retry").disabled = true;
      try { await refresh("change"); }
      finally {
        changing = false;
        switching.hidden = true;
        $("change-folder").disabled = $("stop-folder").disabled = $("settings-retry").disabled = false;
      }
    };
    $("folder-retry").onclick = $("settings-retry").onclick = retry;
    // The heading and the line under it read the same coverage.
    await listen("folder-progress", ({payload}) => {
      health(payload);
      $("folder-heading").textContent = folderHeading(payload, headingState);
      overview(payload, homeArgs?.[0] ?? [], $("folder-heading").textContent, homeArgs?.[3]);
      homeKey = null;
    });
    // Stopping deletes the saved copies: ask first, in place.
    $("stop-folder").onclick = () => {
      $("stop-confirm-text").textContent = "Stop watching " + (folderName || "this folder") +
        "? This deletes the saved copies. Your spreadsheets stay where they are.";
      $("stop-confirm").hidden = false;
      $("stop-yes").focus();
    };
    $("stop-keep").onclick = () => {
      $("stop-confirm").hidden = true;
      $("stop-folder").focus();
    };
    $("stop-yes").onclick = async () => {
      $("stop-confirm").hidden = true;
      await refresh("stop");
    };
    $("folder-back").onclick = back;
    $("folder-full").onclick = () => {
      const report = $(file?.source === "open" ? "open-report" : "folder-report");
      report.hidden = !report.hidden;
      $("folder-full").setAttribute("aria-expanded", String(!report.hidden));
      $("folder-full").setAttribute("aria-controls", report.id);
    };
    $("first-done").onclick = () => refresh("first-done");
    $("folder-seen").onclick = () => {
      if (!reviewedSummary?.complete) return;
      if (!reviewedSummary.blocking) {
        return refresh("seen", {job: review, summary: reviewedSummary});
      }
      $("folder-confirm").hidden = false;
      $("folder-seen").hidden = true;
      $("folder-keep").focus();
    };
    $("folder-keep").onclick = () => {
      $("folder-confirm").hidden = true;
      $("folder-seen").hidden = false;
      $("folder-seen").focus();
    };
    $("folder-accept").onclick = () => {
      if (!$("folder-confirm").hidden && reviewedSummary?.complete) {
        return refresh("intentional", {job: review, summary: reviewedSummary});
      }
    };
    await listen("folder-update", () => refresh());
    await refresh();
  }
  // macOS and Windows show a cell in Excel; Linux opens LibreOffice Calc, which can't be told a cell.
  function setPlatform(platform) {
    canShow = platform === "macos" || platform === "windows";
    appName = platform === "linux" ? "LibreOffice Calc" : "Excel";
    homeKey = null;
    drawHome(...homeArgs);
  }
  // Only open a target still present in the current folder view. A
  // filename alone cannot identify a version after another save.
  function reviewTarget({job, first}) {
    const [rows, , , look] = homeArgs;
    if (first) {
      const match = look?.mistakes.find(m => m.id === job.id && m.hash === job.base);
      if (match) {
        mistakesLimit = Math.max(mistakesLimit, look.mistakes.indexOf(match) + 1);
        firstLook(look);
        const node = firstRows.get(job.id);
        node.tabIndex = -1;
        node.focus();
        node.scrollIntoView({block: "center"});
        return;
      }
    } else {
      const row = rows.find(r => r.comparable && r.needs && r.job.id === job.id &&
        r.job.hash === job.hash && r.job.base === job.base);
      if (row) return open(row);
    }
    $("folder-heading").focus();
    $("folder-notice").textContent = "That review has changed. Check the latest list below.";
  }
  return {reviewTarget, restoreList: () => window.scrollTo(0, returnY), start, interrupt, close, choose, retry, refresh, setOpen, showOpen, setPlatform, openId,
    get status() { return coverage(current, paused); }};
}
