# Attestory desktop app

A small app for Windows and macOS (Linux builds too) that checks saved Excel
workbooks with exactly the checks the browser checker runs: the window loads
[`web/attestory-core.mjs`](../web/attestory-core.mjs), copied in unchanged
when the app is built. No Python is needed on the user's computer, and the
app uses no network.

Status: preview. It watches the folders you track and checks every saved
workbook automatically ([#120](https://github.com/attestory-hq/attestory/issues/120)),
shows the result in the menu bar or system tray and as a notification when
something needs a look ([#121](https://github.com/attestory-hq/attestory/issues/121)),
and still checks any two workbooks you choose. First-run setup
([#122](https://github.com/attestory-hq/attestory/issues/122)) and signed
installers ([#123](https://github.com/attestory-hq/attestory/issues/123)) come next.

## How checking on save works

- **When.** A workbook is checked once its saves have stopped for the quiet
  period (30 seconds by default, set in the window), so AutoSave on OneDrive
  or SharePoint produces one check, not one every few seconds. When Excel
  closes the workbook (its `~$` lock file goes away) the check runs at once.
  Files still being written or locked are read again shortly; Excel's
  temporary and lock files are never checked, and neither are changes to a
  file's dates, permissions or tags. A save still unreadable after about 30
  seconds, or too large, shows as "Couldn't check" with the reason, and a
  notification.
- **When something is missed.** When the system says file events were lost
  (Windows does when many files change at once, as when OneDrive syncs), the
  app looks at the tracked folders again and checks every workbook that
  changed. A tracked folder that goes away (a drive unplugged, a network
  share offline) is listed as "Not found" in the window and the tray's hover
  text, and is watched again, and caught up, within 5 seconds of being back.
  Limit: some systems report no file events for network folders, and they
  aren't polled, so saves there may go unchecked until the app restarts.
- **Against what.** The first version the app sees becomes the workbook's
  baseline. A save that passes becomes the new baseline. A save that fails,
  or can't be fully checked, never does: it stays flagged until you approve
  it (window, tray menu or popover), and approval only works while the file
  is still exactly the version that was checked. Undoing the edit clears the
  flag. Renaming a workbook inside a tracked folder keeps its baseline.
- **Which checks.** The same file the browser checker runs,
  `web/attestory-core.mjs`. The app side only decides when to check and
  stores the results; the window runs the checks, even while hidden.
- **What you see.**

  | Tray icon | Means |
  |---|---|
  | Gray grid, dot | Watching (or paused); nothing to report |
  | Amber grid, dot | Checking a save |
  | Green grid, check mark | The latest check passed |
  | Red-orange grid, dot | A save needs a look; it isn't the baseline until approved |

  Hovering shows the status, workbook and time, for example
  `Attestory — PASS • Q4_Forecast.xlsx • 4 Dec 2026, 14:02`.
  Clicking the icon opens a small summary with the receipt; right-clicking
  opens the menu: *Open Latest Audit Receipt*, *Approve Current Version*,
  *Pause Watching*, *Quit*. Linux tray icons only have the menu. A failed
  check also shows a notification; a pass stays quiet.
- **Receipts** are standalone HTML pages that load nothing, opened in your
  browser. They aren't signed.

On desktops without a tray (GNOME without the AppIndicator extension, for
example) the app still watches and notifies; closing its window quits it
only if the tray icon couldn't be created at all. Launching Attestory again
shows the running app instead of starting a second one.

## What it stores, and where

- **Settings** (the tracked folders, whether each is paused, the quiet period) in the app's
  private data folder: `%APPDATA%\io.github.attestory-hq.attestory` on
  Windows, `~/Library/Application Support/io.github.attestory-hq.attestory`
  on macOS, `~/.local/share/io.github.attestory-hq.attestory` on Linux.
- **Baselines, results and receipts** in `watch/` in the same folder: one
  copy of each tracked workbook's baseline, and the newest 500 receipts.
  Removing a folder from the list deletes its workbooks' baselines.
- **Nothing inside tracked folders.** The app reads workbooks; it never
  writes to them or next to them.
- **No network.** The window's content security policy allows only the app's
  own files and its connection to the app process, the app includes no
  network plugin, and receipts forbid loading anything.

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
the browser checker. `cargo test` in `src-tauri/` and in `watcher/` runs the app's own tests.

## How it's built

- `ui/`: the window (plain HTML, CSS and JavaScript, no build step). The
  checks and the report come from the core; the window only displays them.
- `ui/receipt.js`: the receipt, shown in the window and saved as a page.
  `ui/popover.*`: the summary that opens from the tray icon.
- `src-tauri/src/lib.rs`: the app process. It keeps the settings, lists
  workbooks in tracked folders (skipping Excel's `~$` temporary files and
  hidden folders), reads a workbook the user chose, and runs the tray icon.
  Closing the window keeps the app in the tray; quit from the tray menu.
- `src-tauri/src/checker.rs`: watching folders, asking the window to check a
  save, and the tray, popover and notifications. `store.rs` keeps baselines
  and results.
- `watcher/`: decides when a saved file is ready to check (which events are
  saves, Excel's temporary and lock files, the quiet period, locked or
  half-written files), with no app or window, so it builds and is tested
  anywhere (`cargo test` in `watcher/`). Its `attestory-watch-probe` runs it
  on one folder for `tests/test_desktop_excel_saves.py`, which replays the
  save sequences of Excel for Windows and Mac with plain file operations.
- `src-tauri/icons/tray/`: the four tray icons, built into the app; drawn by
  `node scripts/make-tray-icons.mjs`.
- `src-tauri/icons/source.png`: the icon all sizes are made from
  (`npx tauri icon src-tauri/icons/source.png`).
