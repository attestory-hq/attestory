# Roadmap

Attestory finds formulas that are quietly wrong in Excel workbooks, on your
computer. The open-source tools check a workbook as it is now, or two
versions you give them; a paid plan will remember versions for you.
Workbooks never leave the computer, whichever you use.

## What's free and what's planned for the paid plan

| | Free and open source | Paid plan (planned) |
|---|---|---|
| Check a workbook for formula mistakes (`attestory lint`) | Yes | Yes |
| Compare two files you give it (`attestory compare`) | Yes | Yes |
| Check an edit against a change list you supply | Yes | Yes |
| Command line and JSON output for agents and CI | Yes | Yes |
| Browser checker | Yes | Yes |
| Desktop app: the workbooks open in Excel are checked on each save (lint), with the changes since the file was opened, forgotten when it closes | Yes | Yes |
| Version history across sessions | | Yes, signed in, in the same app |
| Suggesting the right previous copy to compare with | | Yes |
| Watched folders | | Yes |
| Marking a version reviewed | | Yes |
| Signed receipts that others can verify for free | | Later |
| Team sign-off | | Later |

The line sits where a check stops being for you. A check you run for
yourself is fine locally: you trust your own computer. A record meant to
convince someone else isn't, because anyone with the folder can edit it, so
history and the records built on it belong in the paid plan, where they can
be kept and signed properly.

## Done

- **0.5.0: a stateless command line and Python API.** Each check reads the
  files it's given and stores nothing ([changelog](../CHANGELOG.md)).
- **Lint rules** for one workbook on its own ([Lint rules](LINT.md)).
- **`attestory compare`** for two versions, with your rules and a change list
  ([coverage](EXCEL_AUDIT.md), [change lists](CHANGE_LIST.md)).
- **A stable JSON format** for agents and CI ([JSON output](JSON.md)).
- **Desktop app preview** on the same JavaScript checks as the browser
  checker, with a menu bar or tray icon, checks on save and notifications
  that name the cell ([#119](https://github.com/attestory-hq/attestory/issues/119),
  [#120](https://github.com/attestory-hq/attestory/issues/120),
  [#121](https://github.com/attestory-hq/attestory/issues/121);
  [`desktop/`](../desktop/README.md)).

## Now

- **Docs that start with checking one workbook** (lint), then comparing.
- **The browser checker live** at
  [attestory-hq.github.io/attestory](https://attestory-hq.github.io/attestory/).
- **0.5.0 on PyPI.**

## Next: the desktop app

- **Tracking open files**: check the workbooks open in Excel on each save,
  and show what changed since the file was opened.
- **First-run setup** in about two minutes ([#122](https://github.com/attestory-hq/attestory/issues/122)).
- **Signed installers**, automatic updates and MSI deployment for company IT
  ([#123](https://github.com/attestory-hq/attestory/issues/123)).

## Later

- **The paid plan**: version history, the right previous copy suggested,
  watched folders and versions marked reviewed.
- **Signed receipts** to send with a workbook ([#58](https://github.com/attestory-hq/attestory/issues/58)).
- **Free verification** of a workbook and its receipt in the browser, for the
  person who receives them, with no account ([#59](https://github.com/attestory-hq/attestory/issues/59)).
- **Team review**: sign-off on a team's workbooks ([#61](https://github.com/attestory-hq/attestory/issues/61)).
- **Script-saved files**: results for more formulas saved without one
  ([#75](https://github.com/attestory-hq/attestory/issues/75)).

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
| History in the free tools | A record of past versions is only worth keeping if others can rely on it, and a local folder anyone can edit can't give them that. The free tools check what's in front of them; history comes with the paid plan. |
| An Excel add-in | Checking the saved file covers every AI tool and script at once; an add-in would run inside the tool it checks and needs IT approval in each company. |
| Our own formula engine | Files saved by Excel include calculated results, so the checks don't need one. Simple formulas in files saved by scripts are already calculated. |
| Checking workbooks on our servers | It would break the promise that workbooks stay on your computer. |
