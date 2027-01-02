# Roadmap

Attestory finds formulas that are quietly wrong in Excel workbooks, on your
computer. Everything here is free and open source under the Apache-2.0
licence: the command line, the Python library, the browser checker and the
desktop app. There is no paid plan. Workbooks never leave the computer.

Want to help with any of it? Start with [CONTRIBUTING](../CONTRIBUTING.md);
new lint rules are a good first change ([Writing a lint rule](WRITING_A_RULE.md),
[Rule ideas](RULE_IDEAS.md)).

## Done

- **0.5.0: a stateless command line and Python API.** Each check reads the
  files it's given and stores nothing ([changelog](../CHANGELOG.md)).
- **Lint rules** for one workbook on its own ([Lint rules](LINT.md)).
- **`attestory compare`** for two versions, with your rules and a change list
  ([coverage](EXCEL_AUDIT.md), [change lists](CHANGE_LIST.md)).
- **A stable JSON format** for agents and CI ([JSON output](JSON.md)).
- **Desktop app preview** on the same JavaScript checks as the browser
  checker: it checks the workbooks open in Excel on each save and shows what
  changed since the file was opened, with a menu bar or tray icon and notifications
  that name the cell ([#119](https://github.com/attestory-hq/attestory/issues/119),
  [#120](https://github.com/attestory-hq/attestory/issues/120),
  [#121](https://github.com/attestory-hq/attestory/issues/121);
  [`desktop/`](../desktop/README.md)).

## Now

- **Docs that start with checking one workbook** (lint), then comparing.
- **The website and browser checker** at
  [getattestory.com](https://getattestory.com/).
- **0.7.0 on PyPI** and the desktop preview 0.5.0 ([changelog](../CHANGELOG.md)).

## Next: the desktop app

- **One watched folder on Windows and macOS** (preview). Verify quiet alerts, local copies and offline recovery with real Excel and OneDrive before release.

- **First-run setup** in about two minutes ([#122](https://github.com/attestory-hq/attestory/issues/122)).
- **Signed installers**, automatic updates and MSI deployment for company IT
  ([#123](https://github.com/attestory-hq/attestory/issues/123)).

## Later

- **Version history** in the desktop app: the right previous copy suggested
  for a comparison, and versions marked reviewed.
- **Signed receipts** to send with a workbook ([#58](https://github.com/attestory-hq/attestory/issues/58)).
- **Free verification** of a workbook and its receipt in the browser, for the
  person who receives them, with no account ([#59](https://github.com/attestory-hq/attestory/issues/59)).
- **Team review**: sign-off on a team's workbooks ([#61](https://github.com/attestory-hq/attestory/issues/61)).
- **Script-saved files**: results for more formulas saved without one
  ([#75](https://github.com/attestory-hq/attestory/issues/75)).
- **More lint rules**: [Rule ideas](RULE_IDEAS.md) lists ones not built yet.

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
| History in the command line | Each check reads the files it's given and stores nothing, so the same files always give the same answer and nothing is left behind to manage. A local history anyone with the folder can edit wouldn't convince anyone else, so history belongs with signed receipts in the desktop app (Later), not in the command line. |
| An Excel add-in | Checking the saved file covers every AI tool and script at once; an add-in would run inside the tool it checks and needs IT approval in each company. |
| Our own formula engine | Files saved by Excel include calculated results, so the checks don't need one. Simple formulas in files saved by scripts are already calculated. |
| Checking workbooks on our servers | It would break the promise that workbooks stay on your computer. |
