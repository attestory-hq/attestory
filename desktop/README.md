# Attestory desktop app

**Catch Excel mistakes before they become expensive.**

A small app for Windows and macOS that checks the Excel workbooks you
have open each time they are saved. Large workbooks use a
limited streaming check. For full checks, the app loads
[`web/attestory-core.mjs`](../web/attestory-core.mjs), copied in unchanged
when the app is built. No Python is needed on the user's computer, and the
app uses no network. Attestory is free and open source.

Status: preview. Signed installers
([#123](https://github.com/attestory-hq/attestory/issues/123)) come next.
Maintainers publish and verify public desktop assets in
[Desktop preview releases](../docs/DESKTOP_RELEASES.md).

## Install the preview

- **Windows:** download [`attestory-windows-x64.exe`](https://github.com/attestory-hq/attestory/releases/download/desktop-windows-v0.5.0/attestory-windows-x64.exe)
  ([release](https://github.com/attestory-hq/attestory/releases/tag/desktop-windows-v0.5.0)).
  It runs without installing or admin rights.
- **Mac:** download [`Attestory-macos-universal.dmg`](https://github.com/attestory-hq/attestory/releases/download/desktop-macos-v0.5.0/Attestory-macos-universal.dmg)
  ([release](https://github.com/attestory-hq/attestory/releases/tag/desktop-macos-v0.5.0)),
  for Apple silicon and Intel Macs, and drag the app anywhere, such as `~/Applications`.

These builds are unsigned, so your computer warns you the first time you open the app:

- **Windows:** on "Windows protected your PC", click **More info**, then **Run anyway**.
- **Mac:** open the app once and close the warning, then go to
  **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.

Each release has a `.sha256` file with each download's SHA-256 checksum.
If you cannot verify the download or your device requires signed software,
use the [browser checker](https://getattestory.com/).

## What it checks

Open Attestory and Excel in either order. (Built from source on Linux, it
works with LibreOffice Calc; no Linux package is offered in this preview.)
The workbook list shows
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
Excel refuses these calls while someone types in a cell or a dialog is
open. A short silence changes nothing on screen: the list stays as Excel last
gave it. After 30 seconds without an answer, one line says “Excel isn’t
answering. Attestory will try again.” and the tray icon is no longer green,
because saves of open workbooks aren't seen until Excel answers. On the Mac
the line also points to Automation access. With nothing else to say, the
heading says "Waiting for Excel"; the folder's own progress and problems
still come first, since the folder is still checked.

The heading says what needs you, in this order: possible mistakes ("2
spreadsheets to check"), "Checking paused", "Checking 500 spreadsheets"
during the first look, "Can’t reach Clients" when the folder can't be
reached (the line below only says what to do: choose it again with Change
folder in Settings if it was moved or renamed), then "Some checks couldn’t finish" only for a real failure: a
comparison or first-look check that failed or stopped halfway, a file that
can't be read, or a saved list that can't be opened. After those come "2
spreadsheets waiting to be checked" for saved changes in the folder due to
be compared (15 seconds after the last save, or once the spreadsheet is
closed in Excel; while it is open in Excel, Excel's own row speaks for it)
and not compared yet, "Waiting for Excel",
and "Waiting for a save" for a spreadsheet open in Excel not saved since it
was opened. While the first inventory is pending, the app says "Looking for
open spreadsheets…". A spreadsheet without a supported local copy is marked
as unchecked. When no file in a nonempty folder can be checked, both windows
say so and explain why. With partial coverage, the list identifies files
that are only online, password-protected or too large. Files over the 500-file limit have their own line, "30
spreadsheets aren’t watched", apart from the files that weren't checked. The
heading and the line under it always read the same counts. A spreadsheet
open in Excel that the folder also flags has one row and counts once: Excel's
row when Excel's own check found a possible mistake, the folder's otherwise.
A spreadsheet the first look lists counts once too, also when a later save
finds another possible mistake. Once Excel has checked it, Excel's row
speaks for it, with its full check, in the window and the tray alike.
The window shows nothing until it knows whether setup or the list comes first.

By default, the app checks workbooks reported open by the spreadsheet
application. Windows and macOS can also watch one folder. When an observed workbook closes, Attestory compares its last observed size
and modification time with the file on disk once more. A changed or pending
save skips the quiet period. A check already running can finish. A workbook
opened and closed between discovery polls may never be seen. Files changed
without a size or timestamp change cannot be distinguished by polling.
Wait for a completed result before sending a critical file or quitting Attestory. If the connection
to Excel is lost, its last reported list may be stale. Checks pause until discovery recovers.

The app automatically waits for saves to settle (300 ms by default).
During a comparison the window can show a preliminary formula change or
reference error. Notifications wait for the completed review. A complete
review can be reused for identical bytes or identical parsed workbook data.
When a workbook changes, the checker reuses parsing for unchanged sheets
only if the relevant workbook settings, shared strings, styles and links
still match. Rules still run across the workbook, including dependencies
between sheets. The worker can stay ready for another save of the same workbook
for up to a minute. Before transferring the next save, the app checks that the
worker responds. It replaces a stalled worker without interrupting a check
that has already started.

## The window

With more than ten spreadsheets, **Find a spreadsheet** searches names and
subfolders. Reviews start with five entries and show up to ten more at a time.
When the same single formula change occurs at the same address in several
folder comparisons, expand the group to review each spreadsheet separately.
Search also finds individual spreadsheets in collapsed groups.

Spreadsheets saved in Excel and spreadsheets in the watched folder share one
list and one screen. The list shows each spreadsheet with a possible mistake,
marked with a workbook icon with one highlighted cell and the words "possible mistake" for screen
readers, and one sentence such as "A formula was replaced by a number". A
file in a subfolder of the watched folder shows the subfolder under its name
("2024", "Archive/Q3"), so two files with one name can be told apart. The
rest is folded into one line, "3 others changed", "2 other new spreadsheets"
or "4 others, new or changed". A single other spreadsheet has its own row,
with its name, instead of a fold of one. When anything wasn't
checked, one line says so, also when nothing else needs a look. At most five
rows of a kind are shown, then "8 more".

The review shows the workbook name and each cell’s sheet and address,
alongside its row label and column heading when available; a cell without
them is named by its address. Under each possible mistake, the edit itself,
old → new, such as "=(I10+J10)/2 → 32.5", with a long formula cut at 40
characters and shown in full on hover; a saved result that is only out of
date has no such line, as its formula didn't change. **Show in Excel**, in
plain text like every action but the one safe next step, selects the cell. **Copy old formula** is available when a formula was lost.
When rows, columns or sheets move, the old formula may point at different
cells. Attestory withholds the copy button for affected comparisons. If the
same formula text returns after a layout change, check its references before
accepting it. An unrelated save keeps unresolved overwrites in the current open review
without repeating the alert. **It’s intentional** sets one finding aside
until its cell changes; **Restore finding** brings it back. The folder's
comparison of the same file follows it: once every possible mistake in it is
set aside, the file no longer counts as to check, in the window or the tray,
and says "Changed. Marked intentional in Excel." It stays set aside after the
workbook closes and after a restart, until Excel lists it again without the
mark or a comparison no longer finds it: a mistake fixed and back counts again.

With more than five findings, repeated issues on the same sheet share a
row. **Show in Excel** selects the first cell. Expand the row to review
individual cells. Larger groups show ten at a time, with **Previous**,
**Next** and a list of cell addresses for jumping between pages.

Changes worth reviewing appear first, followed by numeric inputs, formulas
and a collapsed list of text changes. Each section follows the workbook’s
sheet order. Neighbouring inputs with the same label share a row, as do
neighbouring formulas with the same label, edit and relative references.

If rounding hides a difference, the review shows both numbers in full.
A change beyond the visible portion of a text value says “text changed”.
The count includes all cells in grouped rows. Hover over a shortened name
or value to see it in full. **Details** opens the full report. The window,
menu and report keep the same light background. The tray icon follows the
system background so it remains visible. Its circular arrow turns when a
check takes longer than a second. An exclamation mark means there’s something to review.


A column heading is a year, a date, or short text (at most 20 characters and
three words). It can come from a heading row further up, above other rows of
text and numbers, when that row has a heading over most of the row's filled
columns and its years run in order. Otherwise the row label stands alone. The tray and alerts use the
same titles and sentences as the window (`ui/words.js`), and none of them
says a spreadsheet is correct. Colours, text sizes, spacing and corners all
come from `ui/brand.css`.

The tray lists the same spreadsheets as the window, one row each, with the
same heading: possible mistakes in spreadsheets open in Excel, then those the
folder found, first look included, then the other open spreadsheets, each
with when it was checked ("Checked 8s ago"). The folder's rows come in the
window's order: the latest changes first, then the first look's, hidden
mistakes first. It shows at most four rows, and
only as many as fit; **View all (8)** opens the window. Two spreadsheets with
one name show enough of their folder paths to tell them apart. Use **Resume
checking** in the tray, or under the heading, after pausing: while paused the
line under the heading says "Nothing is checked until you resume." Click a spreadsheet to open its
review in the window: a folder's review opens only for the same version, else
the window says the review has changed. **Check now** starts a pending check. In the main
window, beside the last check's time, it also compares the folder's saves
waiting to be checked, listed in one quiet line, "1 waiting to be checked",
with their names. A file listed above, whether it needs a look, changed or
waits to be checked, isn't repeated under **Recent activity**. Press Escape to dismiss the tray or go back.
The main window and tray show the same review status. A finding with a
cell address identifies the sheet and cell beside the explanation. For
example, “Forecast · F9 — The total now excludes column E”. Open the
review to compare the old and new formulas. **You’re up to date**
means there’s nothing waiting for review. Expand **watched spreadsheets**
to see the files and available check times. **Folder scanned** means
Attestory looked for files. **Last checked** is the most recent completed
check, in the folder or of a spreadsheet open in Excel: one clock, which can
be newer than the folder scan. Marking a spreadsheet as reviewed keeps the
time its version was checked, also after a restart. While the folder can't be reached, no time is
shown. A spreadsheet open in Excel and checked before its first save says
"No possible mistakes. Save to see what changed".

The review and its confirmation show the folder so you can tell two files
with the same name apart. If the watched folder becomes unavailable,
**Last known findings** shows what Attestory found before losing access,
and a file's screen says "We can’t reach Clients. We’ll keep trying." You
can review those files again once the folder reconnects. Attestory
retries after two seconds, gradually increasing the wait to 30 seconds.

**Recent activity** shows up to three results from the current list, with
the subfolder as the rest of the window writes it: "Team / Headcount plan".
Attestory keeps no separate activity log. If you skipped folder setup, save a
spreadsheet in Excel to start checking or choose a folder from the main window.

Open **Settings** from the tray or main window. It opens at its top.
**Monitoring** contains folder controls and **Pause checking**. Each
preference is a switch.
**Preferences** controls alerts, privacy and sign-in; on a Mac outside
Applications it says "To start Attestory when you sign in, move it to
Applications first." in place of the switch, as setup does.
**About Attestory** includes feedback, updates and local data information.
**Stop watching** asks before deleting saved copies. Closing the window keeps the app in the menu bar. Use
Quit Attestory to stop it. Set `ATTESTORY_APP_DIR` to an isolated directory
for development settings.

## Reviewing a save

Select **Review** in the window or menu bar. The verdict is the saved
workbook's state, as `attestory lint` gives it, plus anything the save broke,
as `attestory compare` gives it: an error the workbook still shows keeps the
tray red on every save until it is resolved or marked intentional, and the
headline says how many are still open. Notifications are separate: the
opening check lists existing findings without a notification, and only new
blocking findings can trigger one, once. Saved error values are errors, as in the CLI and
the browser; a new `#N/A`, often deliberate, never notifies. A formula
containing a broken reference is stronger evidence. When a single error input can be traced through arithmetic or SUM,
expand **Dependent cells** to see where the same error appears. The full
lint report retains its own severity and grouping. A new #SPILL! counts once, under
the blocked array rule. Expand a group to see its cells. Check details lists the checks and their coverage.
Where both saved versions include different numeric formula results, the review
shows those cached numbers. Excel may not have recalculated them. Attestory
highlights changed cell references and leaves editing decisions to you. A resolved issue means a lint
rule ran again and no longer reported that location. A change in layout
can move a finding to another address.

For a spreadsheet open in Excel, **It's intentional** (on its screen and in
Details alike) hides one finding from the active count for the current
workbook session. Restore it from the Intentional section, or change the
affected cell to have it reviewed again. The session history shows up to
20 check summaries. Only new blocking findings from full comparisons
trigger notifications. Large-workbook checks have a separate limited report.

**Show in Excel** selects the cell on Windows and macOS. A spreadsheet that
isn't open is opened the system's normal way; Attestory waits for Excel to
report it, then selects the cell. The window sends only an ID, the sheet and
the cell: Attestory looks up the path itself and only shows a watched or
open spreadsheet. In Protected View, while Excel is busy or when selection
fails, it says "Opened in Excel. Go to LBO!F57." If the sheet is hidden it
says so and how to unhide it (right-click a sheet tab, Unhide), with that
workbook brought to the front; a sheet set
to "very hidden" isn't listed by Excel's Unhide, and the message says that.
A possible mistake on a hidden sheet says "on a hidden sheet" before you
click, in the first look and on the file's screen. If the file changed since
the comparison it says that first.
Attestory never unhides, edits, saves or enables anything. **Copy old
formula** copies text only. Finish editing in Excel before clicking.

On first run, Attestory on Windows and macOS offers **Choose a folder** or **Skip for now**. Choosing
starts a local scan. The setup screen shows the same progress line and bar, what was found so far, and how many workbooks
are watched. **Continue in background** lets you return to work during the scan.
Skipping leaves Excel save checks available. Files that need a version choice or are unavailable appear
separately. Open the tray to see the last scan and select the folder to
review changes. When access is interrupted, reconnect the folder and choose
**Try again** or wait for the automatic retry. Use **Settings → Change folder** to switch
without stopping first.

On Windows and macOS, **Start Attestory when I sign in** is preselected on
the final setup screen. Clear it to opt out. On a Mac running from the disk
image, Downloads or anywhere outside Applications, setup says "To start
Attestory when you sign in, move it to Applications first." in its place.
Finishing setup applies your choice. On Windows and macOS, **Done** opens the menu beside the icon once. The window, smaller during setup, takes its own size again.
If Attestory cannot locate a visible icon, the main window stays open.
Existing users keep their settings. **Start Attestory when I sign in** in Settings registers the
current executable for your account using the Windows Run key or a macOS
LaunchAgent. On a Mac, open the app from Applications or your personal
Applications folder before enabling this. The app starts in the background. Enable this from the installed
app and turn it off before moving or removing the executable.

## Changed inputs

In a comparison, **Changed inputs** shows the cell and both saved values when
a typed number changes and a formula in the newer version references it.
A changed input alone adds no warning or alert. A separate issue such as
a likely change of units may still need a look. Other edits stay in the report.

This view uses the references Attestory can read, including ranges and simple
defined names. It cannot infer the meaning of pasted numbers or reliably
trace dynamic references. Values are the numbers saved in the workbook,
without Excel display formatting.

## Watch a folder (Windows and macOS preview)

In Settings, choose one local folder of finished .xlsx and .xlsm files.
Subfolders count too. For synced folders, download the workbooks first.
On macOS, allow access to the folder if prompted.
Attestory keeps one copy of each workbook on this computer, so it can show
you what changed. Nothing is uploaded. The first scan saves a starting copy for future comparisons.

After the first scan, a short summary appears once, only when there is
something to say: "6 spreadsheets have an earlier version. See what changed"
and "2 spreadsheets have a possible mistake", only "Possible mistakes" when the
heading already counts them. Each row says the file, the cell and what was
found; the heading's clock says when. Earlier versions use the name
matching below; in each family the newest file is compared with the one
before it, newest first, five at a time. A click opens the normal report,
with nothing to accept; **Not the same file** removes the pair for good.
Possible mistakes come from the same rules as `attestory lint`, run on each
starting copy in the background, one at a time, files open in Excel first.
The first look runs gently: after each check it rests twice as long as the
check took, so it uses about a third of one processor core and may take a
few minutes. A change to a watched file never waits for it. Until it is done,
the window and the tray say "Checking 500 spreadsheets", also after a
restart in the middle of it, and never "You’re up to date". One line under
it counts up, in setup, the window and the tray: "Reading the folder · 56 of
500", then "44 of 500 checked · about 6 min left", with a bar. The time left
shows once 10 spreadsheets are checked: between this run's pace per byte
and its pace per file, so it is rarely too short.
Only possible mistakes are counted, in one sentence such as "14 cells show
#REF!". A mistake nobody sees on opening the file comes first: "A sum adds
some cells twice · Plan!K569, and 14 cells show #REF!", and its cell is the
one shown in Excel. Spreadsheets with such a mistake are listed before those
whose possible mistakes are only error cells; otherwise rows keep the order
they arrived in. Comparisons, alerts and the file screen name hidden
mistakes first the same way. Files only online, password-protected or unreadable, and checks that
couldn't finish, are counted as not checked. The summary never claims that
the other files are correct. It reads Attestory's own copies only, never
downloads a file, changes no starting copy and never alerts: problems found
there existed before, so only a later save that adds a new one can alert.
**Done** ends the summary for this folder, also after a restart; another
folder starts over. What it found stays on the home screen, folded into "3
spreadsheets already had a possible mistake", no longer counted as to check
and not in the tray, until each file changes. **Hide**, while it still
checks, does the same and lets the files it was waiting for finish quietly.
Each file is checked once: a version you reviewed meanwhile isn't listed
again. Stopping and choosing the same folder again checks it again. Pausing
pauses it, and checks of open Excel workbooks go first.

**Changed since you last looked** lists changes, including moved or missing
files. Pending saves appear separately from confirmed changes. While the folder
waits for saves to settle, the window and tray show the time until the
next automatic comparison. **Check now** skips the wait. A completed
comparison with identical workbook contents drops out of the change list
automatically. Saving again restarts the 15-second wait for that file. A spreadsheet open in
Excel waits until it closes: Excel checks each of its saves meanwhile.
Closing the spreadsheet in Excel ends the wait: its
edits are done, so the folder checks it right away, also when the last save
reaches the folder up to two minutes after the close. Opening a report or going back keeps your saved copy.
If the spreadsheet changes during review, the old report disappears.
Choose **Review latest version** to check the new save.

**Mark as reviewed** uses the version you looked at for future comparisons,
with one click, also when the report lists changes worth reviewing.
For possible mistakes, leave the review pending unless you intend all the
changes: the same **Mark as reviewed** asks once, in place, "Mark as
reviewed? The possible mistake stays in this version." and **Yes** accepts
the whole version. A file compared with an earlier file you chose offers
**Not the same file**: it is new again, with its choices. Neither action
edits your spreadsheet.
**Mark all as reviewed** (or **Mark 2 as reviewed**) accepts files you haven't opened
and skips possible mistakes, incomplete checks and files waiting for
comparison. A formula check cannot verify the business assumptions
behind changed inputs.

A new file whose name matches an earlier one in the same folder, once copy
numbers ("(1)", "copy"), version marks (v3, final) and dates (2026-12-28,
12.28.26, 12-28-2026, 28 Dec 2026, Dec 2026, Dec) are left out, asks
**Compare with Budget v3.xlsx?** with **Compare** and **No**. A year standing
alone stays part of the name: "Budget 2026" and "Budget 2027" are different
files. At least half of the sheet names must be shared, and with several
matches the most recently changed one is suggested. **Choose another earlier
file** lists the most likely ones first. Nothing is compared without your
choice. **No** treats it as a new file.

Changes are named by their row label and column heading in the newer
version, such as "Revenue growth, 2027: 0.065 → 0.07 (Assumptions!C25)". With
no clear label, only the address is shown. Neighbouring inputs with the same
label are one row ("Price, 2025–2029"). Values stay compact unless rounding would hide a change.

A file that disappears while one new file with the same contents appears was
renamed or moved: it keeps its saved copy quietly. A deleted file is listed
as **Deleted or moved**, which isn't a failed check. **Remove from list**
deletes its saved copy; if it comes back, it is a new file.

Open Excel workbooks go first. Only a new blocking finding in a complete
comparison can trigger a folder alert. A problem is remembered by its rule
and the cell it is about in your saved copy, so inserting a line above it
doesn't alert again. A possible mistake you mark as reviewed stays quiet
while later saves keep it; once a save is checked without it, bringing it
back can alert again. A batch gets one alert. Excel and the watched folder
share a ten-minute quiet period after an alert. New findings appear immediately
in Attestory. At the end of the period, one follow-up counts additional
spreadsheets that still need review. The timer and pending count are kept
only while the app runs. Pausing or muting clears the pending count. Pause, mute
and private alerts apply. **Hide details in alerts** is on by default for
new settings. It hides workbook names, cell locations and finding details.
Existing saved preferences are preserved.
Files that are unreadable or above the full check limits below are listed
without a partial verdict.

Files that are only online (OneDrive Files On-Demand) are never downloaded.
They are counted on one line, with how to include them: right-click the
folder in File Explorer or Finder and choose **Always keep on this device**.
Once a file is on this computer, its first copy is a starting point, with no
alert. Password-protected workbooks are recognized by their file signature
and an `EncryptedPackage` stream, without being opened, and are counted on
one line: "Password-protected, can’t be checked". Attestory never asks for a
password. Neither kind is a failed check. If the
folder disappears, keep the copies and check again when it returns.

The limit is 500 workbooks and 2 GiB of copies. Attestory watches the 500
most recently changed. A file that changes later takes the place of the one
that has been quiet the longest, whose saved copy is deleted; a file with an
unreviewed change or a possible mistake never loses its place. The others are
said once, "30 spreadsheets aren’t watched", and opened, "Attestory watches
up to 500", with the suggestion to choose a smaller folder. A file over 10 MB is "Too
large to check" when first seen, and "Changed, but too large to compare" only
once it did change; both are counted with the files that aren't checked, not
as unreadable.
The app stores the full workbook copies, including any private data, in
`watched` under its local app data directory (normally
`%LOCALAPPDATA%\io.github.attestory-hq.attestory\watched` on Windows or
`~/Library/Application Support/io.github.attestory-hq.attestory/watched` on macOS). The local
index includes the folder path, relative names, sheet names, fingerprints,
times and finding keys. It stores no reports. Missing files retain their
last seen copy until you remove them from the list. Network drives aren't
supported yet: see [docs/NETWORK_DRIVES.md](../docs/NETWORK_DRIVES.md). Use **Settings → Change folder** to pick a replacement. Cancel either
dialog to keep the current folder. Attestory prepares the new copies before
removing the old ones, so the switch temporarily needs space for both sets.
If the new folder cannot be opened or none of its spreadsheets are readable,
the old list stays in place. An empty folder is allowed. The first check
of a new folder sends no alerts and shows its own summary once.

**Settings → Stop watching** deletes the entire watched
directory, including the list, without changing the source files.

### Windows checks with Excel and OneDrive

1. Start with no folder. Choose a synced folder with nested local files,
   duplicate names, a conflict copy and an online-only file. Verify no
   initial alert, no placeholder download and no changes to the originals.
   Check the summary: earlier versions, possible mistakes with a #REF!
   file, the online file counted as not checked, **Done** and a restart.
2. Replace a formula with a number. Save five times, then close Excel.
   Check for one alert at most, the correct file and cell, and the original
   formula in Review. Repeat with a changed assumption and expect silence.
3. Save while a report is open. Verify the old report cannot mark that save
   as reviewed. Restore the original and check that the row clears. Test bulk
   marking with one blocking change and one incomplete file.
4. Try versioned names, Compare, No and "Choose another earlier file". Move and
   delete files. Disconnect the folder, reconnect, sleep and restart after
   edits on a second computer. Confirm no flood of alerts or missing rows.
5. Sync 200 changes among 500 files. Time a simultaneous Excel save,
   check for one grouped alert and test pause, mute and hidden details.
   Check resource use and recovery after a failed or interrupted sync.
6. Try a 501st file and a file above 10 MiB. Stop watching during a check.
   Verify the private directory is gone after restart and originals remain.

## Memory and coverage for open workbooks

The desktop app queues paths and checks one workbook at a time. New reports
and comparison data stay in memory. Closing a workbook clears its full report
after the final check. For unresolved formula edits, Attestory can keep the
compact comparison snapshot within the existing 24 MiB limit. A separate
2 MiB cache across files holds the affected addresses, formulas, values and
check summaries. Marking an edit intentional removes it from that list.

When you reopen the same path, Attestory can reuse a complete check if the
file bytes match and all its findings are still available. Otherwise it
checks for matching cells on each affected sheet after aligning rows,
columns and sheet names. This is an estimate of continuity. A similar
template may be indistinguishable from another version. If the match is
uncertain, Attestory checks the current workbook on its own, tells you it
couldn’t verify the previous changes and discards the unmatched history.
Quitting Attestory, reloading the window or reaching the memory limits
can clear this history. Moving a file to a new path starts a new session.

A workbook opened and closed without a save gets no notice: its opening
check only listed what it already had. If the final check of a saved workbook
finds issues or cannot finish, the app keeps a notice with
the file path and result summary in memory for up to five minutes or until
a new check completes after reopening. The heading includes the final result even when Excel
is closed. **Show in folder** locates the file without launching Excel. The
action expires with the notice. No closed workbook report is retained.
Clicking a live notification opens its finding if still available. Windows
only reports clicks on the visible toast with the current notification plugin.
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

You need [Node.js](https://nodejs.org/) 22 or newer, [Rust](https://rustup.rs/)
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

Look for **Save detected** after saving. The default settling time is 300 ms after the last detected change. Open files are checked for changes between Excel discovery polls. **Check now** skips the wait and reads the saved file, excluding unsaved edits. The time beside each result updates automatically.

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

### Windows checks with desktop Excel

1. At 100%, 125% and 150% scaling, open the tray on each monitor. Open one
   workbook, then six. Check that the menu grows above the taskbar, the list
   scrolls, and the bottom buttons remain accessible.
2. In two Excel processes (start the second with `excel.exe /x`), open
   same-named workbooks from different directories. Save a change in each,
   review the findings and use **Show in Excel**. Confirm the correct workbook,
   sheet and cell are selected. Close one book and verify it leaves the list.
3. Repeat with a locally synced OneDrive workbook. An unmapped cloud URL
   should show a message and never open a second copy.
4. Use **Show in Excel** on a closed folder spreadsheet, an open one, one in
   Protected View and one on a hidden sheet. Check the message for each and
   that nothing is unhidden, edited or saved.
5. Enable **Start Attestory when I sign in**, sign out and back in, and check that Attestory
   starts in the tray. Disable it and verify it stays off after signing in.

## Measuring desktop saves

From the repository root with the development dependencies and Node 22,
run `python scripts/benchmark_desktop.py`. Use `--sizes 100 1000 5000 25000 100000`
for a longer local run. The script uses synthetic workbooks, validates
edited reports against standalone checks and prints median checker times.
CI runs the smaller cases. These times exclude Excel, discovery, IPC and
the settling period. The large synthetic cases exercise the full engine,
even when the app would choose its limited streaming check.

For the native scanner run `python scripts/benchmark_desktop.py --native-release --runs 5`.
This uses the locked Rust release build and synthetic fixtures. It times the
500-file scan and summary separately, then the first and repeated scans of
a 500,000-cell workbook. The timings exclude compilation, Excel discovery,
IPC and window rendering. Compare runs on the same machine under similar
load. With fewer than 20 runs the reported p95 is the slowest sample.

For a local timing breakdown inspect `review.timings` in the desktop
window debugger. File reads, queueing and bridge overhead are separate
from checker time. Read time includes decompression and XML parsing.
Rule timings are included in lint time. The first signal is relative to
checker start. Timings stay in memory with the review. Debug builds also
log event times and check IDs for end-to-end measurements.
The debug log includes native archive scan time in microseconds and
fallback decompression call counts. Bridge time includes worker scheduling
and message handling, so it cannot isolate IPC cost. On older WebKit,
matching worksheet compression methods and compressed payload hashes
let the checker skip a Rust decoder call when reuse is safe. Re-encoding
a worksheet can cause a cache miss even if its XML is unchanged.

## Mac installer release check

For a signed release, use a dedicated signing environment with an approved
Developer ID Application identity. Confirm the public signer name before
distribution. Keep credentials out of the repository. Sign the app before
packaging and notarize and staple the final disk image. Run the following
from the desktop directory against the exact image intended for distribution.

```sh
bash scripts/verify-macos-release.sh /path/to/Attestory-macos-universal.dmg
```

This manual check mounts the image read-only, checks the Applications link,
signature, ticket and Gatekeeper assessment, then ejects it. Also test the
download in a fresh Mac account. Check that the arrow sits between the icons,
drag the app to Applications, eject the image, and launch the installed copy.
Verify setup appears once and a subsequent sign-in starts quietly.
