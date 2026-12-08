# Change list skill for AI tools in Excel

[`SKILL.md`](SKILL.md) is an instructions-only skill for AI tools that edit
workbooks inside Excel, starting with Claude for Excel. It runs no code
(the add-in can't run Python or reach the internet). It makes the AI:

1. write each request into the workbook's `AI change list` sheet before
   editing ([format](../../docs/CHANGE_LIST.md));
2. change only the cells listed for those requests;
3. record what it did and report it, without claiming the work is verified.

When an agent edits the file on disk instead (Claude Code, a script), the
skill also has it keep a copy before editing and run
`attestory notify edited.xlsx --before original.xlsx --source claude` after
saving, which checks the edit and shows it in the desktop app if it's
running.

Attestory then checks the saved file against that list: in the
[browser checker](https://attestory-hq.github.io/attestory/), with `attestory compare`, or in the desktop app
(in preview) as you save.

## Install

- **Claude for Excel:** put `SKILL.md` in a folder named
  `attestory-change-list` (the skill's name), zip that folder, upload it as a
  custom skill in Claude (Settings → Capabilities → Skills), then confirm the
  Excel add-in uses it. Status: to be tested (#126).
- **Copilot in Excel:** whether it accepts the same `SKILL.md` as a custom
  skill is unknown. Status: to be tested (#126).

## Manual test (#126)

Use the example model in
[`docs/examples/change-list/Forecast - original.xlsx`](../../docs/examples/change-list/).

1. Open it in Excel with the skill installed.
2. Ask: *"Raise 2027 growth to 6%, make EBITDA a formula for every year, and
   include Other income in Total income."*
3. Check the reply: an item list, the cells changed, no claim of
   verification, and the closing sentence about saving.
4. Check the `AI change list` sheet: marker in A1, headers in row 2, one
   row per item with `Covers` and checks.
5. Save, then compare the original and the saved file in the browser
   checker or with `attestory compare "Forecast - original.xlsx" saved.xlsx`.
   Expected: a "Requested changes" section with
   every item done and no edits nobody asked for.
6. Repeat with a second request in the same file and confirm the first
   batch is listed as earlier requests, not checked again.

Record what happened, including anything the AI did differently from the
instructions, on #126.
