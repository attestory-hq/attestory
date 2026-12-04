# Attestory desktop app

A small app for Windows and macOS (Linux builds too) that checks saved Excel
workbooks with exactly the checks the browser checker runs: the window loads
[`web/attestory-core.mjs`](../web/attestory-core.mjs), copied in unchanged
when the app is built. No Python is needed on the user's computer, and the
app uses no network.

Status: first version ([#119](https://github.com/attestory-hq/attestory/issues/119)).
It checks two workbooks you choose, lists the workbooks in tracked folders,
and lives in the menu bar or system tray. Checking every save automatically
comes next ([#120](https://github.com/attestory-hq/attestory/issues/120)),
then notifications ([#121](https://github.com/attestory-hq/attestory/issues/121)),
first-run setup ([#122](https://github.com/attestory-hq/attestory/issues/122))
and signed installers ([#123](https://github.com/attestory-hq/attestory/issues/123)).

## What it stores, and where

- **Settings** (the tracked folders and whether each is paused) in the app's
  private data folder: `%APPDATA%\io.github.attestory-hq.attestory` on
  Windows, `~/Library/Application Support/io.github.attestory-hq.attestory`
  on macOS, `~/.local/share/io.github.attestory-hq.attestory` on Linux.
- **Nothing inside tracked folders.** The app reads workbooks; it never
  writes next to them.
- **No network.** The window's content security policy allows only the app's
  own files and its connection to the app process, and the app includes no
  network plugin.

## Download it

Get it from the
[Attestory desktop 0.1.0 (preview) release](https://github.com/attestory-hq/attestory/releases/tag/desktop-v0.1.0)
([all desktop releases](https://github.com/attestory-hq/attestory/releases?q=desktop&expanded=true)):

- **Windows:** `attestory-windows-x64.exe` runs from any folder, with no
  installer and no admin rights. To install it instead, use the file ending
  in `-setup.exe` (or the `.msi`).
- **macOS:** `Attestory-macos-universal.dmg` (Apple silicon and Intel Macs).
  Drag the app anywhere, such as `~/Applications`; no admin rights needed.
- **Linux:** `attestory-linux-x64.AppImage` or `attestory-linux-arm64.AppImage`:
  `chmod +x` it and run it. On Debian and Ubuntu you can install the `.deb` instead.

**These preview builds aren't signed yet**, so your computer warns you the
first time you open the app:

- **Windows:** on "Windows protected your PC", click **More info**, then
  **Run anyway**.
- **macOS:** open the app once and close the warning, then go to
  **System Settings → Privacy & Security**, scroll down and click
  **Open Anyway**.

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
the browser checker. `cargo test` in `src-tauri/` runs the app's own tests.

## How it's built

- `ui/`: the window (plain HTML, CSS and JavaScript, no build step). The
  checks and the report come from the core; the window only displays them.
- `src-tauri/src/lib.rs`: the app process. It keeps the settings, lists
  workbooks in tracked folders (skipping Excel's `~$` temporary files and
  hidden folders), reads a workbook the user chose, and runs the tray icon.
  Closing the window keeps the app in the tray; quit from the tray menu.
- `src-tauri/icons/source.png`: the icon all sizes are made from
  (`npx tauri icon src-tauri/icons/source.png`).
