---
name: attestory
description: Deterministic auditing, local Parquet versioning, and semantic diffing for Excel (.xlsx), PowerPoint (.pptx), HTML, and CSV files inside Claude Cowork or ChatGPT.
---

# Attestory Workflow Rules for Claude Cowork and ChatGPT

> **Deprecated.** The Claude Cowork plugin, the ChatGPT Action with its local
> bridge, and the Claude Code hooks will be removed in a future release.
> Check saved workbooks with `attestory commit`, `attestory watch` or the
> browser checker instead; see
> [Using Attestory with AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md).

Whenever you work in a folder containing `.xlsx`, `.pptx`, `.html`, or `.csv` deliverables:
1. **Before editing:** Read `.attestory/rules.yaml` and `.attestory/changelog.md` if they exist so you preserve saved business rules, metric exclusions, and formula structures from prior sessions. Attestory initializes `.attestory/` automatically. For Excel files, capture the original before editing with `attestory snapshot-before <filename>` unless a supported Claude Code pre-edit hook is active.
2. **Never overwrite dynamic Excel formulas (`=SUM(...)`, `=INDEX(...)`, etc.) with hardcoded numbers** unless explicitly instructed by the user.
3. **After editing a supported file:** Run `attestory commit <filename> -m "<summary of changes>"` via bash/terminal. A snapshot first taken after an edit cannot serve as its pre-edit baseline; first Excel capture without a baseline is reported as `INCOMPLETE`. HTML snapshots include KPI/table values and external script or tracking-image domains; CSV snapshots include schema, row count, null counts, and numeric summaries.
4. **Inspect changes:** Run `attestory diff <filename>` to review the latest semantic changes.
5. **Share an audit receipt:** Run `attestory report <filename>` to generate a standalone HTML receipt in `.attestory/reports/`.
6. **Self-Correction Gate:** Inspect the `Attestory Receipt` output. If any `HARDCODE OVERRIDE`, rule violation, or Excel error (`#REF!`, `#DIV/0!`, `#VALUE!`) is flagged unintentionally, fix the source file immediately and re-run `attestory commit` before presenting the result.
   Re-running `attestory commit` without fixing the file does not clear a `FAIL`: a failed audit never becomes the baseline. Never run `attestory approve` unless the user explicitly asks you to accept a reviewed change.
7. **Agent Output:** Use `attestory commit <filename> --json` when parsing audit results programmatically. A non-zero exit code means the JSON diagnostics contain a hardcode regression, formula error, or rule violation.

ChatGPT users can follow these same CLI commands in a local terminal. Run
`attestory serve --host 127.0.0.1 --port 8765` to start the optional local
FastAPI bridge. For ChatGPT Actions integrations, use
`skills/chatgpt-action/openapi.yaml` behind HTTPS and start the bridge with
`ATTESTORY_SERVER_TOKEN` set (see docs/CHATGPT_ACTION.md); without a token the
bridge is unauthenticated and must stay on localhost.
