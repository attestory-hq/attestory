# Attestory desktop app

**Catch Excel mistakes before they become expensive.**

A small app for Windows and macOS (Linux builds too) that checks the Excel
workbooks you're working on each time they're saved, with exactly the checks
the browser checker runs: the window loads
[`web/attestory-core.mjs`](../web/attestory-core.mjs), copied in unchanged
when the app is built. No Python is needed on the user's computer, and the
app uses no network. Attestory is free and open source.

Status: preview. Signed installers
([#123](https://github.com/attestory-hq/attestory/issues/123)) come next.
Maintainers publish and verify public desktop assets in
[Desktop preview releases](../docs/DESKTOP_RELEASES.md).

## Install the preview

Download the [Windows or Mac installer](https://github.com/attestory-hq/attestory/releases/tag/desktop-v0.1.0).
These builds are unsigned. Windows may show an unknown publisher warning
and macOS may block the first launch. If you cannot verify the download
or your device requires signed software, use the
[browser checker](https://attestory-hq.github.io/attestory/).

On first launch, select a folder where you keep workbooks. Open a workbook
in that folder in Excel and save it to see the check result.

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
- **Sent by an agent.** An AI agent or script that ran
  `attestory notify edited.xlsx --before original.xlsx --source claude`
  (or `attestory.notify_app`) left a request in the app's `inbox/` folder.
  The app copies `before` into `session/` at once, then checks the edited
  workbook straight away, wherever it is, compared with that copy and with
  the change list if one was sent ("Edited by claude"). Without `--before`
  it's checked on its own. It stays listed until 5 minutes after the request
  or its last write. A request about a workbook already listed as saved by a
  program turns that entry into the comparison; a workbook open in Excel
  stays compared with the version as opened, and if Excel lets go of it
  within the request's 5 minutes (it was just being closed), the edit is
  then compared with `before`. See
  [Agents and scripts](#agents-and-scripts).
- **Pinned.** The few workbooks you care about most, wherever they are. See
  [Pinned workbooks](#pinned-workbooks).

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
opens a list of the workbooks in use: pinned ones first, then those open
in Excel, sent by an agent or saved by a program, each with its latest
result, a link to its report, and Pin or Unpin. Right-clicking opens
the menu: *Open Attestory*, *Open Latest Report*, *Pause Checking*, *Quit*.
Linux tray icons only have the menu.

A notification appears only when a save brings a new problem or a change
worth a look, one the check before didn't find. It names the file and the
first cell. A pass stays quiet, and so does a problem saved again. With
"Only alert me about pinned workbooks" on (off by default), the tray colour
and notifications follow pinned workbooks only; the others are still
checked and listed.

## Pinned workbooks

Pin a workbook with **Pin** on its row in the window or the popover, by
dropping it onto the window, or with `--pin <path>` (see below). Pinning is
free and needs no setup.

- **Checked whenever it changes**, open or not, in a location or not. The
  app watches the workbook's folder (without its subfolders) for that file
  and its lock file only.
- **Against the last version that passed.** When you pin it, its current
  version becomes the baseline, kept in `pinned/`. Each save is linted and
  compared with the baseline. A save whose comparison passes becomes the
  new baseline; one that fails or can't be fully checked never does.
  **Reset baseline** accepts the current version as it is.
- **Open in Excel**, it's compared with the version as opened, as any open
  workbook. If the baseline is a different version (it was edited since it
  last passed), it's also compared with the baseline, and the row shows both
  results, each with its report. When they're the same version, one
  comparison does for both. Edited by an agent with `attestory notify`, the
  same.
- **Renamed** in the same folder (the old name disappears and a workbook
  with the same content appears within 5 seconds), the pin and its baseline
  follow. **Deleted** or moved elsewhere, it's shown as "Pinned • not
  found" and stays pinned; when it's back, it's checked against the
  baseline.
- **Unpin** deletes its baseline.

**From the command line or a file manager:** `attestory-desktop --pin
<path>` pins a workbook and `--check <path>` shows the window and checks it
on its own. Paths may be relative to the current folder. When the app is
already running, the new launch hands its arguments to it and exits.

**Not yet: "Pin in Attestory" and "Check with Attestory" in Explorer and
Finder.** The app handles the arguments those menu items would pass, but
adding the items needs work that can't be done or tested here:

- *Windows:* the classic menu ("Show more options" on Windows 11) takes
  per-user registry keys under
  `HKCU\Software\Classes\SystemFileAssociations\.xlsx\shell` (and `.xlsm`)
  whose command runs `"<path to attestory-desktop.exe>" --pin "%1"`. They'd
  be written by the NSIS installer (a `bundle.windows.nsis.installerHooks`
  script) and the MSI (a WiX fragment), removed on uninstall, and by the
  portable `.exe` itself on first run, since it has no installer. The
  top-level Windows 11 menu needs an `IExplorerCommand` handler in a signed
  MSIX (sparse) package, so it waits for signing
  ([#123](https://github.com/attestory-hq/attestory/issues/123)).
- *macOS:* Finder has no menu entries that only need a plist. A Quick Action
  would run `open -n -a Attestory --args --pin "$f"` (a second launch,
  which hands the arguments over through the single-instance plugin's local
  socket). It would have to be built as an Automator workflow or Shortcut,
  installed in `~/Library/Services` by the app or the `.dmg`, and tested on
  a signed build, because Gatekeeper and the folder permissions apply to it.
  A Finder Sync extension would be the native route; Tauri doesn't build app
  extensions.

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

## Agents and scripts

`attestory notify` (from the Python package) checks an edit the way
`attestory compare` does, prints the result with the same exit codes, and,
when this app is running, tells it about the edit:

```sh
cp Model.xlsx /tmp/Model-before.xlsx   # before editing
# … the agent edits and saves Model.xlsx …
attestory notify Model.xlsx --before /tmp/Model-before.xlsx --source claude
```

There is no socket and no network: the two share a folder.

- The app writes `app-running.json` (time and version) every 30 seconds
  and deletes it when you quit. `notify` writes a request only if that
  file is under 90 seconds old; otherwise it prints "The Attestory app
  isn't running: nothing sent."
- A request is one JSON file in `inbox/`, written under a hidden name and
  renamed when complete ([format](../docs/JSON.md#desktop-app-request)).
  The app reads the inbox on file events and every 2 seconds, deletes each
  request it uses, and moves one it can't use to `inbox/rejected/` with the
  reason in a `.reason.txt` file (the newest 50 are kept). Requests over 10
  minutes old are rejected, so a request left by an app that crashed isn't
  acted on much later.
- `ATTESTORY_APP_DIR` sets the app's data folder, for both the app and
  `notify` (tests use it).

## What it stores, and where

All in the app's private data folder (or `ATTESTORY_APP_DIR` when set):
`%APPDATA%\io.github.attestory-hq.attestory` on Windows,
`~/Library/Application Support/io.github.attestory-hq.attestory` on macOS,
`$XDG_DATA_HOME/io.github.attestory-hq.attestory` (by default
`~/.local/share/io.github.attestory-hq.attestory`) on Linux. This is
Tauri's `app_data_dir` for the app's identifier,
`io.github.attestory-hq.attestory`.

- `settings.json`: the locations (if you changed them), pause, the quiet
  period, the pinned workbooks, "Only alert me about pinned workbooks", and
  whether the first-run window was shown.
- `session/`: a copy of each workbook open in Excel, as it was opened, and
  of each `before` an agent sent. Deleted when the workbook is forgotten;
  any left over (the app quit or crashed) is deleted at start-up.
- `reports/`: the newest 100 reports.
- `inbox/`: requests from `attestory notify`, deleted once read;
  `inbox/rejected/` keeps the newest 50 that couldn't be used, with why.
- `app-running.json`: the heartbeat `notify` reads.
- `pinned/`: each pinned workbook's baseline (the last version that
  passed) and `index.json` saying which is whose. Kept across restarts;
  deleted when you unpin it.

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

Look for a [desktop preview on the releases page](https://github.com/attestory-hq/attestory/releases?q=desktop&expanded=true).
The current preview, [desktop-v0.1.0](https://github.com/attestory-hq/attestory/releases/tag/desktop-v0.1.0),
includes direct downloads for [Windows](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/attestory-windows-x64.exe),
[Mac](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/Attestory-macos-universal.dmg),
and [all desktop assets](https://github.com/attestory-hq/attestory/releases/tag/desktop-v0.1.0).
The [SHA-256 list](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/SHA256SUMS.txt)
covers the published assets. You can also [build it locally](#build-it).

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
    default locations. `src/requests.rs` is `AgentRequests`: reading,
    checking and rejecting inbox requests, and the heartbeat. `src/pins.rs`
    is `PinnedFiles`: pinned workbooks, their renames and disappearances.
- `src-tauri/icons/tray/`: the four tray icons, drawn by
  the [shared artwork generator](../CONTRIBUTING.md#regenerate-the-logo-and-checker-images).

## Adding a source

A source says which workbooks are in use; everything else (reading,
copying, checking, the list, the tray, notifications) is the same for every
source. Today's are `ExcelLockFiles` (open in Excel), `AgentRequests`
(sent by an agent, `requests.rs`), `PinnedFiles` (`pins.rs`) and
`RecentWrites` (saved by a program). Asking Excel directly would be one
more.

1. In `watcher/src/sources.rs`, implement `WorkbookSource`. Every method
   has a default that does nothing; implement those you need:
   - `start(scope, now)`: at start-up, when locations or pins change and
     after lost events. `scope` has the locations and the pinned
     workbooks. Claim what is in use already, release what isn't. Never
     read workbooks here that nothing touched.
   - `on_event(event, now)`: each file event in the locations.
   - `on_saved(path, now)`: a workbook's save has settled and is about to
     be checked.
   - `tick(now)`: twice a second, for expiry.
   - `forget(path)`: the source holding a workbook let go of it; drop it.
   - `waits_its_turn()`: `true` if a claim refused because an earlier
     source holds the workbook should take over when that one lets go,
     instead of being forgotten (agent requests: an edit sent while Excel
     was closing the workbook).

   Each returns `Signal::Claim(Claim { path, label, baseline, check_now })`
   or `Signal::Release(path)`. `label` is shown next to the workbook.
   `baseline` is one of:
   - `Baseline::CopyNow { when }`: copy the workbook now and compare its
     saves with the copy; `when` finishes "Compared with the version …".
   - `Baseline::Earlier { before, when, change_list, request }`: copy
     another file now (the version before an edit) and compare with it,
     and with the change list (JSON) if there is one. `request` tells
     requests about the same files apart, so each is copied afresh.
   - `Baseline::Alone { note }`: check each save on its own; `note` says
     why in the result.
   - `Baseline::Pinned`: compare with the pinned baseline the app keeps.

   A source may also return `Signal::Moved { from, to }` when a workbook it
   holds was renamed: what's known about it carries over.

   `check_now` checks the workbook at once, without waiting for a save
   event, even outside the locations.
2. Add it to `Sources::standard()`. The order is precedence: when two
   sources claim the same workbook, the one earlier in the list holds it,
   and when the holder releases it, every source forgets it.
3. Test it on its own with made-up events and times, as the tests at the
   end of `sources.rs` do, and with `Sources` to check how it combines with
   the others.

`src-tauri/src/active.rs` is the one place that turns a claim into what a
save is compared with; a new kind of baseline is handled there.

## Manual test checklist

On a real Windows PC and Mac with Excel. Set the quiet period to 5 seconds
in the window first.

1. **First run.** The welcome window lists Desktop, Documents, Downloads
   and OneDrive; on a Mac, the folder permission prompts appear. "Turn on
   notifications" shows one. It doesn't come back at the next start. The
   tray icon is gray: "no workbook in use".
2. **A local workbook** in Documents: opening it lists it as "Open in
   Excel" with a copy in `session/`. Typing a number over a formula and
   saving turns the icon red and notifies with the file and the cell; the
   report says "Compared with the version as it was when Excel opened it".
   Saving again unchanged: no notification. Undo and save: green, quiet.
   Closing it removes it and its copy.
3. **A OneDrive workbook with AutoSave**: one check after you stop typing,
   not one per AutoSave. Note whether Excel makes a `~$` file there; if
   not, it shows as "Saved by a program".
4. **A long file name** (100+ characters): still "Open in Excel". Two
   names that differ only in their first two characters: neither is listed,
   and the log says why.
5. **A read-only open**: not listed (Excel makes no lock file).
6. **Two `Budget.xlsx` in different folders**: two rows, two copies; each
   turns red, and leaves, on its own.
7. **Open before the app starts**: listed at once, "Compared with the
   version open in Excel when Attestory started". Leftover session copies
   from a crash are gone after the next start.
8. **A script writes a new `.xlsx`** on the Desktop: "Saved by a program",
   linted, with the note "checked on its own" and a notification if it has
   a problem. Five minutes after its last write it leaves the list.
9. **An agent: copy, edit, notify.** With the app running, in a terminal:
   1. `cp Model.xlsx /tmp/Model-before.xlsx`
   2. Edit `Model.xlsx` with a script (type a number over a formula) and
      save it.
   3. `attestory notify Model.xlsx --before /tmp/Model-before.xlsx --source claude`
      prints FAIL with the cell, exits 1, and ends with "Sent to the
      Attestory app."
   4. Delete `/tmp/Model-before.xlsx` straight away.

   Within about 2 seconds the app lists `Model.xlsx` as "Edited by claude"
   with a red result and a notification naming the cell; the report says
   "Compared with the version before the edit, as claude sent it". The
   inbox is empty, and the copy of "before" is in `session/`. Add
   `--change-list requests.yaml`: the report has a "Requested changes"
   section. Run it on a workbook already listed as "Saved by a program":
   the same row becomes "Edited by claude", not a second one. Five minutes
   later the row is gone. Quit the app from the tray, then run `notify`
   again: "The Attestory app isn't running: nothing sent." Put a file
   `bad.json` containing `{}` in `inbox/`: within 2 seconds it's in
   `inbox/rejected/` with `bad.json.reason.txt`.
10. **Pinned.** Drop a workbook from a folder that isn't a location (a USB
    drive, say) onto the window: it's listed first as "Pinned", in the
    popover's Pinned section too. Without opening it, have a script type a
    number over a formula: red, a notification, "Compared with the last
    version that passed". Fix it: green, and the baseline date moves.
    Open it in Excel, edit and save: compared with the version as opened.
    Save once more after an earlier failed save: the row shows the second
    result "Against the last version that passed". Rename it in Explorer or
    Finder: still pinned under the new name. Delete it: "Pinned • not
    found" after 5 seconds; put it back: checked again. "Reset baseline"
    clears its results. Turn on "Only alert me about pinned workbooks", then
    break an unpinned open workbook: no notification, and the tray follows
    the pinned ones only. Run `attestory-desktop --pin other.xlsx` while the
    app runs: it's pinned, and the second launch exits.
