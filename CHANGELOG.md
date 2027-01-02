# Changelog

## Unreleased

- The HTML report's header shows the new Attestory mark, a workbook with a check. The report's findings and layout are unchanged.

## Desktop preview 0.5.0 - 2027-01-01

- Desktop, a new look:
  - **A new mark:** a workbook with a check, in the app icon, the tray, the window's pictures and its logo. The website header, its icon, the report header and the quiz page show the same mark; the website itself is unchanged.
  - **Light only:** the window and the tray menu keep one light appearance. The tray icon follows the menu bar or taskbar so it stays visible; its circular arrow turns when a check takes longer than a second, and an exclamation mark means there's something to review.
  - **The Mac app icon sits on Apple's icon grid**, so it is the same size as other apps in the Dock instead of filling the whole square.
  - Setup's last step has room between its text and **Done**.

- Desktop, alerts and long lists:
  - **One quiet period for every alert:** after an alert, Excel and the watched folder wait ten minutes before another. New findings still appear in the window at once; at the end, one follow-up counts the spreadsheets that still need a look.
  - **The same formula change in several spreadsheets** is one row, "3 spreadsheets with the same formula change"; open it to review each one.
  - **Long lists show five entries, then ten more at a time.** With more than ten spreadsheets, **Find a spreadsheet** searches names and subfolders.
  - The list keeps its order and scroll position while checks finish, and the workbook active in Excel comes first.
  - Open spreadsheets with no issues and **Last known findings** fold into one line each. Checks finished together share one "Last checked" time, and a large batch of saves says how many are left instead of announcing each one.
  - A possible mistake with a cell names its sheet and cell: "Forecast · F9 — The total now excludes column E".
  - Open workbooks settle for 300 ms after a save instead of 500 ms. A delay you set is kept.

- Desktop, what real Excel and a large folder showed:
  - **Opening a file and closing it without a save no longer asks for a look.** A workbook with a possible mistake it already had, such as one opened from the first look's list, became "1 spreadsheet to check" with a "(closed)" row once closed, in the window and the tray. Now only a workbook saved while open gets that notice; "Check now" alone isn't a save.
  - **A steadier time left** during the first look: between the pace per byte and the pace per file. On a folder of 134 workbooks the pace per byte alone said about 5 minutes when 8 were left, and "about 1 min" with 3 to go.
  - **First look rows are quieter:** no "Checked 10 min ago" on each, as the heading's clock says it, and the list is labelled "Possible mistakes" when the heading already counts them. A possible mistake's orange tile sits by the file's name, as on its screen.
  - **"30 spreadsheets aren’t watched"**, opened, says why and what to do without repeating itself.
  - **After setup the window takes its normal size** (960 × 720) instead of keeping setup's smaller one.

- Desktop, what the real window showed:
  - **A spreadsheet marked as reviewed keeps its check time.** It stays in Recent activity, and "Last checked" no longer goes back to the first scan, also after a restart.
  - **One other spreadsheet is named on its own row**, instead of behind "1 changed ›". Its bulk button reads "Mark as reviewed".
  - Recent activity writes a subfolder as the rest of the window does: "Team / Headcount plan".

- Desktop, a quieter and more precise window:
  - **Each possible mistake shows its edit**, old → new, under its sentence: "=(I10+J10)/2 → 32.5". A long formula is cut at 40 characters and shown in full on hover. A saved result that is only out of date has no such line, since its formula didn't change; nor does a comparison where rows, columns or sheets moved.
  - **"Show in Excel" is plain text**, like every action but the one safe next step, instead of a lime button on each finding. Details' "Show in Excel" too. A cell without a name is named by its address in the same type as a name, not in a code font.
  - **Nothing said twice:** a file listed above isn't repeated under Recent activity; a save waiting to be compared is one quiet line, "1 waiting to be checked" with "Origination summary" under it, not a row to open; under "Can’t reach Clients" the line only says what to do; and a spreadsheet open in Excel checked before its first save says "No possible mistakes. Save to see what changed" instead of "Checked." above "Checked 11s ago".
  - **One clock:** "Last checked" is the latest check, in the folder or in Excel, instead of "Last folder check" beside other times. Nothing while the folder can't be reached.
  - **Progress while a file opens:** the moving bar under "Comparing with your saved copy…".
  - **Quieter home:** "5 watched spreadsheets ›" and "Recent activity" are small, quiet text without lines or bold headings of their own. **Check now** sits on the time's line, quiet and underlined.
  - **Settings:** each preference is a switch, ink when on, instead of the words "On" and "Off"; **Pause checking** reads as an action, as **Change folder…** does.
  - Smaller fixes: "Mark as reviewed?" has room between the file, the question and the buttons; text buttons have a softly rounded focus ring; headings wrap evenly; the tray keeps its space above the line when nothing is listed.

- Desktop, quieter and quicker reviews:
  - Folder saves show a countdown to the next automatic comparison. **Check now** skips the 15-second wait. Excel checks open spreadsheets on each save. The folder compares them when they close. A save with identical contents stays out of changes and Recent activity.
  - **Which file:** a file's screen and its "Mark as reviewed?" show its folder above its name, "Board / West / Plan", so two files with one name can be told apart.
  - **Out of reach:** when the folder can't be reached, what was found before is listed under **Last known findings**, and Attestory tries again after 2 seconds, then less often, up to every 30 seconds. A file's screen says "We can’t reach Clients. We’ll keep trying."; under the heading "Can’t reach Clients", the line says what to do.
  - **A shorter SUM range** says which row or column it leaves out: "The total now excludes row 10", for a single SUM range that lost one edge; other cases keep "A formula’s range got shorter".
  - **Alerts hide details by default** on a new install: no file names, cells or findings in the notification. A choice already saved is kept.
  - A review keeps its place on the finding you were on when it redraws, and never moves a click to the finding next to it.
  - Checks of one workbook's saves reuse the formulas already read, in the desktop's worker. Findings are the same.

- Desktop, first run:
  - **Setup:** the first window says "Trust the numbers you work with" with **Choose a folder…** and **Skip for now**, and "Attestory keeps a copy of each spreadsheet on this computer. Nothing is uploaded." under them. It opens at 820 × 540. While a chosen folder is read and checked it says "Checking your spreadsheets…", with the progress line and bar below and "2 spreadsheets with a possible mistake so far."; **Continue in background** goes back to work. An empty folder offers **Change folder…**. A folder with files not checked, or something to review, offers **Finish and view details**.
  - **Done** opens the tray menu beside the icon once, on Windows and macOS. When the icon is hidden, such as among Windows' hidden icons, the window stays open instead. Setup says "Closing this window keeps Attestory running."
  - **Start at sign-in on a Mac:** run from the disk image, Downloads or a copy macOS moved aside, setup shows "To start Attestory when you sign in, move it to Applications first." in place of the box, and Done works the first time. Settings says the same sentence there, in place of the switch, instead of an error after turning it on, and doesn't register a path that goes away. Settings shows it off until it is registered from Applications.
- Desktop, the first scan of a folder:
  - **One line that counts up**, the same in setup, the window and the tray: "Reading the folder · 56 of 136", then "44 of 134 checked · about 3 min left". Before, setup said "Getting started · 56 of 136 spreadsheets" and then started again at "0 of 134 checked", while the window counted down, "134 left.", and said "Still checking 134 spreadsheets." under it too.
  - **The line no longer flickers** between "133 left." and "Still checking: 133 of 134 left." once a possible mistake is found: it stays the same with or without one.
  - **A bar** under the line, in setup, the window and the tray: it moves while the folder is read and while earlier versions are compared, and fills as each spreadsheet is checked.
  - **About how long is left**, once 10 spreadsheets are checked: at this run's pace per byte, since a check takes about as long as the file is large. In the lab, with 134 spreadsheets, it said 3 min with 3.1 min left and 1 min with 1.6 min left.
- Desktop, headings:
  - "Nothing to check" is now "You’re up to date", in the window, the tray and the tray icon's tooltip. Without a folder and before any check: "Ready to check your next save".
  - New: "Waiting for saves to finish" while saves in the folder are still within the 15-second wait, and "Some spreadsheets are missing" when files left the folder.
  - **The tray icon's tooltip** says the heading's words also for a folder with nothing open in Excel: "You’re up to date" instead of "Watching folder", "Waiting for spreadsheets", "Watching 10 spreadsheets", and "Some checks couldn’t finish" or "Can’t reach Clients" instead of "Some files couldn’t be checked".
  - A folder with files that aren't checked, such as ones only online, says "Watching 10 spreadsheets" also when every file it counts is checked, instead of "Nothing to check".
