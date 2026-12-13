# Attestory desktop app

**Catch Excel mistakes before they become expensive.**

A small app for Windows, macOS and Linux that checks the Excel
workbooks you have open each time they are saved. Large workbooks use a
limited streaming check. For full checks, the app loads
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

The instructions below describe the source build. The downloadable preview
predates automatic discovery.

## What it checks

Open Attestory and your spreadsheet app in either order. Use Excel on
Windows or macOS and LibreOffice Calc on Linux. The workbook list shows
the active workbook first and includes read-only workbooks. A new
workbook says “Waiting for first save” until you save it. Attestory checks
the first readable saved version of each .xlsx or .xlsm immediately and
compares later saves with the previous completed check when still available. Existing findings appear in the
opening report without a new-problem notification. Checks exclude edits
still in Excel's memory.

Attestory reads running Excel instances through COM on Windows and Apple
Events on macOS. Allow Automation access to Microsoft Excel on the Mac.
Attestory polls file size and modification time for discovered paths.
For OneDrive, it uses local paths reported by Excel and can also map cloud
URLs through the sync provider's registered mounts on Windows. If
there is no matching copy, the workbook remains listed with an explanation.
“Couldn’t connect to Excel” means the list may be stale while Attestory
retries.

The desktop app only checks workbooks reported open by the spreadsheet
application. No folder selection, recursive scanning, pinning, manual file
selection or agent inbox is involved. Closing a workbook cancels pending
checks, including saves still waiting for the quiet period. Wait for the
result before closing if you need the last save checked. If the connection
to Excel is lost, its last reported list may be stale. Checks pause until discovery recovers.

The app automatically waits for saves to settle (30 seconds by default).
Pause or resume from the menu bar or system tray. Closing the window keeps the app in the menu bar. Use
Quit Attestory to stop it. Set `ATTESTORY_APP_DIR` to an isolated directory
for development settings.

## Reviewing a save

Select **Review** in the window or menu bar. The opening check lists existing
findings. Later checks separate new and resolved issues, existing issues
and other edits. Expand a group to see its cells. The full checker report
keeps the original findings and coverage. A resolved issue means a lint
rule ran again and no longer reported that location. A change in layout
can move a finding to another address.

**Mark as intentional** hides a finding from the active count for the current
workbook session. Restore it from the Intentional section, or change the
affected cell to have it reviewed again. The session history shows up to
20 check summaries. Only new blocking findings from full comparisons
trigger notifications. Large-workbook checks have a separate limited report.

**Go to cell** uses Excel Automation on macOS and targets an already open
workbook by path. **Menu bar → Launch at login** is opt-in.
It registers the current executable in the user's LaunchAgents directory
and starts it in the menu bar. Turn it off before moving or removing the app.
For a lasting login item enable it from an installed app, since development
builds can be replaced or cleaned.

## Memory and coverage

The desktop app queues paths and checks one workbook at a time. New reports
and comparison data stay in memory. Closing a workbook drops its session.
Older builds may have left reports on disk. A restart, window reload or
cache eviction can leave a workbook without a comparison baseline. In that
case the next report says that it checked the current version on its own.

- Up to 10 MiB compressed and 20 MiB of declared XML, the shared browser
  checker runs. The app stores compact cell data (including values and
  formulas) and lint finding identities, up to 24 MiB across workbooks.
  Reports have a separate 8 MiB budget.
- Above either threshold, **Limited check** streams worksheets in Rust.
  It counts saved errors and compares cell fingerprints by address. It
  highlights replaced and removed formulas. It reuses sheets whose compressed
  bytes and shared string table match. It does not run dependency analysis,
  expand shared formulas or perform the full audit. Moving rows, columns or
  sheets can look like edits. At most 80 examples appear in the report.
- Streaming retains up to one million populated cells across 32 workbooks.
  A workbook exceeding one million cells or shared strings, 512 worksheets,
  4,096 ZIP entries or 512 MiB of declared XML stops with a coverage message.
  These are cache and input limits. Peak process memory also includes the
  WebView, parsing, temporary buffers and the current analysis.

Run the synthetic benchmark from `desktop/src-tauri` with
`cargo test large_workbook_benchmark -- --ignored --nocapture`.

## Build it

You need [Node.js](https://nodejs.org/) 20 or newer, [Rust](https://rustup.rs/)
and, on Linux, the WebKitGTK libraries:

```sh
# Linux only
sudo apt-get install libwebkit2gtk-4.1-dev libgtk-3-dev \
  libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev

cd desktop
npm ci
npm run dev     # run it
npm run build   # make an installer in src-tauri/target/release/bundle/
```

Both commands first copy `web/attestory-core.mjs` into `ui/vendor/`
(`npm run sync-core`); that copy isn't committed, so the app can't drift from
the browser checker. `cargo test` in `src-tauri/` and in `watcher/` runs the
app's own tests.

On macOS install Xcode Command Line Tools. No Python sidecar is needed.
For an isolated run from `desktop/` use
`ATTESTORY_APP_DIR="$(mktemp -d)" npm run dev`. The raw
`npm run tauri dev` command requires running `npm run sync-core` first.

## Manual test checklist

Allow 30 seconds after saving for the default quiet period, then wait for checking to finish.

### Excel on Windows and macOS, LibreOffice Calc on Linux

1. Open an .xlsx in an arbitrary folder. Launch Attestory. Verify it appears
   within five seconds and gets a report before saving. Reverse the order.
2. Open another workbook. Switch between them and back to Attestory. Check
   the active row, save an edit, wait for one recheck, then close one.
3. Repeat with separate Excel processes and identical names in different
   folders. Verify independent results. Restart Excel and check recovery.
4. Save a new Book1 under a different name. Verify one row throughout.
   Check a read-only file, synced OneDrive AutoSave and a cloud-only URL.
5. Close all workbooks. Save a file from another program. Verify the list
   stays empty. Check that a blocked Excel connection shows a warning.
6. On macOS, deny Automation permission and check the warning. Enable
   access in System Settings → Privacy & Security → Automation and retry.
