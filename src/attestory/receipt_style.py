"""The receipts' shared look: `attestory commit`'s receipt and `attestory lint`'s
use the same stylesheet and structure, so a check reads the same either way."""

BADGE_COLOURS = {"FAIL": "#b42318", "INCOMPLETE": "#ad6b00"}
PASS_COLOUR = "#067647"

_CSS = """
:root{color-scheme:light dark;--bg:#f4f6fa;--card:#fff;--ink:#172033;--muted:#667085;--line:#dce2eb;--accent:#2563eb;}
@media(prefers-color-scheme:dark){:root{--bg:#111827;--card:#1f2937;--ink:#f3f4f6;--muted:#aab4c4;--line:#374151;--accent:#60a5fa;}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1100px;margin:40px auto;padding:0 24px}header,.card,.diff{background:var(--card);border:1px solid var(--line);border-radius:14px}
header{padding:26px;margin-bottom:18px}h1{margin:0 0 8px;font-size:25px}p,.muted{color:var(--muted)}.badge{display:inline-block;padding:6px 12px;border-radius:20px;font-weight:750;background:@BADGE@;color:white}
.meta{display:flex;flex-wrap:wrap;gap:12px 24px;margin-top:18px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:18px 0}
.card{padding:18px}.card span{display:block;color:var(--muted);font-size:13px}.card strong{font-size:26px}
.diff{overflow:hidden}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:12px 14px;text-align:left;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
th{background:color-mix(in srgb,var(--accent) 10%,var(--card));color:var(--ink)}tbody tr:nth-child(even){background:color-mix(in srgb,var(--accent) 4%,var(--card))}.change-hardcode td:last-child,.change-deletion td:last-child{color:#b42318;font-weight:700}.change-formula td:last-child{color:#b54708;font-weight:700}.change-value td:last-child,.change-chart td:last-child{color:#067647;font-weight:700}.change-text td:last-child,.change-table td:last-child{color:var(--accent);font-weight:700}.empty{text-align:center;color:var(--muted);padding:30px}.violations{color:#b42318}
@media print{:root{color-scheme:light}body{background:white}main{margin:0 auto}}
ul.findings{list-style:none;padding:0;margin:8px 0 0}
.card .finding{margin:10px 0 0;padding:12px 0 0;border-top:1px solid var(--line);color:var(--ink)}
.card .finding strong{font-size:16px;color:var(--ink)}
.card .finding span{display:inline}
.card .finding .code{font:600 12px ui-monospace,Consolas,monospace;color:var(--muted);margin-left:6px}
.card .finding code{font:600 13px ui-monospace,Consolas,monospace}
.card .finding.blocking strong{color:#b42318}.card .finding.review strong{color:#b54708}
.card .finding p{margin:6px 0 0}
"""


def receipt_style(status: str) -> str:
    """The receipt stylesheet, with the badge coloured for the outcome."""
    return _CSS.replace("@BADGE@", BADGE_COLOURS.get(status, PASS_COLOUR))
