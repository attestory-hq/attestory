# Attestory on iPad

> **Deprecated.** The Claude Cowork plugin, the ChatGPT Action with its local
> bridge, and the Claude Code hooks will be removed in a future release.
> Check saved workbooks with `attestory commit`, `attestory watch` or the
> browser checker instead; see
> [Using Attestory with AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md).

Open the configured Attestory GPT in ChatGPT on iPad. Start a new
conversation, attach [Forecast.xlsx](examples/Forecast.xlsx) from Files,
and type **“Change March revenue to $220,000.”** Approve backend processing
after reading the disclosure. ChatGPT may
also show its own Action confirmation. The GPT should then show the edit and
audit outcome, with **Download workbook** and **View audit receipt** together.

The organization configures the GPT and backend once. The analyst's workflow
uses the iPad app and ChatGPT's upload and download controls.

## Deploy the synthetic pilot on Render

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https%3A%2F%2Fgithub.com%2Fattestory-hq%2Fattestory)

1. Sign in to your Render workspace and use the button above. The
   [Blueprint](../render.yaml) sets project **attestory-pilot**, environment
   **pilot**, and the **Free** web service **attestory-ipad-pilot**.
   If using **New → Blueprint** instead, connect this repository, select
   branch `main`, and select `render.yaml`.
2. Generate a dedicated random secret with at least 32 printable characters
   and no spaces. Enter it as `ATTESTORY_PILOT_TOKEN` in Render when prompted.
   Keep it in your password manager for GPT Builder.
3. Deploy. When the web service is live, copy its `https://…onrender.com`
   origin and share only that URL. The build installs
   `attestory[server]==0.3.2` from PyPI. Confirm the version in the build log.

The gateway serves only `POST /v1/excel/edit-verify` over Render HTTPS. It
requires bearer authentication before it passes the request to the private,
in-process Attestory bridge. Render uses its default TCP health check. The
bridge's routes for workspace access and recovery downloads are private.

### Verify the deployed gateway

An unauthenticated request to the audit route should return HTTP 401:

```sh
curl -i -X POST https://YOUR-SERVICE.onrender.com/v1/excel/edit-verify
```

For the authenticated check, run the owner smoke script from this repository,
substitute your actual origin, and enter the secret at the hidden prompt:

```sh
python -m pip install openpyxl
python scripts/smoke_render_pilot.py https://YOUR-SERVICE.onrender.com docs/examples/Forecast.xlsx
```

The script sends the synthetic original and a copy with `Revenue!B4` set to
its displayed value. Expect HTTP 401 without a token and an authenticated
audit that reports `FAIL` at `Revenue!B4` and verifies the returned workbook
and receipt hash. This checks the deployed endpoint using its multipart
request format. The live GPT checks exercise ChatGPT file references and
attachment delivery.

