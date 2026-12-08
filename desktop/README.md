# Attestory desktop app

A small app for Windows and macOS (Linux builds too) that checks the Excel
workbooks you're working on each time they're saved, with exactly the checks
the browser checker runs: the window loads
[`web/attestory-core.mjs`](../web/attestory-core.mjs), copied in unchanged
when the app is built. No Python is needed on the user's computer, and the
app uses no network. Attestory is free and open source.

Status: preview. Signed installers
([#123](https://github.com/attestory-hq/attestory/issues/123)) come next.

## What it checks

Only workbooks in use right now, in the app's locations:

- **Open in Excel.** Excel keeps a hidden lock file, `~$Model.xlsx`, next to
  a workbook while it's open. When one appears (or is already there when the
  app starts), the app copies the workbook as it is into its private
  `session/` folder. Each save is then checked once the saves stop: the
  saved workbook is compared with that copy, and every lint rule runs on it,
  in one result. Problems the workbook already had when it was opened show
  as notes. When the lock file goes, a save still settling is checked, then
  the copy is deleted and the workbook forgotten.
- **Saved by a program.** A `.xlsx` or `.xlsm` created or changed with no
  lock file (an AI agent, a script, a sync client) is linted once the write
  has settled. There is no earlier version to compare with, so the result
  says "Saved by a program, not open in Excel: checked on its own." It stays
  listed until 5 minutes after its last write, then it's forgotten. If Excel
  opens it meanwhile, it's treated as open in Excel from then on.

Nothing else is ever read or copied. The app watches its locations for file
events only: it lists folder names once at start-up to find lock files that
are already there, and never opens a workbook nothing touched.

**Locations.** By default: your Desktop, Documents and Downloads folders,
and every OneDrive or SharePoint folder synced to this computer (on Windows
`%OneDrive%`, `%OneDriveCommercial%`, `%OneDriveConsumer%` and the
`OneDrive…` folders in your user folder; on macOS
`~/Library/CloudStorage/OneDrive-*` and `~/OneDrive*`). Only folders that
exist are used, and a folder inside another location isn't added twice.
Add or remove locations in the window; "Use the usual locations" goes back
to the defaults, worked out again at each start.

**When.** A workbook is checked once its saves have stopped for the quiet
period (30 seconds by default, set in the window), so AutoSave on OneDrive
or SharePoint produces one check, not one every few seconds. Files still
being written or locked are read again shortly; a save still unreadable
after about 30 seconds shows as "Couldn't be checked" with the reason. When
the system says file events were lost (Windows does when many files change
at once, as when OneDrive syncs), the app looks for lock files again and
checks workbooks in use whose file changed.

**What you see.**

| Tray icon | Means |
|---|---|
| Gray grid, dot | No workbook in use, or paused |
| Amber grid, dot | Checking a save |
| Green grid, check mark | The latest checks passed |
| Red-orange grid, dot | A save needs a look, or couldn't be checked |

Hovering shows the status, workbook and time, for example
`Attestory — PASS • Q4_Forecast.xlsx • 4 Dec 2026, 14:02`. Clicking the icon
opens a list of the workbooks in use (open in Excel or saved by a program),
each with its latest result and a link to its report. Right-clicking opens
the menu: *Open Attestory*, *Open Latest Report*, *Pause Checking*, *Quit*.
Linux tray icons only have the menu.

A notification appears only when a save brings a new problem or a change
worth a look, one the check before didn't find. It names the file and the
first cell. A pass stays quiet, and so does a problem saved again.

**Reports** are standalone HTML pages that load nothing, opened in your
browser. They aren't signed.

**First run.** A small window says what the app does, lists the locations
(add or remove them), notes that macOS will ask permission for Desktop,
Documents and Downloads, and has a button that shows a first notification
(which is when macOS asks to allow them). It's shown once.

**In the background.** The checks run in the app's hidden window. On
macOS 14 and later the window's `backgroundThrottling` is `disabled`, so a
hidden window isn't slowed down; Tauri doesn't support that setting on
Windows and Linux, where the window holds a Web Lock instead, the
workaround Tauri suggests. If the window doesn't answer a check within
30 seconds, the app logs it, shows the workbook as "Couldn't be checked"
and asks once more.

On desktops without a tray (GNOME without the AppIndicator extension, for
example) the window shows at start-up and closing it quits. Launching
Attestory again shows the running app instead of starting a second one.

## Limits

- **Excel for the web**, and Excel on another computer, write no file on
  this one: nothing is checked until the synced file changes here, and then
  it's checked as saved by a program, on its own.
- **Workbooks outside the locations** aren't seen. Add their folder as a
  location. SharePoint libraries that OneDrive for Windows syncs into a
  folder named after your organization (not `OneDrive - …`) are one case.
- **Files opened from Teams or a browser** are usually downloaded to a
  temporary folder, or opened from the cloud with no local file: not in a
  location, so not checked.
- **Read-only opens.** Excel makes no lock file for a workbook opened
  read-only, so it isn't listed as open. It can't be saved in place either.
- **Two workbooks matching one shortened lock file.** Excel replaces the
  first two characters of a long name by `~$`. When that fits two workbooks
  in the same folder, neither is taken as open, and the log says so.
- **Sync clients are programs too.** When OneDrive downloads workbooks
  changed elsewhere, each one is checked as saved by a program, on its own,
  and listed for 5 minutes. Many at once (a first sync) means many checks.
- **Network folders** may report no file events on some systems; they
  aren't polled.
- **Linux** watches each folder of a location separately, and large trees
  can exceed the system's limit on watches.

## What it stores, and where

All in the app's private data folder:
`%APPDATA%\io.github.attestory-hq.attestory` on Windows,
`~/Library/Application Support/io.github.attestory-hq.attestory` on macOS,
`~/.local/share/io.github.attestory-hq.attestory` on Linux.

- `settings.json`: the locations (if you changed them), pause, the quiet
  period, and whether the first-run window was shown.
- `session/`: a copy of each workbook open in Excel, as it was opened.
  Deleted when the workbook closes; any left over (the app quit or crashed)
  is deleted at start-up.
- `reports/`: the newest 100 reports.

Nothing else: results live in memory while a workbook is in use, and there
is no history or list of workbooks. **Nothing inside the locations**: the
app reads workbooks; it never writes to them or next to them. **No
network**: the window's content security policy allows only the app's own
files and its connection to the app process, the app includes no network
or file-system plugin (a test checks this), and reports forbid loading
anything.

Upgrading from the preview: its tracked folders are added to the locations,
its receipts move to `reports/`, and its baselines (copies of every
workbook in the tracked folders) are deleted.

## Run it without installing

Every build also makes a file that runs from any folder you can write to
(Downloads, `%LOCALAPPDATA%`, `~/Applications`, `~/.local/bin`), with no
installer and no admin rights:

- **Windows:** `attestory-windows-x64.exe`. It uses WebView2, which comes
  with Windows 10 and 11.
- **macOS:** `Attestory-macos-universal.dmg`; drag the app anywhere, such as
  `~/Applications`. One file for Apple silicon and Intel Macs.
- **Linux:** `attestory-linux-x64.AppImage` or
  `attestory-linux-arm64.AppImage`; `chmod +x` it and run it.

They aren't signed yet (#123), so Windows and macOS warn the first time.

## Build it

You need [Node.js](https://nodejs.org/) 20 or newer, [Rust](https://rustup.rs/)
and, on Linux, the WebKitGTK libraries:

```sh
# Linux only
sudo apt-get install libwebkit2gtk-4.1-dev libgtk-3-dev \
  libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev

cd desktop
npm install
npm run dev     # run it
npm run build   # make an installer in src-tauri/target/release/bundle/
```

Both commands first copy `web/attestory-core.mjs` into `ui/vendor/`
(`npm run sync-core`); that copy isn't committed, so the app can't drift from
the browser checker. `cargo test` in `src-tauri/` and in `watcher/` runs the
app's own tests.

## How it's built

- `ui/`: the windows (plain HTML, CSS and JavaScript, no build step). The
  checks and the report come from the core; `ui/report.js` combines the
  comparison and the lint into one result. `app.js` runs checks (also while
  hidden) and shows the workbooks in use, `popover.*` is the tray's list,
  `welcome.*` the first-run window.
- `src-tauri/src/lib.rs`: settings, the windows and the tray.
- `src-tauri/src/checker.rs`: the background thread. It watches the
  locations for events, feeds the sources and the save pipeline, asks the
  window to check, and runs the tray, popover and notifications.
- `src-tauri/src/active.rs`: the workbooks in use, in memory: the copy each
  is compared with, the save being checked, the latest result, retries.
- `src-tauri/src/store.rs`: session copies, reports, and the migration
  from the preview.
- `watcher/`: no app or window, so it builds and is tested anywhere
  (`cargo test` in `watcher/`).
  - `src/lib.rs` decides when a saved file is ready to check (which events
    are saves, Excel's temporary and lock files, the quiet period, locked
    or half-written files). Its `attestory-watch-probe` runs it on one
    folder for `tests/test_desktop_excel_saves.py`, which replays the save
    sequences of Excel for Windows and Mac.
  - `src/sources.rs` decides which workbooks are in use: the
    `WorkbookSource` trait, `ExcelLockFiles`, `RecentWrites`, and the
    default locations.
- `src-tauri/icons/tray/`: the four tray icons, drawn by
  `node scripts/make-tray-icons.mjs`.

## Adding a source

A source says which workbooks are in use; everything else (reading,
copying, checking, the list, the tray, notifications) is the same for every
source. Today's are `ExcelLockFiles` (open in Excel) and `RecentWrites`
(saved by a program). Agent requests, pinned workbooks or asking Excel
directly would each be one more.

1. In `watcher/src/sources.rs`, implement `WorkbookSource`. Every method
   has a default that does nothing; implement those you need:
   - `start(locations, now)`: at start-up, when locations change and after
     lost events. Claim what is in use already, release what isn't. Never
     read workbooks here.
   - `on_event(event, now)`: each file event in the locations.
   - `on_saved(path, now)`: a workbook's save has settled and is about to
     be checked.
   - `tick(now)`: twice a second, for expiry.
   - `forget(path)`: the source holding a workbook let go of it; drop it.

   Each returns `Signal::Claim(Claim { path, label, baseline })` or
   `Signal::Release(path)`. `label` is shown next to the workbook.
   `baseline` is `Baseline::CopyNow { when }` (copy the workbook now and
   compare its saves with the copy; `when` finishes "Compared with the
   version …") or `Baseline::Alone { note }` (check each save on its own;
   `note` says why in the result).
2. Add it to `Sources::standard()`. The order is precedence: when two
   sources claim the same workbook, the one earlier in the list holds it,
   and when the holder releases it, every source forgets it.
3. Test it on its own with made-up events and times, as the tests at the
   end of `sources.rs` do, and with `Sources` to check how it combines with
   the others.

A source that needs to give its own earlier version (an agent request
saying what the workbook was before) would add a `Baseline` variant and
handle it in `src-tauri/src/active.rs`: that is the one place that turns a
claim into what a save is compared with.
