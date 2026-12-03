# ChatGPT Excel edit-and-verify prototype

> **Deprecated.** The Claude Cowork plugin, the ChatGPT Action with its local
> bridge, and the Claude Code hooks will be removed in a future release.
> Check saved workbooks with `attestory commit`, `attestory watch` or the
> browser checker instead; see
> [Using Attestory with AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md).

The ChatGPT Action accepts an original `.xlsx` and an edited candidate
`.xlsx`, audits the exact candidate bytes against the original, and returns
cell-level findings with short-lived download links for the candidate and
HTML receipt. The action audits; ChatGPT is responsible for making the edit.
The automatic transfer of ChatGPT attachments into Action file parameters
depends on ChatGPT's current file-handling support and must be validated in
the configured GPT.

## Backend and retention disclosure

Show this disclosure before requesting consent or calling the Action:

> To audit this edit, ChatGPT will send both the original workbook and edited
> candidate to the configured Attestory backend. Uploads may be temporarily
> spooled by the server runtime while they are received. Attestory's audit
> engine uses a temporary workspace that is removed after the audit; the
> original is not added to the configured workspace. The exact candidate and
> receipt are held in backend process memory for up to 15 minutes so they can
> be downloaded, then the download links expire. ChatGPT's own handling and
> retention are governed by your ChatGPT settings. Continue only if you
> consent to this processing.

The Action requires `confirm_backend_processing=true`; set it only after the
user explicitly consents. Each file is limited to 25 MiB. The response is
`PASS`, `FAIL`, or `INCOMPLETE`; only `PASS` has `verified=true`. Always report
the cell-level findings and explain any `incomplete_findings`. The generated
fallback receipt for an unavailable audit is explicitly labeled
`INCOMPLETE` and is not a signed workspace report.
The original upload may be omitted only to exercise the missing-baseline case.
A candidate-only request never returns `PASS`: it returns `INCOMPLETE`, or
`FAIL` when the candidate itself has a problem such as a new Excel error.

### What this path doesn't check

- **Workspace rules aren't applied.** Each request is audited in a fresh
  temporary workspace with default checks, so the workspace's `rules.yaml`
  (which the GPT can read through `/v1/context`) isn't enforced here. Use
  `attestory commit` in the workspace when rules must apply.
- **The caller chooses the original.** The file sent as `original_file_id` is
  treated as the version before the edit. Attestory can't tell whether it is
  the real original, so a model that sends the wrong file gets a comparison
  against the wrong reference. Keep the original yourself and check the
  receipt's "Before" fingerprint against it.

## Operator setup

1. Install Attestory with its server dependencies, generate a token, and
   start the bridge. Version **0.3.2** is the minimum for workbook matching by
   file ID and downloadable workbook and receipt attachments.

   ```sh
   python -m pip install "attestory[server]"
   export ATTESTORY_SERVER_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   attestory serve --host 127.0.0.1 --port 8765
   ```

   With `ATTESTORY_SERVER_TOKEN` set (at least 32 characters), every route
   requires `Authorization: Bearer <token>` except `/health` and the two
   edit-and-verify download links. Those links are what the user's browser
   opens, so they can't carry the token; each contains a random 128-bit audit
   ID and expires after 15 minutes. Keep the token out of the command line and
   shell history on shared machines, for example by loading it from a secrets
   manager.

   `attestory serve` refuses to listen on a non-loopback interface (such as
   `--host 0.0.0.0`) without a token. `--allow-unauthenticated` overrides
   this; use it only behind a proxy that authenticates every request.
2. A remotely hosted ChatGPT Action cannot reach `127.0.0.1`. Put the bridge
   behind an HTTPS endpoint (a TLS-terminating reverse proxy or a hosting
   platform): the bridge serves plain HTTP, and the token must not travel
   unencrypted.
3. Extract the Action schema shipped with your installed wheel, then import
   it into the GPT and replace its localhost server URL with the HTTPS base
   URL. Under the Action's **Authentication**, choose **API Key**, auth type
   **Bearer**, and paste the token.

   ```sh
   python -c 'from importlib.resources import files; print(files("attestory").joinpath("chatgpt-action.openapi.yaml").read_text(encoding="utf-8"), end="")' > attestory-action.yaml
   ```

   The schema contains only the health check and the edit-and-verify routes.
   The bridge's workspace routes (`/v1/commit`, `/v1/context`, `/v1/diff`,
   `/v1/report`) are for local integrations; don't add them to a remote
   Action. Schemas shipped with 0.3.2 and earlier list them, so replace an
   imported 0.3.2 schema with this one.
4. Put the backend disclosure above in the GPT's visible description or
   instructions. Tell it to disclose before sending files, ask for consent if
   it is not already explicit, preserve the original, audit both files, and
   never claim `INCOMPLETE` is verified.

### Release smoke test

The PyPI publishing workflow runs the packaged server in a fresh environment
and sends two same-named XLSX references in reverse order. It verifies the
formula override finding, the returned workbook bytes, and the receipt hash.
To repeat the check after publication, save the
[release smoke script](https://github.com/attestory-hq/attestory/blob/v0.4.0/scripts/smoke_chatgpt_release.py)
in a directory outside the checkout and run:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install --index-url https://pypi.org/simple "attestory[server]"
python smoke_chatgpt_release.py --version 0.4.0
```

Use the published version you expect to test in `--version`. The check uses
fixture downloads over a local Action request. It can catch a missing route
even when the server's health check succeeds.

## Analyst workflow

For the first-run iPad configuration and live validation record, see the
[Attestory on iPad guide](CHATGPT_IPAD.md).

Attach the original workbook and ask, for example:

> Update the assumptions on the Inputs sheet as follows: [describe the edit].
> Keep existing formulas intact. Then audit the original against your edited
> candidate with Attestory, show the cell-level findings, and return the
> audited candidate and receipt. I consent to sending both files to the
> configured Attestory backend under its disclosed processing and retention
> terms.

If the GPT can pass both exact XLSX files to the Action, it calls
`editAndVerifyExcel`, then returns the candidate and receipt download links in
the same conversation. It must identify the outcome and the candidate hash.

## Two-file fallback

If the GPT cannot pass its generated candidate directly to an Action:

1. Have ChatGPT produce the edited workbook as a downloadable `.xlsx`.
2. In the same conversation, attach both the unchanged original and that
   candidate.
3. Ask the GPT to compare those exact two files using Attestory and provide
   the processing consent if it has not already been given.
4. The action response includes cell-level findings and download links for
   the exact candidate bytes audited and the receipt.

This two-file route is the supported prototype while automatic candidate
handoff is being validated. Do not substitute a re-saved or further edited
candidate after the audit; its hash would no longer match the receipt.

## File references

Supply the same conversation file IDs in `openaiFileIdRefs` and in the
separate workbook arguments. For example, the Action arguments can be:

```json
{
  "confirm_backend_processing": true,
  "candidate_file_id": "file-edited",
  "original_file_id": "file-original",
  "openaiFileIdRefs": ["file-edited", "file-original"]
}
```

ChatGPT expands the array entries into objects with `id`, `name`,
`mime_type`, and `download_link` before sending the HTTP request. The backend
matches each workbook argument to the corresponding object's `id`, so both
files can have the same name and arrive in either order. For a candidate-only
audit, omit `original_file_id` and supply only the candidate reference.
See [OpenAI's GPT Action file documentation](https://developers.openai.com/api/docs/actions/sending-files).
