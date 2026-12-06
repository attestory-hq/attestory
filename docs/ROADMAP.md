# Roadmap

Attestory verifies **saved workbook files, locally, outside the AI tools**:
AI tools edit inside Excel; Attestory checks every save and shows what
changed, what was asked for and what broke. The direction and its reasons
are tracked in [#118](https://github.com/attestory-hq/attestory/issues/118).

## Done

- **Direct edits and knock-on changes** reported separately ([#124](https://github.com/attestory-hq/attestory/issues/124)).
- **Change list format** ([spec](CHANGE_LIST.md)) and the check of each
  request: done, done wrong, not done, unverified, plus unrequested edits
  ([#125](https://github.com/attestory-hq/attestory/issues/125)).
- **Change list skill for Claude for Excel**, instructions only ([#131](https://github.com/attestory-hq/attestory/issues/131)).

## Now

- **Test the skill in Claude for Excel and Copilot in Excel** ([#126](https://github.com/attestory-hq/attestory/issues/126)).
- **Docs for the new direction** ([#127](https://github.com/attestory-hq/attestory/issues/127)).

## Next: a desktop app that checks every save

Built with Tauri on the same JavaScript checks as the browser checker, so no
Python is needed on the user's computer.

Items 1 to 3 are built and in preview in [`desktop/`](../desktop/README.md);
downloads come with the app's first release.

1. App on the JavaScript checks, with a menu bar or tray icon ([#119](https://github.com/attestory-hq/attestory/issues/119)).
2. Check tracked folders on save, with AutoSave-aware waiting and automatic
   baselines; a failed check never becomes the baseline ([#120](https://github.com/attestory-hq/attestory/issues/120)).
3. Notifications that name the file and cell, and a receipt window with
   approve and save actions ([#121](https://github.com/attestory-hq/attestory/issues/121)).
4. First-run setup in about two minutes, with OneDrive and SharePoint folder
   suggestions ([#122](https://github.com/attestory-hq/attestory/issues/122)).
5. Signed installers, automatic updates and MSI deployment for company IT
   ([#123](https://github.com/attestory-hq/attestory/issues/123)).

The browser checker stays as the no-install option, and the command line
and Python API stay the reference for developers, CI and agents.

## Later

- **A portable signed receipt** to send with the workbook, saved from the
  desktop app's receipt window ([#58](https://github.com/attestory-hq/attestory/issues/58)).
- **Checking a workbook and its receipt in the browser**, for the person who
  receives them, with no account ([#59](https://github.com/attestory-hq/attestory/issues/59)).
- **Results for script-saved files** without LibreOffice, by calculating
  simple formulas ([#75](https://github.com/attestory-hq/attestory/issues/75)).

## Removed

Local history, its commands and signed records were removed from the
command line and the Python API in 0.5.0; `attestory compare` checks an edit
from two files instead. The [changelog](../CHANGELOG.md) lists what was
removed.

The Claude Cowork plugin, the ChatGPT Action with its local bridge
(`attestory serve`), and the Claude Code hooks (`attestory install-skill`)
were removed ([#134](https://github.com/attestory-hq/attestory/issues/134)). Each
duplicated the "check the saved file" route for one assistant; the command
line, the browser checker and the desktop app cover every tool.

## Not planned for now

| Idea | Why not |
|---|---|
| An Excel add-in | Checking the saved file covers every AI tool and script at once; an add-in would run inside the tool it checks and needs IT approval in each company. |
| Our own formula engine | Files saved by Excel include calculated results, so the checks don't need one. To revisit if agent workflows (files saved by scripts) make it necessary. |
| Checking workbooks on our servers | It would break the promise that workbooks stay on your computer. |
| A team review gate ([#61](https://github.com/attestory-hq/attestory/issues/61)) | Pinned baselines, policies and trusted signers for a team's review list are a separate product; the focus is the analyst checking their own saves. Can come back with team features. |
