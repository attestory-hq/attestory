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

## Not planned for now

| Idea | Why not |
|---|---|
| An Excel add-in | Checking the saved file covers every AI tool and script at once; an add-in would run inside the tool it checks and needs IT approval in each company. |
| Our own formula engine | Files saved by Excel include calculated results, so the checks don't need one. To revisit if agent workflows (files saved by scripts) make it necessary. |
| Checking workbooks on our servers | It would break the promise that workbooks stay on your computer. |
