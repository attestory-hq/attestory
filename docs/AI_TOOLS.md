# Using Attestory with AI tools

AI tools edit the workbook. Attestory checks the saved file, on your
computer, with fixed rules and no AI. The two jobs stay separate on purpose:
a check run by the same tool that made the edit isn't independent, and the
AI add-ins inside Excel can't run outside code anyway.

```text
  You ask  ──►  AI tool edits in Excel  ──►  you save  ──►  Attestory checks the saved file
                (and writes what it was                     (what changed, what broke,
                 asked in the change list)                   and whether each request was done)
```

Scripts can write a formula without saving its result. If an agent needs
fresh values, [recalculate copies with LibreOffice Calc](INTEGRATIONS.md#unattended-recalculation)
using `attestory compare before.xlsx after.xlsx --recalculate --json` on
trusted inputs. Reject incomplete runs. A passing check alone cannot certify
Excel-specific behavior.

## What Attestory checks

1. **What changed**: every cell edited directly, kept apart from the values
   that changed as a result ("9 cells edited directly; 58 values changed as
   a result").
2. **What broke**: formulas replaced by typed numbers, deleted, narrowed or
   pointed at different cells, new Excel errors, out-of-date results and the
   rest of the [checks](EXCEL_AUDIT.md).
3. **What was asked**: when the workbook has a [change list](CHANGE_LIST.md),
   whether each request was done, done wrong or not done, and which edits
   nobody asked for.

## By tool

| Tool | Where it edits | How to check its work today | Change list |
|---|---|---|---|
| **Claude for Excel** | Inside Excel, through its own spreadsheet tools | Save, then check the original and the saved file in the [browser checker](https://attestory-hq.github.io/attestory/) or with `attestory compare` | The [change list skill](../skills/claude-excel/) makes it write one. Being tested ([#126](https://github.com/attestory-hq/attestory/issues/126)) |
| **Copilot in Excel** | Inside Excel | Same as above | Whether it accepts the same skill is being tested ([#126](https://github.com/attestory-hq/attestory/issues/126)) |
| **ChatGPT for Excel** | Inside Excel | Same as above | Not tested |
| **Claude Code, scripts and agents** | On the file on disk | Keep a copy before the edit, then run `attestory notify Model.xlsx --before original.xlsx --source claude` (add `--json` to read the result) and act on the exit code. It checks like `attestory compare` and, when the [desktop app](../desktop/README.md) is running, shows the edit there too | Pass the list as YAML: `--change-list requests.yaml` |
| **Claude Cowork, ChatGPT with a file upload** | A copy of the file | Download the edited copy and check it against the original | Not supported |

The Claude Cowork plugin, the ChatGPT Action and the Claude Code hooks were
removed ([#134](https://github.com/attestory-hq/attestory/issues/134)); earlier
releases still include them; the routes
above cover the same needs for every tool.

Whatever made the edit, the check is the same: Attestory compares two files.
A tool doesn't need an integration to be checked.

## Agents that edit the file on disk

An agent or script that writes the workbook itself can check its own edit
and show it to the person in the [desktop app](../desktop/README.md):

```sh
cp Model.xlsx /tmp/Model-before.xlsx          # 1. keep a copy before editing
# 2. edit and save Model.xlsx
attestory notify Model.xlsx --before /tmp/Model-before.xlsx --source claude
```

`attestory notify` always runs the check itself and prints the result like
`attestory compare` (exit code 0 PASS, 1 FAIL, 3 INCOMPLETE, 2 can't run),
so it's useful without the app. When the app is running, it also drops a
request into the app's inbox folder: the app copies the "before" file at
once (the copy can be deleted afterwards), shows the edit as "Edited by
claude" with the full comparison, and notifies the person if the edit
brought a problem. Nothing goes over a network. Without `--before` the
workbook is linted on its own. From Python:
`attestory.notify_app("Model.xlsx", before="/tmp/Model-before.xlsx", source="claude")`
(it only tells the app; `compare_workbooks` does the check). The request
format is in [JSON output](JSON.md#desktop-app).

## A typical edit today

1. **Keep the original.** Save a copy before asking the AI.
2. **Ask the AI tool** for the change. With the change list skill, it first
   writes each request into the `AI change list` sheet, then edits only the
   cells listed and tells you what it did.
3. **Save the workbook** as usual. Files saved by Excel keep their
   calculated results, so every check can run.
4. **Check it**: drop the saved file, and the original beside it, into the
   browser checker, or run `attestory compare original.xlsx Model.xlsx`. The
   report (`--html-report report.html`) shows the outcome, the cells edited,
   any problems with their cells, and the requested changes.

The [desktop app](../desktop/README.md), in preview, checks workbooks as you
save them, quietly when it's fine and with a notification naming the cell
when it isn't. What comes next is in the [roadmap](ROADMAP.md).

## What the AI tool should and shouldn't do

- **Should:** write the requests in the change list before editing, change
  only the cells listed, and report what it changed.
- **Shouldn't:** say the work is verified. The change list's `Status`
  column is the tool's claim; Attestory never treats it as proof and checks
  the saved file instead.

## Why there's no Attestory add-in for Excel

An add-in would run inside the tool whose edits it checks, would need
installing and approving by IT in each company, and couldn't check files
saved by scripts or agents. Checking the saved file covers every tool at
once, needs no add-in, and keeps the workbook on your computer.