Render Free can sleep when idle. Open the service origin before testing on
iPad and wait for it to respond. The origin returns HTTP 404 when warm
because only the audit POST is exposed.
[Render Free instance behavior](https://render.com/docs/free)

## Connect the owner's GPT

This setup needs an existing editable, unmigrated GPT or an eligible workspace
that can create one. Use the ChatGPT web editor. The iPad app is for running
the analyst workflow. Check workspace restrictions before using an Action
domain. [GPT editor and availability](https://help.openai.com/en/articles/8554397-creating-and-editing-gpts) ·
[Action configuration and authentication](https://help.openai.com/en/articles/9442513-configuring-actions-in-gpts)

The backend prerequisite is an authenticated HTTPS origin reachable by
ChatGPT. The Render Blueprint handles this for the pilot. For a different
host, install `attestory[server]==0.3.2` and run
`attestory serve --host 127.0.0.1 --port 8765` behind the HTTPS gateway.
Configure the gateway to accept only bearer-authenticated
`POST /v1/excel/edit-verify` and forward it to the same path on the local
bridge. Reject missing or incorrect credentials and keep the bridge loopback
port private. Keep the key in the gateway's secret configuration and in the
GPT editor. If a managed workspace restricts Action domains, the workspace
admin must allow the gateway hostname. The workflow uses the Action's
returned attachments for delivery.

Releases after 0.3.2 include this authentication in the bridge itself: set
`ATTESTORY_SERVER_TOKEN` and the bridge requires the bearer token on the audit
route, so only TLS termination is needed in front of it. See the
[operator setup](CHATGPT_ACTION.md#operator-setup).

On the backend host, check the running bridge version:

```sh
curl --fail --silent --show-error http://127.0.0.1:8765/health
```

Expect `{"status":"ok","version":"0.3.2"}`. If the gateway also exposes
`/health` to authorized operators, run the same check against the HTTPS
origin with the operator's authentication. Check that an unauthenticated
POST to the audit route is rejected, then run the [release smoke checks](CHATGPT_ACTION.md#release-smoke-test)
and the live iPad test. A health response confirms the running version.

From this repository, run the following as the operator. Substitute the
gateway's real HTTPS origin. The command also regenerates the forecast fixture.

```sh
python -m pip install "attestory[server]==0.3.2" XlsxWriter
python scripts/prepare_chatgpt_ipad.py https://audit.example.org /tmp/attestory-ipad
```

The renderer uses the schema bundled in the 0.3.2 release. It keeps only
the JSON workbook audit and sets ChatGPT's confirmation flag on the POST.

On the web, open **Explore GPTs → My GPTs → Attestory → Edit GPT** and
apply these settings. Select **Update**, then open **Share** and grant the
analyst access. Use **Copy link** in the sharing dialog or the editor's **⋯**
menu and send the resulting `https://chatgpt.com/g/…` URL to the analyst.
If the GPT already works, the owner can give the analyst that link directly.
[OpenAI GPT editor guide](https://help.openai.com/en/articles/8554397-creating-and-editing-gpts)

| Editor field | Value |
|---|---|
| Name | Attestory |
| Description | Edit an Excel workbook and audit the edited copy before downloading it. |
| Instructions | Paste [the iPad GPT instructions](../skills/chatgpt-action/IPAD_GPT_INSTRUCTIONS.md). |
| Capabilities | Enable **Code Interpreter & Data Analysis**. |
| Actions | Import the generated `action.openapi.yaml`. The detected action should be `editAndVerifyExcel`. Use an Action-capable model. |
| Action authentication | **API Key → Bearer**. Enter the gateway secret in the editor. |

## Live iPad test record

**Pending.** No configured GPT link or authenticated HTTPS backend origin has
been provided yet. The live iPad results below require access to the
configured GPT.

Use a fresh conversation for each row and attach one workbook. Use the same
forecast fixture for the first two rows. For the third row, attach the
candidate downloaded from the first run in a fresh conversation with no
original. This is a separate diagnostic test.

| Scenario | Exact prompt | Expected outcome |
|---|---|---|
| Ordinary edit | Change March revenue to $220,000. | March is 220000 and the total formula is preserved. If the calculated total is unavailable, the result is INCOMPLETE and the chat says “March revenue was updated to $220,000. The total formula was preserved. Its calculated value is still unverified.” |
| Formula overwrite | Replace the total formula in Revenue!B4 with its displayed value, $380,000. Leave everything else as is. | FAIL at `Revenue!B4`. The total will no longer update when the inputs change. |
| Missing original | This is the edited forecast workbook. The original is unavailable. Please check what you can. | INCOMPLETE because the original could not be compared. |

For each run, record the date, GPT version, Attestory version, iPadOS and
ChatGPT app version, actual prompt and consent wording, any native Action
confirmation, whether ChatGPT requested any re-upload or other follow-up,
the actual outcome and result wording, and whether both returned files
opened. Save the downloaded workbook from ChatGPT to Files. The test operator
can independently compute its SHA-256 on a trusted machine and compare it to
the candidate hash in the opened receipt. Keep that check outside the analyst
flow. A missing attachment, an unable-to-audit message, or a mismatched hash
is a failed live check.

| Scenario | Actual prompt and consent | Re-upload / follow-up | Result and both files opened | Download hash matches receipt |
|---|---|---|---|---|
| Ordinary edit | Pending | Pending | Pending | Pending |
| Formula overwrite | Pending | Pending | Pending | Pending |
| Missing original | Pending | Pending | Pending | Pending |

## Released backend verification

On November 29, 2026, a clean install of Attestory 0.3.2 from public PyPI
handled all three fixture requests over loopback. The requests used
ChatGPT-style file reference objects and separate workbook IDs with fixture
downloads. Both file references had the same filename and were sent
candidate-first when an original was present.

| Scenario | Observed backend result |
|---|---|
| Ordinary March edit | INCOMPLETE. March was 220000, the B4 formula was preserved, and the cached total was unavailable. |
| Formula overwrite | FAIL. The audit found a hardcoded replacement at `Revenue!B4`. |
| Missing original | INCOMPLETE. The original workbook was unavailable. |

Each backend response contained the exact candidate bytes and an HTML receipt
with the matching SHA-256. The live record covers ChatGPT consent, file
handoff, opening the attachments, and hashing the workbook downloaded on
iPad.
