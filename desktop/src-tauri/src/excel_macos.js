// JavaScript for Automation. Resolve only running processes and target
// their PIDs so a quit between enumeration and the query can't open Excel.
ObjC.import("AppKit");

function run(args) {
  const target = args && args.length === 3 ? args : null;
  const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier("com.microsoft.Excel");
  const front = $.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;
  const instances = [];
  for (let i = 0; i < apps.count; i++) {
    const app = apps.objectAtIndex(i);
    const pid = app.processIdentifier;
    const instance = {pid, front: pid === front, books: null};
    try {
      const excel = Application(pid);
      // Excel 2016 can return null after the last window closes. Confirm
      // the count before treating an automation failure as a close.
      const inventory = excel.workbooks();
      const books = inventory === null && excel.workbooks.length === 0 ? [] : inventory;
      let active = null;
      try { active = excel.activeWorkbook.name(); } catch (_) { /* No active window. */ }
      instance.books = books.map(book => {
        const name = book.name();
        const full = book.fullName();
        let location = !full || full === name ? "" : String(full);
        if (location.includes("://")) {
          // Some synced workbooks expose a local directory alongside the URL.
          try {
            const folder = String(book.path());
            if (folder.startsWith("/") && !name.includes("/")) location = folder.replace(/\/$/, "") + "/" + name;
          } catch (_) { /* Keep the URL for the explanation. */ }
        }
        // Arguments are data, never an Excel formula or part of the script.
        if (target && location === target[0]) {
          const sheet = book.worksheets.byName(target[1]);
          if (sheet.name() !== target[1]) throw Error("Worksheet unavailable");
          // A hidden sheet stays hidden: say so instead.
          let visible = "sheet visible";
          try { visible = String(sheet.visible()); } catch (_) { /* Older dictionaries omit this. */ }
          if (visible !== "sheet visible" && visible !== "true") return {hidden: true};
          const cell = sheet.ranges.byName(target[2]);
          excel.goto({reference: cell, scroll: true});
          excel.activate();
          return {selected: true};
        }
        let read_only = false;
        try { read_only = book.readOnly(); } catch (_) { /* Older dictionaries omit this. */ }
        return {name, location, active: name === active, read_only};
      });
    } catch (_) {
      // Busy or denied. Keep the previous rows for this process and retry.
    }
    if (target && instance.books && instance.books.some(b => b.selected)) return "selected";
    if (target && instance.books && instance.books.some(b => b.hidden)) return "hidden";
    instances.push(instance);
  }
  return target ? "missing" : JSON.stringify(instances);
}