- Desktop, home and settings:
  - **When it was checked:** open spreadsheets show their own check times. The folder summary distinguishes a completed check from a scan and avoids repeating the time on flagged folder rows. The tray says the same.
  - **Watched spreadsheets** opens to list each watched file with its last check. **Recent activity** shows up to three recent results from the current list, named as in the rest of the window. A spreadsheet with a possible mistake, or whose check couldn't finish, isn't listed there: it has its own row above. Attestory keeps no activity log.
  - Without a folder, the home screen offers **Choose a folder…**.
  - **Settings** comes in three groups: Monitoring (the folder and **Pause checking**, the tray's words), Preferences (alerts, hiding details, starting at sign-in) and About Attestory (feedback, updates, About your data). Stop watching and Quit come last.
- Desktop, one way to say each thing on every screen:
  - **Names without ".xlsx"** on a spreadsheet's own screen too: "Budget 2025", and "Budget v4, compared with Budget v3", as in the lists, the tray and alerts. The full names show on hover.
  - **Folders:** "Choose a folder…" and "Change folder…" in setup, the window and Settings, where Settings said "Choose folder…" and "Change" and setup "Choose another folder…". The line for a folder out of reach says "choose it again with Change folder in Settings".
  - **Headings** have no full stop, in setup as in the window: "You’re all set", "Your folder is connected".
  - **The first look's button** says "Hide" while it is still checking, and "Done" once it has finished.
  - **Files that weren't checked** are said once: the line under the heading gives every reason, now including files that couldn't be read ("3 spreadsheets weren’t checked: too large, couldn’t be read."), and the list opened below names the files, each with its reason, and what to do, without the reasons again.
- Desktop, what a click through every screen found:
  - **Choosing the same folder again** after Stop watching checks it again. Its first look used to wait at "0 of 5 checked" until a restart.
  - **After the first look's Done** what it found stays on the home screen, folded into "3 spreadsheets already had a possible mistake ›", where it used to disappear for good under "You’re up to date". It no longer counts as to check, turns the tray red or lists in the tray. **Hide**, while it still checks, no longer stops it: the files it was waiting for are checked quietly. Each file is checked once by it: a version reviewed meanwhile isn't listed again, so a closed spreadsheet's row no longer shows for a few seconds and disappears.
  - **The line under the heading** counts possible mistakes as the heading does: it no longer switches between "Watching 11 spreadsheets in Rich." and "2 spreadsheets weren’t checked: too large, couldn’t be read." after an action.
  - **One count of unchecked files:** the first look no longer says "1 spreadsheet couldn’t be checked." above a row that says "2 spreadsheets weren’t checked"; the row says it, with the reasons.
  - **One row, one count, per spreadsheet:** once Excel has checked a spreadsheet the first look lists, Excel's row speaks for it, in the window and the tray, instead of two rows with two different counts for the same file. So does the row of a change with a possible mistake: the first look no longer lists that spreadsheet again with what its earlier version had, also after Done. While a spreadsheet is open in Excel, its row speaks for it: the folder's list no longer shows it again as "Saved. Waiting to be checked." or as a checked change, unless that row asks something. "Mark 2 as reviewed" counts only the rows shown.
  - **Paused:** under any heading, the line says "Nothing is checked until you resume." with **Resume checking** beside it, also when spreadsheets to check are listed. The tray and Settings say **Resume checking** and **Pause checking**.
  - **A wrong earlier file** can be undone: a file compared with an earlier file you chose offers **Not the same file** on its screen, and is new again.
  - **One word per action:** a folder file is accepted with **Mark as reviewed**, which asks once when a possible mistake stays ("Mark as reviewed? The possible mistake stays in this version."), instead of **It’s intentional**, which on a spreadsheet open in Excel sets one finding aside. Accepting several files says **Mark all as reviewed** (or **Mark 2 as reviewed**), not "Mark all as seen". Details says **Show in Excel** and **It’s intentional**, not "Go to cell" and "Mark as intentional".
  - **Hidden sheets:** Show in Excel brings the workbook to the front when its cell is on a hidden sheet, where Excel stayed on another workbook while the app said "Opened in Excel".
  - **It’s intentional reaches the folder:** a possible mistake set aside on a spreadsheet open in Excel no longer comes back as "1 spreadsheet to check" from the folder's comparison of the same save, in the window or the tray, also after the workbook closes or the app restarts. The row says "Changed. Marked intentional in Excel."; **Restore finding** counts it again, and so does the mistake coming back after a save without it. The folder doesn't alert for it either.
  - **No alert again for a mistake you accepted:** after **Mark as reviewed** ("The possible mistake stays in this version."), the next save that keeps it no longer alerts for it again. Once a save is checked without it, bringing it back alerts as before.
  - **Messages** are cleared with the screen they were said on: an error in Settings no longer stays on the home screen. Settings opens at its top. "See what changed" says "Hide" once open. **Change folder** asks in the words of Stop watching: "Watch “Solo” instead of “Alerts”? This deletes the saved copies of “Alerts”. Your spreadsheets stay where they are. Alerts start with the next changes in “Solo”.", not about a "change list", which is another feature's name. A file with one change says "Click it to see it in Excel.". **Escape** cancels "Stop watching?" or "Mark as reviewed?" first, where it used to leave the screen with the question still open behind it.
- Desktop, Mac installer: the disk image shows the app and the Applications folder side by side on a background. `desktop/scripts/verify-macos-release.sh` checks a signed image: it mounts it read-only and checks the Applications link, the signature, the notarization ticket and Gatekeeper.
- Findings, severities, codes and JSON are unchanged. Alert rules are unchanged except that a possible mistake marked as reviewed, or set aside in Excel, doesn't alert again while it stays. The shared core's rules and comparison are unchanged. It changed in two ways: the desktop app can keep the formula syntax it worked out between saves of one workbook, so repeated saves check faster, and the report header shows the new mark in both the Python and JavaScript cores.

## 0.7.0 - 2026-12-30

The Python package 0.7.0 and the desktop preview 0.4.0 check workbooks with the same rules.

- Desktop, continuous review:
  - **Closed with a possible mistake:** a spreadsheet closed after a check found a possible mistake keeps its "(closed)" row, with **Show in folder**, even when that check finished before Excel closed it. Before, it left the list straight away. The row says the check's sentence, such as "A formula was replaced by a number", without the report's counts.
  - **Reopened:** an edit still to review is kept in memory after closing, and compared again when the same file is reopened. A file whose bytes haven't changed reuses its last check. Otherwise the affected sheets must still match before the edit is kept; if they don't, the window says "Previous changes couldn’t be verified" and checks the spreadsheet on its own. Reopening never alerts again for an edit already seen. "Mark as intentional" removes an edit from what is kept. Quitting Attestory clears it; "About your data" says so.
  - **A check that stops:** while a spreadsheet's check stops halfway or can't read its save, its row keeps what the last check found: "Not fully checked · Last check found: A formula was deleted". When it closes like that: "Final save could not be fully checked · Last check found: …".
  - **Same names:** closed spreadsheets with one name show as much of their folder as tells them apart, as open ones do.
  - **Folder headings:** a folder where some files aren't checked says "Watching 6 spreadsheets" instead of "Nothing to check", and the line under it says why: "3 spreadsheets are only online", "30 spreadsheets are over Attestory’s limits", or for a mix "5 spreadsheets weren’t checked: only online, password-protected, too large." An empty folder says "Waiting for spreadsheets" and "Add .xlsx or .xlsm files to Clients."
  - **Tray:** rows whose check couldn't finish come before the other open spreadsheets, so their reason stays among the rows shown.
  - **Faster:** the check worker stays loaded from one spreadsheet to the next; it forgets the ZIP parts it kept before checking another one.
- Desktop, monitoring trust:
  - **Looking for open spreadsheets:** Excel is asked for its open spreadsheets while the window is still opening. Until it first answers, the tray and the window say "Looking for open spreadsheets…" instead of "Nothing to check".
  - **Closed spreadsheets:** a spreadsheet closed with a possible mistake, or whose final check couldn't finish, has its own row, "Plan (closed)", with the final result. It counts with the others: "1 spreadsheet to check" for a possible mistake, "Some checks couldn’t finish" for a final check that didn't finish, "Review a closed spreadsheet" for something worth a look. **Show in folder** finds the file in Finder or Explorer without opening Excel; it goes with the notice, after five minutes or when the spreadsheet reopens. The tray icon's tooltip says the same.
  - **Nothing checked in a folder:** when no file in a folder with spreadsheets can be checked, the heading says "No spreadsheets checked in this folder" and the line under it says why, such as "All 5 spreadsheets are only online".
  - **Couldn't be checked:** a spreadsheet open in Excel that can't be checked, such as one not .xlsx or .xlsm or without a local copy, makes the heading "Some spreadsheets couldn’t be checked", where it used to stay "Nothing to check". New files in the folder waiting for earlier versions to compare make it "1 spreadsheet to review".
  - **Paused:** the tray has **Resume checking**. The heading "Checking paused" stands alone, without "Checking is paused." under it.
  - **Same names:** two spreadsheets with one name show as much of their folder as tells them apart ("North/Reports", "South/Reports"), on Windows too.
  - **Benchmark:** `python scripts/benchmark_desktop.py --native-release` times the folder scanner in a release build: 500 files, the folder summary, and the first and repeated scans of a 500,000-cell workbook.
- Desktop, tray tooltip: hovering over the tray icon now says what the heading says, instead of "FAIL (1 issue) • Budget.xlsx • 10:42". "2 spreadsheets to check" counts each spreadsheet once, open in Excel or found by the folder, as the tray's heading does; "Some checks couldn’t finish" when a check failed or stopped halfway and nothing else needs a look; "Nothing to check" when every open spreadsheet's last check found nothing; "2 spreadsheets waiting to be checked" for saved changes in the folder not compared yet. The icon's colours don't change. Linux's tray menu keeps its labels.
- Desktop, review status:
  - **Tray and window agree:** the tray lists the window's spreadsheets, one row each, with the same heading: possible mistakes in spreadsheets open in Excel, then those the folder found, now including the first look's, then the other open spreadsheets. The tray icon is red while the first look lists a possible mistake. The folder's rows come in the window's order: the latest changes first, then the first look's, hidden mistakes first. At most four rows show, then **View all (8)**. A row with a result opens it; only a row without one offers **Check now**.
  - **Straight to the review:** a folder's spreadsheet in the tray opens its review in the window, only for the same version; otherwise the window says the review has changed. A first-look row is shown in the first look's list.
  - **When it was checked:** rows say "Checked 8s ago", or "Last checked" while checking is paused.
  - **Waiting, said:** "2 spreadsheets waiting to be checked" for saved changes in the folder due to be compared and not compared yet: once the quiet minutes after a save are over, or once the spreadsheet is closed in Excel, so not while someone is still editing; "Waiting for Excel" when Excel isn't answering and nothing else needs saying, where the heading used to stay as it was; "Waiting for a save" for a spreadsheet open in Excel not saved yet. The tray icon is grey, not green, while saved changes wait to be compared.
  - **Same names:** two spreadsheets with one name show their folder.
  - **Hidden sheets:** a group of cells on a hidden sheet says so too, and a check of an unchanged save keeps saying it.
  - **Faster on older macOS:** where WebKit can't unpack Excel files itself, the check reuses parts it already unpacked when every byte matches, instead of asking the app again.
  - Findings, severities, codes, JSON and alert rules are unchanged. The shared core is unchanged.

- Desktop, clear words:
  - **Hidden sheets:** a possible mistake on a hidden sheet says "on a hidden sheet" in the first look and on the file's screen, since Show in Excel can't select a cell there. Show in Excel then says how to unhide the sheet (right-click a sheet tab, Unhide), or that Excel's Unhide doesn't list a sheet set to "very hidden". Attestory still never unhides anything.
  - **Folder out of reach:** what the first look found stays listed and counted while the folder can't be reached; the files didn't change. Nothing is checked until it is back.
  - **Folder out of reach, what to do:** the line names the folder and says what to do if it was moved: "We can’t reach Clients. If you moved or renamed it, choose it again with Change in Settings. We’ll keep trying."
  - **File gone when Excel closes it:** no more "Final save could not be fully checked" for 5 minutes when nothing could be read. For a file in the watched folder there is no line, since the folder says it can't reach it or counts it as missing; elsewhere the line says "Moved or deleted before its final check". A result found before stays.
  - **Error cells:** several kinds of error are named, not "Excel errors": "2 cells show #DIV/0! or #REF!", "2343 cells show #REF! and other errors".
  - **Subfolders:** a spreadsheet open in Excel, or with a possible mistake after a save, shows its subfolder under its name ("2024", "Archive/Q3"), as the first look's rows already did, so two files with one name can be told apart.
  - **New files:** the folded line says "1 other new spreadsheet" or "4 others, new or changed", not "changed" for a file that is new.
  - **One word for the file:** the window and its messages say spreadsheet, never workbook or worksheet ("Reading spreadsheet…", "This spreadsheet is too large to check.").
  - Findings, severities, codes, JSON and alert rules are unchanged. The shared core is unchanged.

- Desktop, hidden mistakes first:
  - **What nobody sees, first:** a cell that shows #REF! or #DIV/0! is seen by anyone who opens the spreadsheet; a sum that adds a cell twice, or a formula replaced by a number, is not. The sentence under a spreadsheet's name, the first look, alerts and the file screen's list now name such hidden mistakes before error cells.
  - **Error cells together:** with a hidden mistake, the first look says the error cells in one go: "A sum adds some cells twice · Plan!K569, and 14 cells show #REF!". "Show in Excel" opens the hidden mistake's cell.
  - **First look order:** spreadsheets with a hidden mistake are listed before those with only error cells. Otherwise rows keep the order they arrived in, so a row only ever moves down.
  - Findings, severities, codes, JSON and alert rules are unchanged. The shared core is unchanged.

- Desktop, no false alarms:
  - **Excel with nothing open (macOS):** Excel 2016 for Mac with no workbook open can fail to list its workbooks while it still answers. That is an empty Excel, not a silent one: no more "Excel isn’t answering… allow Attestory in System Settings → Automation", and the tray turns green. A timeout or a refusal still counts as not answering.
  - **Closed in Excel:** a spreadsheet of the watched folder closed in Excel is checked by the folder right away, not after ten quiet minutes, so a possible mistake found while it was open doesn't drop out of the heading for minutes.
  - **One row per spreadsheet:** a spreadsheet open in Excel that the folder also flags shows once and counts once, in the window and the tray: Excel's row when Excel's own check found a possible mistake, the folder's otherwise. A spreadsheet the first look lists counts once too, after "Show in Excel" opens it or after a save finds another possible mistake; both rows stay.
  - **Heading in step:** the heading follows the folder's progress with the line under it, so it no longer says "Checking spreadsheets…" above "98 of 136", or "Can’t reach Clients" above "Getting started".
  - **Not watched, apart:** files over the 500-file limit have their own line ("30 spreadsheets aren’t watched") apart from the files that couldn't be checked ("2 spreadsheets couldn’t be read"), instead of one "32 spreadsheets weren’t checked".
  - Findings, severities, codes, JSON and alert rules are unchanged. The shared core is unchanged.

- Desktop, calm heading:
  - **Normal files:** files only online, password-protected or too large keep the heading "Nothing to check", with "4 spreadsheets weren’t checked" below. "Some checks couldn’t finish" is only for a comparison or first-look check that failed or stopped halfway, a file that can't be read, or a saved list that can't be opened. A spreadsheet open in Excel and not saved yet, or not .xlsx or .xlsm, isn't a failed check either.
  - **Folder out of reach:** the heading says "Can’t reach Clients".
  - **Excel not answering:** Excel refuses calls while someone types in a cell or a dialog is open. A short silence changes nothing on screen. After 30 seconds, one line says "Excel isn’t answering. Attestory will try again." instead of "Connection lost" on every row, and the folder heading stays. A spreadsheet without a check says "Save it to check it.", not "Not checked while paused."
  - **First start:** the window shows nothing until it knows whether setup or the list comes first, never "Nothing to check" before setup.
  - The tray uses the same heading. Findings, severities, codes, JSON and alert rules are unchanged. The shared core is unchanged.

- Desktop, honest status:
  - **Checking, not "Nothing to check":** until the first look of a folder is done, the window and the tray say "Checking 500 spreadsheets" with how many are left, also after a restart in the middle of it. The first look now rests twice as long as each check took, so it uses about a third of one processor core and takes longer; changes to watched files still go first.
  - **Large files:** a file too large to read in full says "Too large to check" when first seen and "Changed, but too large to compare" only after it changed. It is counted with the files that aren't checked, not as unreadable.
  - **Over 500 spreadsheets:** Attestory watches the 500 most recently changed. A file that changes later takes the place of the quietest one, but never of a file with an unreviewed change or a possible mistake. The others are said once, "30 spreadsheets aren’t watched. Attestory watches up to 500", with a smaller folder suggested, instead of "couldn’t be read" on every row.
  - **Damaged saved list:** the window says only that the saved list can't be opened, not also "We can’t reach this folder".
  - Findings, severities, codes, JSON and alert rules are unchanged. The shared core is unchanged.

- Desktop, before release:
  - **Change order:** a spreadsheet's changes come in a useful order: changes worth a look, changed numeric inputs, new or changed formulas, then text and labels folded into one row ("12 text changes"). Each group keeps the sheets' order.
  - **Grouping:** neighbouring formulas with the same label, edit and relative formula are one row ("Total revenue ($M), 5 years: new formula").
  - **Precision** — The review shows full numbers when rounding would hide an edit and keeps those edits in the count.
  - **Review status** — Unrelated saves keep unresolved formula overwrites visible. Manual folder reviews update the list immediately. Incomplete checks have a separate status.
  - **Location** — The review shows the workbook name and cell addresses alongside readable labels.
  - **macOS** — Removed a regular expression that prevented startup on older WebKit versions.
  - **Long names:** a long name keeps at least half of its row. Name and value are each cut at two lines, with the full text on hover, and on a narrow window the value goes under the name.
  - **Column headings:** a heading must look like one: a year, a date, or at most 20 characters and three words. It may come from a heading row further up, above other rows of text and numbers, when it covers most of the row's filled columns; years must run in order. When that isn't clear, the row label stands alone. Labels are cut at a word, never inside a parenthesis.
  - **Same name on other sheets:** when rows on different sheets would read the same ("Date, EPMI"), each gets its sheet: "Date, EPMI (LOSSES)".
  - **Many possible mistakes** — Related findings share a range summary. Open the first cell in Excel or review individual cells ten at a time.
  - **Settings:** one row for the folder, three switches and quiet links. "About your data" holds how checks work, the limits, the storage and what stopping deletes. "Stop watching" asks first. The folder line counts files as the list does ("38 spreadsheets are only online").
  - **Setup and first scan:** setup says one sentence. In the first scan's summary, a spreadsheet with a possible mistake shows its first such cell in Excel. "Compare", "No" and "Choose another earlier file" sit under the file's name, and "Mark 2 as seen" is plain.
  - **Linux:** the app compiles on Linux. Show in Excel's cell check was built only for Windows and macOS. CI now compiles and tests the app on Linux too.
  - Findings, severities, codes, JSON and alert rules are unchanged.

- The desktop app is redesigned as one minimal product. Spreadsheets saved in Excel and spreadsheets in the watched folder share one list and one screen. The list shows each possible mistake with an orange tile and one sentence, folds the rest into "3 others changed", and always mentions files that weren't checked. A spreadsheet's screen names each possible mistake by its row label and column heading, or by its address, with **Show in Excel**, **Copy old formula** when a formula was lost, and **It's intentional**. For a folder spreadsheet that asks once, in place, before accepting the whole version. **Details** opens the full report, unchanged. The tray and alerts share the window's titles and sentences: an alert reads "Q4 Forecast" / "A formula was replaced by a number at Revenue!B4." Colours, three text sizes, spacing and corners come from one file. **Show in Excel** (formerly **Go to cell**) also opens a closed spreadsheet the system's normal way and selects the cell. It accepts only a watched or open spreadsheet, says where to go when Excel can't select it, and says when the sheet is hidden or the file changed since the comparison. Settings say when the version is more than 90 days old, and **Check for updates** opens the downloads page. Findings, severities, JSON, alert rules and storage are unchanged.

- `compare` fails a formula left pointing to a moved row again when the row labels repeat (loans all labelled `Active`, a `Total` every few rows, a unit such as `USD` beside the amounts), even when the cells hold the same values: the label can't tell the old line from the new one. A formula reading a row whose label is long (up to 200 characters) that didn't move no longer fails.

- `compare` no longer fails four kinds of correct edits that move formulas. A new line inserted with its own assumption label, and a formula whose cells still have the row labels and contents they had (two tables side by side that got a line at different rows), pass. A formula that moved, to the same label elsewhere on the sheet or along its row into a new column, is a `formula_removed` or `formula_replaced` finding for review (`detail: "moved"`), not a failure. A formula whose cells kept their labels but not their contents is a `references_not_updated` finding for review (`detail: "uncertain"`) that says it may still point to the old position. Scripted insertions, deleted formulas and stale references elsewhere still fail.

- ERR002 treats single-cell SUM copies as review items and recognizes subtotal cancellation before multiplication by a separate cell.

- The CLI, desktop and web checker say “No formulas to check” for clean values-only workbooks.

- ERR006 groups unrecognized error text from other spreadsheet programs into one warning per workbook.

- STR001 is quieter on short lists of links and different measures, but still shows a dropped input, a link one row or column off and a large typed adjustment. Compare still checks new and changed formulas.

- The folder watcher's first scan now shows one short summary, once, when there is something to say: spreadsheets with an earlier version (the newest of each family compared with the one before it, **Not the same file** to remove a pair) and spreadsheets with a possible mistake (the `attestory lint` rules on each starting copy, possible mistakes only, in one sentence such as "14 cells show #REF!"). Files that couldn't be checked are counted. It reads only Attestory's own copies, changes no starting copy, never alerts and goes away for good with **Done**.
- The folder watcher, for its first testers. A new file whose name matches an earlier one once copy numbers, "copy", version marks and dates are left out asks **Compare with Budget v3.xlsx?**, suggesting the most recently changed match that shares at least half of its sheets, with the most likely others first under **Choose another earlier file**. A renamed or moved file keeps its saved copy quietly; a deleted one is no longer a failed check and can be removed from the list. Changed cells are named by their row label and column heading in the list, the changed inputs and alerts (hidden by private alerts). Accepting a version or several files says **Mark as seen**. The folder report says "Possible mistake" and "Worth reviewing", and lists changed inputs after possible mistakes, not again under "Other changes". Files only online and password-protected workbooks are counted on one line each, with how to include online files, and their first copy is a starting point.

- Desktop folder reviews explain the initial scan, replace stale reports when a newer save arrives, and ask for confirmation only before accepting possible mistakes. A version with only changes worth reviewing is accepted with one click, and **Mark all as reviewed** includes it. A folder alert isn't repeated when a line is inserted above the problem, or after a restart when the open workbook's check already alerted it; a second problem still alerts.

- First-run setup offers launch at login on Windows and macOS. Both platforms show folder setup, scan progress, live coverage in the tray and recovery options for interrupted checks.

- Desktop reviews highlight changed numeric inputs. Moving an existing error with an inserted row no longer triggers a new alert.
- `compare` fails a formula that seems to have moved along its row into a new column again when it reads no cell through a reference whose column isn't fixed (`=10`, `=$F$3*10` alone there), unless a formula from the same old column that does moved to the same column with it (a loan payoff beside the sale). Unresolved references alone no longer make unrelated edits fail the input checks.

- Attestory on Windows and macOS can watch one local folder and show what changed since you last looked. Stop watching to delete the local copies.

- A halved SUM over separate detail blocks and their subtotals no longer fails ERR002. Nested totals still count as overlaps.

- Lint and compare recognize equivalent additions written with SUM or + when the saved inputs are numeric or blank.

- Lint and compare no longer flag a pattern break for local references that differ only in anchoring or the current sheet prefix.

### New checks

- `ERR001` also reports `XLOOKUP` and `FILTER` ranges that drifted apart when
  the formula was copied, one range fixed with `$` and the other not:
  `=XLOOKUP(k,$A$2:$A$99,C3:C100)` returns the value one row below the key it
  finds, and `=FILTER($C$2:$C$99,A3:A100="North")` keeps each row by the test
  on the row below. The return range and the array may be tables several
  columns wide. Ranges fixed alike, of different lengths, or read next to the
  same range on purpose (`A3:A10<>A2:A9`) are left alone. Only the ranges a
  `FILTER`'s test reads row by row are compared, not a list it looks in
  (`MATCH(A2:A99,list,0)`). `compare` fails an edit that adds
  such a formula, as it does for the other `ERR001` functions.

### LET formulas

- The rules read a `LET` variable as what it holds, so a mistake written with
  `LET` is found as it is without it: `=LET(k,A2:A10,v,B3:B11,SUMIF(k,"x",v))`
  is the same misaligned `SUMIF` to `ERR001`. `ERR001`, `ERR002`, `ERR005`,
  `STR003`, `PERF002` and `REF001` now see the ranges and text a variable
  holds. `COMP001` still reports `LET` as needing Excel 2021. A `LET` that
  would write out to more than a few times its length, such as variables
  built from variables used several times each, is read as written.
- `ERR007` finds circular references through `LET` formulas. Before, any
  formula with a `LET` or `LAMBDA` variable was left out, as one using a name
  the workbook doesn't define is. For the same reason, `compare` counted such a
  formula saved without a result as reached by every edit; it now follows the
  cells the formula reads.

## 0.6.0 - 2026-12-24

The Python package 0.6.0 and the desktop preview 0.3.0 check workbooks with the same rules.

### New checks

- **ERR009**: a date typed as text in a formula (`=B2-"01/02/2026"`), which Excel
  reads by the computer's regional settings, so the result depends on who
  opens the workbook. A warning, on by default.
- `ERR002` also warns about a sum that adds some cells twice (`=C2+C3+C4+C3`,
  or `=B6+B3+B4` where B6 already adds up B3 and B4), a new finding kind
  `cell_counted_twice`.
- `compare` fails an edit that makes a sum add some cells twice
  (`cell_counted_twice`, the double count `ERR002` warns about), such as
  `=B2+B3+B4+B3` or a subtotal added with cells it already adds up.
- `STR003` also reports a total that leaves out rows of formulas built like
  the rows it adds up (`=SUM(D2:D9)` above `D10: =B10*C10`), not only typed
  numbers.
- A `VLOOKUP` or `INDEX` that reads columns by position fails with
  `lookup_columns_reordered` when columns inside its range were moved past
  each other. Its formula is unchanged, but it matches on or returns another
  column.
- `ERR006` findings point at the cell where an error starts, not at the first
  cell that shows it, and say how many of their cells use a cell showing an
  error, refer to deleted cells or hold the error as a pasted value. The JSON
  gives the counts as `causes`.

### Comparing versions

- Comparing a workbook whose columns were reordered in Excel no longer
  reports its moved formulas as removed or changed (#261). Columns are
  matched by content that occurs once on each side: the whole column, its
  typed values, then its labels.
- Formulas that moved with inserted or deleted rows are no longer reported
  at their old addresses (#262).
- `compare` reports rows a sort reordered as one `rows_reordered` finding
  (information), not each moved cell as an edit: a block of rows holding the
  same rows before and after in another order, each row unchanged. Formulas
  elsewhere whose results changed, such as one still reading a moved row by
  address, are still listed. A sort that brings the last row to the top is no
  longer read as a row inserted above it.
- `compare --recalculate` finds LibreOffice in its usual install folder when
  `soffice` isn't on PATH: `/Applications/LibreOffice.app` on macOS,
  `Program Files\LibreOffice` on Windows, `/opt/libreoffice*` on Linux.

### Fewer false alarms

- `ERR001` no longer reports ranges of the same size that share no row (no
  column, for ranges across a row), such as amounts in `B10:B12` summed by
  the regions in `A2:A4`, or a table on another sheet (#267–#271): a table
  laid out apart from its criteria is deliberate. `compare` no longer fails
  an edit that adds such a formula. Ranges that share a row (`B3:B10` with
  `A2:A9`) and a SUMIF sum range written at another size are still reported.
  On the lab's corpus this removes 171 of 2,425 findings (847 of 28,683
  cells), in 25 workbooks, none of them an offset of one or two rows.
- `STR001` reports fewer deliberate exceptions: the first cell of a series
  that reads the cell before it, a date series that skips days, a cell in line
  with the next block past a blank cell, and a whole row or column that differs
  from the lines beside it the same way. On a corpus of 3,161 real workbooks
  this removes 46% of its findings and none that the workbook's author later
  fixed.
- `STR001` no longer takes a subtotal under its block for a broken row
  formula: `=SUM(D2:D5)` below a column of `=B*C` was reported with the
  advice to change it to `=B11*C11`. `compare` gave the same advice for a
  subtotal an edit added. A sum inside a run of the pattern is still reported.
- `STR003` no longer reports a total that leaves out a sub-total: a row
  left out whose number equals the sum of the numbers above it
  (`E16: =SUM(E7:E14)`, where `E15` already holds the total of `E7:E14`).
- `ERR007` no longer reports a loop for a range that ends in `OFFSET` or
  `INDIRECT`, such as `B9: =SUM(B5:OFFSET(B9,-1,))`: the cell named inside
  `OFFSET` only anchors the range, and its value isn't read.

### Fixed

- The in-browser checker and the desktop app load on Safari before 16.4 and
  the WebKit of older macOS: two patterns in the checker used regex
  lookbehind, which those browsers reject, so the whole checker failed to
  load.
- A workbook of many long formulas no longer needs gigabytes of memory: what
  is worked out per formula (its tokens, calls and references) is kept for at
  most about 4 million characters of formulas per kind, not 65,536 formulas.
  A sheet of 38,896 formulas of 5,000+ characters peaked at 1 GB instead of
  growing past 4.6 GB. Reading it takes 8 s instead of 21 s. The desktop app
  and browser check, which ran out of memory on it, now finish.
- A formula that can't be read, such as one with a `)` that closes nothing
  (`=A5*B5)`) or a note typed after `=` (`=(Units*Cost)/# of Weeks`), no
  longer stops `lint` or `compare` on the whole workbook: the other formulas
  are still checked.
- `ERR005` and `compare` read `TRUE` and `FALSE` as `MATCH`'s match type, as
  Excel does (1 and 0): `=MATCH(k,A2:A9,TRUE)` on unsorted data was missed.
- `ERR005` and `compare` read `TRUE()` and `FALSE()`, as LibreOffice Calc
  saves a typed `TRUE`, as the values. An approximate lookup on unsorted data
  in a workbook last saved in Calc was missed.
- The in-browser and desktop `compare` no longer stops with "Formula out of
  range" when a changed formula sits left of (or above) neighbours whose
  pattern, written in its place, would reach past the edge of the sheet. It
  skips that cell's expected formula, as the Python `compare` does.
- openpyxl's warnings about parts of a workbook it skips (a header or footer
  it can't parse, a print area it can't set) no longer appear on stderr.

### Feedback and reports

- Feedback by email: hello@getattestory.com is in the website footer, the
  README and the issue forms, for anyone without a GitHub account. A rule's
  finding in the browser checker and the desktop app has "Report a false
  alarm", which opens an email naming only the rule, the version and the
  platform, never the workbook, its sheets, cells or formulas. Desktop
  Settings has an About section (version, what's new, send feedback,
  website); the app opens only those pages and that address.
- Saved reports end with "Checked locally with Attestory · getattestory.com"
  and "No workbook data was uploaded by Attestory".
- `attestory --version` shows the installed version.

### Command line and docs

- `attestory notify` is hidden from `--help` and the docs now use
  `attestory compare` for agents that edit the file on disk. The desktop app
  stopped reading its inbox when it moved to the workbooks open in Excel, so
  `notify` only ran the check. It still works, with the same exit codes, for
  existing scripts.
- `attestory --help` uses the shared tagline: "Catch Excel mistakes before
  they become expensive."
- The README leads with the install for people arriving from GitHub, and the
  website shows a 40-second demo of the desktop app.

### Development

- The version benchmark's Excel column reorder writes ranges as Excel saves
  them. Its new `lookup_columns_reordered_by_excel` regression swaps columns a
  lookup reads; the `columns_reordered_by_excel` control no longer does.
- CI runs the version benchmark on every pull request, with the base branch's code and with the
  change, and fails when a regression is newly missed or a legitimate edit newly fails
  (`scripts/compare_benchmarks.py`). It is a required check before merging.

## 0.5.1 - 2026-12-13

- [Optional recalculation](docs/INTEGRATIONS.md#unattended-recalculation)
  is available through `attestory compare --recalculate` and Python
  `compare_workbooks(..., recalculate=True)`. LibreOffice Calc processes
  temporary copies of trusted workbooks. Terminal, HTML and JSON reports
  show coverage. Unavailable recalculation returns `INCOMPLETE` (exit 3).

- ERR001 checks grouped and unary-plus MATCH calls, skips adjusted positions
  and keeps checking known pairs alongside dynamic criteria (#252, #253, #254).

- Excel addresses with lowercase letters now work in the range, subtotal
  and circular reference checks (#246).
- ERR002 catches split additions that duplicate a subtotal’s details and
  recognises when subtraction or division by two leaves one copy (#247, #248).
- Comparing a SUM with its replacement by a numeric formula such as `=30`
  now fails with `reference_replaced` (#249).
- ERR002 recognises subtotals split across adjacent SUM arguments or with
  zero added. It accepts an exact double sum multiplied by 0.5 (#255, #256).

- The [challenge page](https://attestory-hq.github.io/attestory/challenges/) lets contributors play the Sales cases, see open reports and track results across releases.
- CI reports a standalone lint scorecard for 38 labelled lookup, conditional
  sum and subtotal cases in Python and JavaScript.
- The checker’s desktop and browser first screens now share the approved
  worksheet composition. The README capture and social card use the same
  two-column Sales example, with visual comparison evidence for launch review.

## 0.5.0 - 2026-12-12

- ERR002 and ERR005 recognize ranges in redundant parentheses. ERR002 also
  recognizes a subtotal enclosed in parentheses.
- PASS reports now say that no finding reached the failure threshold; warnings
  or advisories may still appear.
- Pull requests now split shared-engine parity, desktop Rust tests and release
  packaging, with superseded-run cancellation and lock-aware Cargo caches.
- Desktop preview releases now publish one Windows x64 portable executable and
  one universal Mac DMG. MSI/NSIS and Linux packages remain retired from new
  default releases; older public assets are preserved.
- The public workbook challenge has a 1200 × 630 social card, published with
  absolute Open Graph and Twitter metadata.
- When reading a double-count finding, use `location` for the total and
  `subtotal_locations` for its contributing subtotals (formerly in `locations`).
- Compare no longer reports a changed numeric literal as a newly added constant.

### The first five minutes

- **ERR001 says what it knows and leaves intent open.** Instead of "each value
  is matched with the wrong row … the result is just wrong", it states the
  offset and asks: "Each value is matched with the Region one row above it.
  Check whether that offset is intentional." It names the other range's
  column header when the cell at the head of the range is a text label
  (otherwise "its criteria"), says above, below, to the left or to the right,
  and counts the rows or columns. INDEX/MATCH says which value it returns
  ("one row below the matching Region"). The next step starts "If it isn't
  intentional, …". The finding's JSON gains `header` and `direction`
  ([docs/JSON.md](docs/JSON.md)); nothing else changes.
- **`attestory demo` starts with lint.** It checks a sample sales workbook
  whose total's SUMIFS ranges start a row apart (FAIL, ERR001), checks it
  fixed (PASS), then compares an edit as before (FAIL). It writes
  `Sales.xlsx`, `Sales_fixed.xlsx` and an HTML report for each check.
- **The browser checker:**
  - "Try a sample" checks that sales workbook, and it's shown, already
    checked, on the first visit.
  - An ERR001 finding shows the formula with its two ranges in two colours,
    and the offset in words.
  - "See it fixed" checks the fixed sample, so the finding clears.
  - "Check again" re-reads your own workbook after you fix it in Excel, in
    Chrome and Edge, which can keep a handle to the file. Other browsers ask
    you to drop it again.
  - The comparison sample is under "Or see an edit compared".
  - The page now makes no network request at all. It no longer loads its
    web font, and a Content-Security-Policy blocks any request.
- The GitHub Pages workflow installs the package before testing the page:
  the tests it runs import the CLI, which it didn't install.

### Python API: two functions, the two commands

The public API is now exactly `lint_workbook`, `compare_workbooks`,
`WorkbookReadError` and `__version__`, plus `notify_app` (see `attestory
notify` below). Both check functions take paths or bytes,
return the reports `lint --json` and `compare --json` print
([docs/JSON.md](docs/JSON.md)), and can write the HTML report
(`html_report=`). The commands are built on them.

| Removed | Use instead |
|---|---|
| `verify_excel_edit`, `audit_excel_edit`, `edit_and_verify_excel` | `compare_workbooks(original, edited, filename=...)`; read `outcome` instead of `status` and `verified`, and the report's `findings` list instead of the old `findings`, `cell_findings`, `record` and `diff` |
| `prepare_excel_edit`, `PreparedExcelEdit` | Keep the original bytes yourself; `compare_workbooks` never changes them and reports their SHA-256 as `baseline_sha256` |
| `ExcelEditResult` | The report dictionary |
| `ExcelEditResult.receipt`, `receipt_html`, `receipt_sha256` | `html_report="report.html"` |
| The edit API's finding kinds (`hardcode_override`, `formula_to_blank`, `missing_formula_cell`, `formula_change`, `value_change`, `rule_violation`, `formula_error`...) | The report's finding kinds (`formula_replaced`, `formula_removed`, `formula_changed`, `value_changed`, `new_error`...; [docs/JSON.md](docs/JSON.md#finding-kinds)) |
| Checking a candidate with no original (`verify_excel_edit(None, candidate)`) | `lint_workbook(candidate)` |

- New: `lint_workbook(workbook, *, select=None, ignore=None, html_report=None)`.
  Unlike `attestory lint`, it reads no settings file.
- `compare_workbooks` gains `html_report`.
- Errors: `FileNotFoundError` for a missing file; `attestory.WorkbookReadError`
  (a `ValueError`) for a file that isn't a readable `.xlsx` or `.xlsm`
  workbook, where 0.5.0 raised a plain `ValueError`; `ValueError` for invalid
  rules, change lists and rule codes; `OSError` when the HTML report can't be
  written.
- `attestory lint` now refuses files that aren't `.xlsx` or `.xlsm` by name,
  as `compare` does.
- `compare --json`, when its HTML report can't be written, prints the
  [error output](docs/JSON.md#compare-error) instead of the report with an
  `error` added.

### Desktop app: checks the workbooks in use

The desktop app ([desktop/README.md](desktop/README.md)) no longer watches
folders you add or keeps a baseline of every workbook in them. It checks
only workbooks in use, and forgets them afterwards. No folders to set up,
no history, no network.

- **Open in Excel.** Found from the lock file Excel keeps next to an open
  workbook (`~$Model.xlsx`), also when it was opened before the app started.
  The app copies the workbook as opened into its private `session/` folder.
  Each save, once the saves stop, is compared with that copy and linted, in
  one result. When Excel closes the workbook, a pending save is checked,
  then the copy is deleted and the workbook forgotten.
- **Saved by a program.** A `.xlsx` or `.xlsm` an AI agent or a script
  wrote, with no lock file, is linted once the write settles ("Saved by a
  program, not open in Excel: checked on its own"). It's listed until 5
  minutes after its last write.
- **Locations, not tracked folders.** Your Desktop, Documents and Downloads
  folders and every synced OneDrive or SharePoint folder, by default. You
  can add and remove locations. They're watched for file events only: a
  workbook nothing touches is never read.
- **Notifications** only when a save brings a problem or a change worth a
  look that the check before didn't find, naming the file and the first
  cell. A pass stays quiet.
- **The tray popover** lists the workbooks in use with their latest result
  and report.
- **A first-run window**, shown once: what the app does, its locations, the
  macOS folder permissions, and turning on notifications.
- **Checks in the background.** If the hidden window doesn't answer a check
  within 30 seconds, the workbook shows "Couldn't be checked" and the check
  is retried once. On macOS 14 and later, the hidden window isn't slowed
  down.
- **Removed:** tracked folders, pausing a single folder, the workbook list,
  baselines and approvals ("Approve as Saved"). The app keeps the newest
  100 reports (it kept 500 receipts).
- **Upgrading from a preview build** happens silently: tracked folders are
  added to the locations, receipts move to `reports/`, and baselines are
  deleted. An unreadable settings file falls back to the defaults.
- New sources of workbooks plug in behind one Rust trait,
  `WorkbookSource` ("Adding a source" in desktop/README.md).

### Desktop app: pinned workbooks

Pin the few workbooks you care about most. They're checked whenever they
change, even when they aren't open, against the last version that passed.
Pinning is free and on by default; nothing is pinned until you pin it.

- **Pin and Unpin** on each workbook in the window and the tray popover, or
  drop workbooks onto the window. The popover lists pinned workbooks first,
  each with its latest result.
- **The baseline** is the version when you pinned it, then each version
  whose comparison with it passed. A save that fails never replaces it.
  **Reset baseline** accepts the current version. Baselines are kept in the
  app's `pinned/` folder, and deleted on unpin.
- **Anywhere.** A pinned workbook outside the locations is watched through
  its own folder, for that file and its lock file only.
- **Open in Excel**, it's still compared with the version as opened. When
  the baseline is a different version, it's compared with that too, and
  both results are shown.
- **Renamed** in its folder, the pin follows. **Deleted**, it's shown as
  "Pinned • not found" and stays pinned.
- **"Only alert me about pinned workbooks"** (off by default): the tray
  colour and notifications follow pinned workbooks only.
- **`--pin <path>` and `--check <path>`** when launching the app. A second
  launch hands them to the running app. The Explorer and Finder menu items
  that would use them aren't there yet: they need installer and signing
  work, described in desktop/README.md.

### `attestory notify`: agents show their edits in the desktop app

```sh
attestory notify edited.xlsx --before original.xlsx --source claude
```

- **Checks the edit** like `attestory compare` (or `attestory lint` without
  `--before`, with the default rules). It prints the same result and exits
  with the same codes, so it's useful without the app. `--change-list
  requests.yaml` checks the requests too; it needs `--before`. `--json`
  prints the report with `sent_to_app` added.
- **Tells the desktop app** when it's running (its heartbeat,
  `app-running.json`, is under 90 seconds old). It writes a request file
  into the app's `inbox/` folder, whole or not at all, and says "Sent to the
  Attestory app". There's no socket or network: they share a folder.
- **The app** copies `before` at once (the agent may delete it), and checks
  the edited workbook straight away, wherever it is. It's compared with that
  copy and the change list, and listed as "Edited by claude" for 5 minutes.
  A workbook already listed as saved by a program becomes that comparison.
  Requests the app can't use, or over 10 minutes old, move to
  `inbox/rejected/` with the reason.
- **Python:** `attestory.notify_app(after, before=None, change_list=None,
  source="agent")` returns whether the app was told. It runs no check.
- `ATTESTORY_APP_DIR` sets the app's data folder, for the app and `notify`.
- The request and heartbeat formats are in
  [docs/JSON.md](docs/JSON.md#desktop-app). [AI tools](docs/AI_TOOLS.md)
  and the [change list skill](skills/claude-excel/SKILL.md) now have agents
  that edit files on disk keep a copy before editing and run `notify` after
  saving.

### New lint rules (experimental)

- **ERR008: a formula that refers to deleted cells behind a result.** When a
  formula still refers to `#REF!` (a row, column or sheet it used was deleted)
  but `IFERROR`, an `ISERROR`/`ISNUMBER` test or an `IF` branch keeps the error
  out of its result, the cell shows a plausible value: a total that skips a
  line, a lookup on a deleted table returning 0. ERR006 only sees cells that
  show an error. Off by default; `--select ERR008` runs it. Python and JS.

- **STR003: a total that leaves out the numbers right above it.** A column
  total `=SUM(B2:B9)` in B11 while B10 holds a number: Excel doesn't extend
  a total's range to a row added right above the total. Worth a look, never a
  failure; only typed numbers count (a formula right above a total is
  usually a subtotal), and it's skipped when the neighbouring totals stop at
  the same row (the layout), when another formula adds the cells up, and for
  gaps of three rows or more. Off by default; `--select STR003` runs it. Python and JS.

- **STR004: the same number typed into many formulas.** A number typed into
  formulas built three or more different ways on one sheet (a rate in a tax
  line, a margin and a forecast) is listed once per sheet, with every formula:
  if it's an assumption, a copy missed when it changes keeps the old value.
  Units, calendar numbers, years and positions (a lookup's column) aren't
  counted; trade-specific constants can't all be told apart, so the message
  says the number may be a fixed constant. Worth a look, never a failure. Off
  by default; ERR003 stays off by default too. Python and JS.

### Changed

- **Severity by what each finding shows.**
  - ERR005: when the only value out of order is a heading at the top of the
    lookup range, above values in order, the finding is a warning
    (`review`) that names the heading; other unsorted data stays an error.
  - ERR007: a loop that runs only through the results of `IF` functions is a
    warning; a loop that exists whichever way the conditions go stays an
    error (a warning too with iterative calculation on, as before).
  - Advisories (`info`): ERR003, STR004, PERF001 (all functions, not only
    NOW and TODAY), PERF002 and COMP001.
  - CALC001 is about coverage: its findings are advisories that never fail a
    workbook at any `--fail-on` level, and the report's `coverage` counts the
    formulas without a saved result. It used to be `review`.
- **`--fail-on error|warning|advisory`** (and `fail_on` in lint settings,
  `fail_on=` in `lint_workbook`): the lowest level that fails a workbook.
  The default, `error`, is today's behaviour. A lower level also makes the
  rules that can reach it count toward `INCOMPLETE` when they stop at the
  time limit, so no level turns an unfinished check into a pass. Rule
  selection is separate: selecting an experimental advisory rule doesn't fail
  a workbook unless you ask for `--fail-on advisory`. Exit codes don't change.
- **Errors, warnings and advisories, in words.** Findings are shown as
  ERROR, WARNING or ADVISORY in the terminal (with a count of each), and as a
  labelled badge in the HTML report, the browser checker and the desktop app,
  not by colour alone. The JSON `severity` values (`blocking`, `review`,
  `info`) don't change.
- **What a lint report covered.** Lint reports have a `coverage` object
  (sheets, formulas, formulas without a saved result, rules that ran and that
  stopped), shown as a "Checked:" line in the terminal and in the HTML
  report's "What was checked" panel. It's counted from the workbook, whatever
  the findings.
- **Rule metadata in one place.** Each lint rule now records, separately,
  whether it's on by default, its maturity (`stable`, `experimental`,
  `deprecated`), the severities its findings can have, and whether its check
  decides the outcome. That last one used to follow the rule's code (`ERR`
  rules decided it); it's now stated per rule, with the same result for every
  rule today. The JS core's rule list is checked against the Python one, and
  [docs/LINT.md](docs/LINT.md#rules) has a table of every rule. No finding,
  severity or outcome changes.
- **ERR001 and ERR005 report a copied formula once.** A misaligned SUMIF
  copied across 100 columns, or an approximate lookup copied down thousands
  of rows into the same unsorted table, was one blocking finding per cell.
  Copies of one misaligned formula (ERR001), and lookups on one sheet into the
  same unsorted data with the same function (ERR005), are now one finding
  whose `locations` lists every formula, and whose explanation names how many
  there are. **JSON:** `lookup_on_unsorted_data` now gives the two cells of
  the data that are out of order in `references` (they were in `locations`,
  which now lists the formulas, as for other findings).
- **ERR002 finds subtotals written with `+`.** A total such as `=SUM(B2:B5)`
  over a subtotal written `=B2+B3+B4` (or `=SUM(B2:B3)+B4`) counts B2:B4 twice,
  as it does over `=SUM(B2:B4)`, but only the `SUM` form was recognised. A cell
  that adds an unbroken run of cells along one column or row with `+` alone is
  now a subtotal too, in lint and compare. Differences, cells with a gap
  between them and cells from two lines aren't.
- **STR002 is off by default and experimental.** Years, account codes and
  footnote markers typed in headings next to a column of numbers read as
  amounts left out of the column; such headings are common, so the rule
  reported more headings than amounts.
  `--select ALL` or `--select STR002` (or `select` in settings) still runs it;
  `attestory compare`, the desktop app and the browser checker no longer run
  it in edit checks, where an edit that replaces a number with text is still
  reported by the edit check's own check. It goes back on by default once it
  tells headings from amounts ([docs/LINT.md](docs/LINT.md#str002-numbers-stored-as-text-off-by-default-experimental)).
- **ERR002 recognises more ways of taking a subtotal back out.**
  `=SUM(B2:B5)-(B5)`, `=SUM(B2:B5)-SUM(B5)`, `=ROUND(SUM(B2:B5)-B5,2)`,
  `=-(SUM(B2:B5)-B5)`, `=(SUM(B2:B5)-B5)/1000` and
  `=IF(A1="",SUM(B2:B5)-B5,0)` are no longer reported as counting the
  subtotal twice, in lint, compare and the browser checker. `=ROUND(SUM(B2:B5),2)`,
  `=SUM(B2:B5)-ABS(B5)`, `=SUM(B2:B5)-IF(A1,B5,0)` and
  `=(SUM(B2:B5)-B5)/C1` still are.
- **STR001 never fails a workbook on its own.** In `attestory lint`, a
  formula with a typed number where its neighbours use an input (`=B4*0` for
  a waived fee among `=B2*$F$1`) is now an item to review, like every other
  STR001 finding: the check passes, the headline counts it as worth a look,
  not a problem, and the report shows it as a review card. Before, the
  outcome was PASS while the finding was `blocking` and the headline said
  "1 problem found". `attestory compare` still fails an edit that types a
  number over an input.
- **ERR005 reads date keys in the workbook's date system.** In a workbook
  using the 1904 date system, a date-formatted lookup key was compared as if
  it counted from 1900, 1,462 days too high: sorted keys mixing dates and
  plain numbers were reported as unsorted, and some unsorted ones were missed.
  Dates before 1 March 1900 were also a day off. Keys are now compared by the
  number the file stores, in lint, compare and the browser checker; the
  workbook snapshot records `date1904`.
- **"Report", not "receipt".** The HTML page the checks write is called a
  report: its title is "… (Attestory report)", its heading "Workbook check
  report" and its footer "Keep this report with the exact file…".
  `attestory lint` prints "Report:" for the page it writes. The browser
  checker saves "… - Attestory report.html". The JSON field is
  `html_report`; no public name says "receipt" any more.
- **The browser checker starts with one workbook.** It asks for a workbook
  to check, with "Compare with the version before the edit" as an optional
  second file. One file is still linted, two are still compared. It will be
  at [attestory-hq.github.io/attestory](https://attestory-hq.github.io/attestory/).
- **The README starts with lint**, then comparing two versions, and is
  shorter; the detail is in `docs/`.
- **A new roadmap** ([docs/ROADMAP.md](docs/ROADMAP.md)): one list of what's
  done, now, next and later. Attestory is free and open source, all of it;
  there is no paid plan.
- **Contributing:** a rewritten [CONTRIBUTING.md](CONTRIBUTING.md) (set up in
  minutes, a map of the repository, every test suite),
  [Writing a lint rule](docs/WRITING_A_RULE.md), [Rule ideas](docs/RULE_IDEAS.md),
  issue templates for false alarms, missed problems and rule ideas, a pull
  request template and a code of conduct.

### Moved

- `examples/rules.yaml` → `docs/examples/rules.yaml`.
- `docs/images/` → `docs/assets/`.
- `docs/examples/sample_receipt.*` → `docs/examples/sample_report.*`,
  regenerated with `attestory demo`.
- `docs/assets/terminal-receipt.png` → `docs/assets/terminal-report.png`.

### New checks in `compare`

- **A formula that now reads empty cells fails** (`reads_empty_cells`): its
  only edit pointed a reference at cells that are empty, where it read a
  value, so it calculates with 0. The usual cause is a reference copied along
  a row after losing its `$` signs: `=C3*(1-Inputs!$B$3)` becomes
  `=C3*(1-Inputs!C3)`. Part of the check "Formulas still use the cells they
  did".
- **A reference pointed at another filled cell, and a flipped sign, are
  named for a look** (`reference_repointed`, `sign_flipped`), not failed:
  fixing a wrong reference or sign looks the same as breaking a right one.
  The finding says it in words: "It now reads Inputs!$B$3 (Tax rate) where
  it read Inputs!$B$2 (Terminal growth)", "B6 is now subtracted where it was
  added". Identical ones side by side are grouped. They used to be a plain
  "formula changed".
- **A lookup key retyped away from its row's label fails**
  (`lookup_key_changed`): the row labelled Peer C looked up "Peer C" and now
  looks up "Peer B", so it shows Peer B's value under Peer C's label.
- **A number typed as text into an empty cell fails**
  (`number_stored_as_text`), when formulas use the cell and its column holds
  numbers: `SUM` skips it, so the total leaves it out without an error. A
  script writing `"300"` instead of `300` does this.
- **A typed number in other units fails** (`input_rescaled`, new check
  `units_kept`): an input that formulas use changed by 1,000 times or a
  thousandth (revenue 1,250,000 typed as 1,250), or a rate by 100 times or a
  hundredth (0.25 typed as 25). Numbers next to it changing by the same
  factor (a block converted on purpose) are for a look instead.
- Findings gain `instead_of`, the references a formula's new ones replaced
  ([docs/JSON.md](docs/JSON.md)). Same in the browser checker.

### Fixed

- ERR005 compared every key in Excel's overall order (numbers, then text,
  then TRUE/FALSE), so text among sorted numbers was an error
  (`1, "unknown", 2, 3` with a number looked up), text keys out of order
  above numbers were only a warning when text is looked up (`"Z", "A", 1, 2`
  with `"M"`), and numbers stored as text at the top were called a heading.
  The order that counts is now among the keys of the lookup value's type
  (read from the formula; otherwise the keys' main type), since an
  approximate lookup skips keys of another type: those out of order are an
  error; in order, with a heading above them or other types among them, a
  warning with its own wording. Findings gain `key_type` in the JSON
  ([docs/JSON.md](docs/JSON.md)). Same in the browser checker and the
  desktop app.
- ERR005 checked only the first approximate lookup in a formula that it found
  on unsorted data, so the outcome depended on the order of the formula.
  `=MATCH(2,A1:A4,1)+MATCH(2,B1:B3,1)`, with only a heading out of order in
  A1:A4 and B1:B3 unsorted, passed with a warning; written the other way
  round it failed. Every lookup is now checked, nested ones too; each table
  looked up is its own finding, the same lookup twice in a formula is listed
  once, and the findings come out in the same order whichever way the
  formula is written. Same in the browser checker and the desktop app.
- ERR001 reported only the first range out of line in a call: in
  `=SUMIFS(E1:E4,C2:C5,"x",A4:A7,">2")` it named C2:C5 (1 row apart) and
  not A4:A7 (3 rows apart). Each offset is now its own finding; ranges out
  of line by the same offset are still one. Findings in one cell are listed
  by offset, not in the order the formula's calls are written. Same in the
  browser checker and the desktop app.
- ERR001 listed a cell twice when its formula repeats a misaligned call, as
  `=SUMIFS(E1:E4,C2:C5,"x")+SUMIFS(E1:E4,C2:C5,"y")`: the finding's
  `locations` was `[D1, D1]` and its message counted "2 formulas on the
  Model sheet (D1, D1)". Each cell is now listed once. Same in the browser
  checker and the desktop app.
- ERR007 grouped every formula that uses its own result on a sheet into one
  finding and classed the group by its worst member. With `=IF(C1,A1,0)` in
  A1 (a warning: the loop runs only through an IF result), an unrelated
  `=B2+1` in B2 made both one error that called both uncalculable. Each loop
  is now classed on its own, and only loops of the same class are grouped:
  B2 is an error, A1 stays a warning, in the CLI, JSON and HTML report.
  Copied loops are grouped the same way. Same in the browser checker and
  the desktop app.
- ERR007 with iterative calculation on dropped the explanation that a loop
  runs only through IF results, and said Excel repeats the calculation
  "until the results settle". Both explanations are now given when both
  apply, the iterative one says Excel repeats up to its iteration limit and
  the results may not settle, and findings gain `through_if` and
  `iterative` in the JSON ([docs/JSON.md](docs/JSON.md)). No severity
  changes.
- `compare` let an edit make an ERR001 or ERR005 finding worse without
  failing, when the original already had one in the same cell: a lookup
  whose only out-of-order key was its heading (a warning) whose keys the
  edit put out of order (an error), more keys out of order, or ranges moved
  from one row apart to three. A finding now counts as the original's only
  when it is no more severe and shows nothing new: no key pair out of order
  and no offset the original didn't have, and no copy of the formula the
  edit added. Unchanged findings stay information, also after inserted
  rows or a renamed sheet; one that got milder (an error down to a warning)
  stays information too. When the edit fixed the first of several copies,
  the others no longer fail as new. A cell with two findings of one rule
  (two tables looked up, two offsets) has each matched with the original's
  for the same table or offset. Same in the browser checker and the
  desktop app. The JSON doesn't change.
- The release workflow's smoke test looked for the report the 0.4 demo wrote
  in `.attestory/reports/`; it now checks the 0.5 demo's report and runs
  `compare` and `lint`. Without this, publishing 0.5.0 would fail.
- ERR006 no longer fails a workbook for text that reads like an Excel error.
  A cell typed in as `#REF!`, or a formula like `="#REF!"`, is text; only a
  value saved as an error counts. Same in the browser checker.
- ERR001 missed two offsets: a `SUMIF` or `AVERAGEIF` whose sum range is a
  single cell (`=SUMIF(A2:A4,1,B3)` adds from B3:B5), and a range in
  parentheses (`=SUMIFS((B3:B5),A2:A4,1)`). Both are now checked, also in the
  browser checker.
- ERR002 (and `compare`'s subtotal check) reports a total that counts only
  part of a subtotal's cells twice (`=SUM(B3:B5)` over `B5: =SUM(B2:B4)`)
  and subtotals in `ROUND`, `ROUNDUP` or `ROUNDDOWN`, and no longer reports
  a total that takes the subtotal back out (`=SUM(B2:B5)-B5`). The finding
  names the cells counted twice in `references`, and says when a subtotal is
  rounded (`detail: "rounded"`). Same in the browser checker.
- `compare` failed an edit that inserted a row inside a named range: Excel
  grows the name over the new row, and that was reported as the name pointed
  elsewhere (`name_redirected`). A name's range now grows and shrinks with
  inserted and deleted rows and columns as in Excel; a name left at its old
  size is still reported. Same in the browser checker.
- Names over large ranges are read as their ranges, not cell by cell: a
  filter or print-area name over hundreds of thousands of cells no longer
  costs seconds and hundreds of megabytes, in Python or in the browser. A
  formula that uses a name over more than 10,000 cells isn't recalculated,
  as for a range that size. A name over several areas is shown as its areas
  ("Data!B2:B5, Data!D2") rather than every cell.

### Removed

- Most of `.gitignore`: it now lists only what this repository produces.

## 0.5.0

The command line and the Python API no longer keep local history. Each check
reads the workbooks it is given and stores nothing.

### Removed

- **Local history.** The commands `init`, `commit`, `snapshot-before`,
  `status`, `diff`, `report`, `approve`, `log`, `watch`, `keygen` and
  `verify-manifest` were removed, with the `.attestory/` folder they kept
  (snapshots, `history.json`, `changelog.md`, `rules.yaml`, receipts and
  signing keys) and the signed audit records. Existing `.attestory/` folders
  are no longer used and can be deleted. To keep a rules file, move
  `.attestory/rules.yaml` elsewhere and pass it with `--rules`.
- **Python API:** `snapshot`, `verify`, `verify_audit`, `load_public_key`,
  `deterministic_json` and `AuditResult`.
- **LibreOffice recalculation** (`commit --recalculate`). Formulas saved
  without a result are still calculated when simple; for others, open and
  save the workbook in Excel and compare again.
- **Excel only.** Checks of PowerPoint, HTML and CSV files were removed
  (#155); Attestory checks `.xlsx` and `.xlsm` workbooks.
- **Assistant integrations:** the Claude Cowork plugin, the ChatGPT Action
  (`attestory serve`) and the Claude Code hooks (`attestory install-skill`)
  (#136).
- **Dependencies:** duckdb, pyarrow, watchdog and cryptography.

### Added

- `attestory compare BEFORE AFTER`: compares a workbook before and after an
  edit and reports PASS, FAIL or INCOMPLETE. Options: `--json`,
  `--html-report PATH`, `--rules PATH` (`must_be_formula`, `assertions`) and
  `--change-list PATH`. Exits 0 on PASS, 1 on FAIL, 3 on INCOMPLETE and 2
  when it can't run.
- `attestory.compare_workbooks(before, after, *, rules=None, change_list=None,
  filename=None)`: the same report from paths or bytes.
- `format_version` in the JSON of `compare --json` and `lint --json`, and
  [docs/JSON.md](docs/JSON.md), which lists every field. Within a format
  version, fields are only added.

### Changed

- `attestory demo` writes two sample workbooks, before and after an edit,
  compares them and writes the HTML report next to them. FAIL is still the
  expected result.
- `verify_excel_edit`, `audit_excel_edit`, `edit_and_verify_excel` and
  `prepare_excel_edit` keep their signatures and results, and no longer write
  a temporary workspace. Their `record` is smaller: it no longer has the
  history fields (version, audit ID, signature, manifest, snapshot hashes).
  The receipt no longer lists a version, a signature or an audit ID.

### Also since 0.4.0

- `attestory lint`: checks one workbook on its own, with rules ERR001 to
  ERR007, STR001, STR002, PERF001, PERF002, REF001, CALC001 and COMP001
  ([docs/LINT.md](docs/LINT.md); #152, #159, #160, #161).
- Change lists: a sheet, or a YAML file, listing what an AI tool was asked to
  change, checked against the edit ([docs/CHANGE_LIST.md](docs/CHANGE_LIST.md);
  #130).
- New checks on edits: formulas that break their neighbours' pattern and
  identical changes grouped (#110), formulas that refer to a deleted sheet
  (#114), subtotals counted twice (#144), errors hidden and lookups made
  approximate (#147), totals that leave out inserted lines (#148).
- Results of simple formulas saved without one are calculated (#137), and
  formulas the edit can't reach no longer make a check INCOMPLETE (#142).
