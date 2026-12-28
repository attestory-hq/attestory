import {relayInflate} from "./inflate.js";
import {compareFolder, lintFolder} from "./folder-report.js";
import {coverage, onlineOnly, progress, savedCopies} from "./coverage.js";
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
  let task, review, reviewedSummary, stale, revision = 0, previous;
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
    receipt.replaceChildren();
    $("folder-seen").hidden = $("folder-seen").disabled = true;
    $("folder-confirm").hidden = $("folder-latest").hidden = true;
    $("folder-latest").onclick = null;
  }
  function close() {
    if (task?.show) interrupt();
    review = null;
    $("folder-details").hidden = true;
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
  // own copies and never offers "Mark as seen".
  async function compare(job, show, pair = null) {
    const run = task = {show};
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
        receipt.innerHTML = '<link rel="stylesheet" href="vendor/receipt.css">' + result.html;
        $("folder-progress").textContent = result.summary.complete ? "" : "Incomplete comparison.";
        if (pair) return;
        reviewedSummary = result.summary;
        // Only a possible mistake asks for confirmation, so it keeps its
        // weight. Changes worth reviewing are one click, like Rust allows.
        $("folder-seen").textContent = reviewedSummary.blocking ? "Mark as intentional…" : "Mark as seen";
        $("folder-seen").hidden = $("folder-seen").disabled = !reviewedSummary.complete;
      } else if (pair) {
        await action("first-compared", {token: pair.newer, earlier: pair.older, text: result.summary.text});
      } else {
        await action("finish", {job, summary: result.summary});
      }
    } catch (e) {
      if (task !== run) return;
      if (show) $("folder-progress").textContent = String(e);
      else if (pair) await action("first-compared", {token: pair.newer, earlier: pair.older, text: ""}).catch(() => {});
      else await action("failed", {job}).catch(() => {});
    } finally {
      clearTimeout(run.timer);
      run.worker?.terminate();
      if (task === run) {
        task = null;
        refresh();
      }
    }
  }
  // The first scan's check of one starting copy. The result is only
  // recorded: it never alerts.
  async function lintCopy(token) {
    const run = task = {show: false};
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
        task = null;
        refresh();
      }
    }
  }
  function open(row) {
    interrupt();
    clearReport();
    stale = false;
    review = row.job;
    $("folder-name").textContent = row.name;
    $("folder-progress").textContent = "Comparing with your saved copy…";
    $("workbooks-section").hidden = true;
    $("folder-details").hidden = false;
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
    $("folder-name").textContent = pairName(pair);
    $("folder-progress").textContent = "Comparing…";
    $("workbooks-section").hidden = true;
    $("folder-details").hidden = false;
    $("folder-name").focus();
    window.scrollTo(0, 0);
    return compare(null, true, pair);
  }
  const pairName = pair => pair.name + ", compared with " + pair.older_name;
  const spreadsheets = (n, one, many) => n + (n === 1 ? " spreadsheet " + one : " spreadsheets " + many);

  // After the first scan, once: earlier versions, then possible mistakes.
  // A line with nothing to say is left out; with neither, nothing changes.
  // Rows are added in the order results arrive, so nothing jumps.
  let earlierOpen = false, earlierAll = false, mistakesAll = false, firstShown;
  const tried = new Set();
  function firstLook(first) {
    const show = !!first && (first.earlier.length > 0 || first.mistakes.length > 0);
    $("first-look").hidden = !show;
    if (!show) return;
    const status = [];
    if (first.waiting) status.push("Still checking " + spreadsheets(first.waiting, "", "").trim() + ".");
    if (first.unchecked) status.push(spreadsheets(first.unchecked, "couldn’t be checked.", "couldn’t be checked."));
    $("first-status").textContent = paused && first.waiting ? "Checking paused." : status.join(" ");
    const data = JSON.stringify([first.earlier, first.mistakes, earlierOpen, earlierAll, mistakesAll]);
    if (firstShown === data) return;
    firstShown = data;
    const more = (rows, all, expand) => {
      if (all || rows.length <= 5) return [];
      const button = element("button", (rows.length - 5) + " more", "textlink");
      button.onclick = () => { expand(); firstLook(first); };
      return [button];
    };
    const lines = [];
    if (first.earlier.length) {
      const line = element("div", "", "first-line");
      const words = element("p", "");
      words.append(element("span", spreadsheets(first.earlier.length, "has an earlier version.", "have an earlier version.")));
      const see = element("button", "See what changed", "textlink");
      see.setAttribute("aria-expanded", String(earlierOpen));
      see.onclick = () => { earlierOpen = !earlierOpen; firstLook(first); };
      words.append(see);
      line.append(words);
      if (earlierOpen) {
        const list = element("ul", "", "rows");
        for (const pair of earlierAll ? first.earlier : first.earlier.slice(0, 5)) {
          const li = document.createElement("li");
          const copy = element("div", "", "folder-copy");
          const name = element("button", pairName(pair), "textlink pair");
          name.onclick = () => openPair(pair);
          copy.append(name);
          if (pair.parent) copy.append(element("small", pair.parent, "muted"));
          if (pair.text) copy.append(element("div", pair.text));
          const differ = element("button", "Not the same file");
          differ.onclick = () => refresh("not-same", {key: pair.key});
          li.append(copy, differ);
          list.append(li);
        }
        line.append(list, ...more(first.earlier, earlierAll, () => { earlierAll = true; }));
      }
      lines.push(line);
    }
    if (first.mistakes.length) {
      const line = element("div", "", "first-line");
      line.append(element("p", spreadsheets(first.mistakes.length, "has a possible mistake", "have a possible mistake")));
      const list = element("ul", "", "rows");
      for (const m of mistakesAll ? first.mistakes : first.mistakes.slice(0, 5)) {
        const li = document.createElement("li");
        const copy = element("div", "", "folder-copy");
        copy.append(element("strong", m.name));
        if (m.parent) copy.append(element("small", m.parent, "muted"));
        copy.append(element("div", m.text));
        li.append(copy);
        list.append(li);
      }
      line.append(list, ...more(first.mistakes, mistakesAll, () => { mistakesAll = true; }));
      lines.push(line);
    }
    $("first-lines").replaceChildren(...lines);
  }

  function rowNode(row, choices) {
    const li = document.createElement("li");
    const copy = element("div", "", "folder-copy");
    li.append(copy);
    const button = (label, click, style = "") => {
      const node = element("button", label, style);
      node.onclick = click;
      li.append(node);
      return node;
    };
    copy.append(element("strong", row.name));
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
      button("Compare", () => pair(row.suggested), "primary");
      button("No", () => pair(null));
      if (choices.size > 1) another("Choose another earlier file");
    } else {
      copy.append(element("div", row.message, row.needs ? "needs" : ""));
      if (row.comparable) button("Review", () => open(row), row.needs ? "primary" : "");
      if (row.missing) button("Remove from list", () => refresh("remove", {job: row.job}));
      if (row.new_file) {
        if (choices.size) another("Choose earlier file");
        button("Treat as new", () => pair(null));
      }
    }
    return li;
  }
  // One line for all files only online, and one for password-protected ones.
  function groupNode(count, message) {
    const li = document.createElement("li");
    const copy = element("div", "", "folder-copy");
    copy.append(element("strong", count + (count === 1 ? " spreadsheet" : " spreadsheets")));
    copy.append(element("div", message, "muted"));
    li.append(copy);
    return li;
  }
  let current, paused = false;
  function health(c, notice = "") {
    current = c;
    notify(c, paused);
    const state = coverage(c, paused);
    const message = [c?.name, state.text, notice && !paused && !c?.offline ? notice : ""].filter(Boolean).join(" · ");
    $("folder-notice").textContent = message;
    $("folder-notice").classList.toggle("limited", state.limited);
    $("folder-health").textContent = state.text;
    if (!c || !state.limited) $("folder-error").textContent = "";
    for (const id of ["settings-progress", "list-progress"]) progress($(id), c, paused);
    $("folder-retry").hidden = $("settings-retry").hidden = paused || !state.limited || c?.index_unavailable;
    $("folder-manage").hidden = !state.limited;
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
        $("folder-progress").textContent = latest ? "A newer version is available."
          : "This version is no longer available. Return to the list to check again.";
        $("folder-latest").hidden = !latest;
        $("folder-latest").onclick = latest ? () => open(latest) : null;
      }
    }
    $("folder-settings").hidden = !view.supported;
    $("watch-folder").hidden = !!name;
    $("change-folder").hidden = !!view.coverage?.index_unavailable;
    $("folder-selected").hidden = $("folder-list").hidden = !name;
    $("folder-storage").textContent = name ? name + " · " + savedCopies(count, bytes) : "";
    const batch = rows.filter(r => r.bulk).map(r => r.job);
    $("folder-all").hidden = !batch.length;
    // Nobody opened these: they are seen, not reviewed.
    $("folder-all").textContent = batch.length === rows.length ? "Mark all as seen" : "Mark " + batch.length + " as seen";
    $("folder-all").onclick = () => refresh("all", {batch});
    paused = notice === "Checking paused";
    health(view.coverage, view.coverage?.scanning ? "" : notice);
    const c = view.coverage;
    $("folder-online").textContent = c?.scanning ? "" : onlineOnly(c);
    $("folder-online").hidden = !$("folder-online").textContent;
    const data = JSON.stringify([rows, choices, c?.online, c?.protected]);
    if (previous !== data) {
      previous = data;
      const labels = new Map(choices);
      const groups = [];
      if (c?.online) groups.push(groupNode(c.online, "Only online, not checked"));
      if (c?.protected) groups.push(groupNode(c.protected, "Password-protected, can’t be checked"));
      $("folder-rows").replaceChildren(...rows.map(r => rowNode(r, labels)), ...groups);
    }
    firstLook(view.first);
    if (view.next && !task) compare(view.next, false);
    else if (view.first?.next && !task) {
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
      if (((kind === "seen" || kind === "intentional") && review === args.job) || ((kind === "stop" || view.switched) && review)) back();
      if (ticket === revision) render(view);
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
    await listen("folder-progress", ({payload}) => health(payload));
    $("stop-folder").onclick = () => refresh("stop");
    $("folder-back").onclick = back;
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
  return {start, interrupt, close, choose, retry, refresh, get status() { return coverage(current, paused); }};
}
