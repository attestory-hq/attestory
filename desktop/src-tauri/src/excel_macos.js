// JavaScript for Automation. Resolve only running processes and target
// their PIDs so a quit between enumeration and the query can't open Excel.
ObjC.import("AppKit");

function run() {
  const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier("com.microsoft.Excel");
  const front = $.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;
  const instances = [];
  for (let i = 0; i < apps.count; i++) {
    const app = apps.objectAtIndex(i);
    const pid = app.processIdentifier;
    const instance = {pid, front: pid === front, books: null};
    try {
      const excel = Application(pid);
      const books = excel.workbooks();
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
        let read_only = false;
        try { read_only = book.readOnly(); } catch (_) { /* Older dictionaries omit this. */ }
        return {name, location, active: name === active, read_only};
      });
    } catch (_) {
      // Busy or denied. Keep the previous rows for this process and retry.
    }
    instances.push(instance);
  }
  return JSON.stringify(instances);
}
