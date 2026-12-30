"""Run CLI processes, browser uploads and the desktop save/review modules on identical bytes."""

import base64
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from scripts.build_web import build_page

ROOT = Path(__file__).resolve().parents[2]
UI = ROOT / "desktop/ui"


def cli(paths):
    exe = Path(sys.executable).parent / (
        "attestory.exe" if os.name == "nt" else "attestory"
    )
    cmd = [
        str(exe) if exe.exists() else "attestory",
        "lint" if len(paths) == 1 else "compare",
        *(p.name for p in paths),
        "--json",
    ]
    proc = subprocess.run(
        cmd,
        cwd=paths[0].parent,
        check=False,
        capture_output=True,
        encoding="utf8",
        timeout=60,
    )
    if proc.returncode not in (0, 1, 3):
        raise RuntimeError(f"CLI exit {proc.returncode} {proc.stderr[:300]}")
    data = json.loads(proc.stdout)
    report = data["results"][0] if len(paths) == 1 else data
    return {"report": report, "exit": proc.returncode}


def web(page, paths):
    page.goto("https://suite.test/")
    if len(paths) == 2:
        page.locator("#compare-toggle").click()
        page.locator("#file-original").set_input_files(paths[0])
    page.locator("#file-edited").set_input_files(paths[-1])
    page.locator("#again, #error:not(:empty)").first.wait_for(state="attached")
    report = page.evaluate("window.ownReport")
    if not report:
        raise ValueError(page.locator("#error").inner_text())
    return {
        "report": report,
        "visible": page.locator("#slip .pill").inner_text(),
        "digests": page.locator("#slip .meta code").all_text_contents(),
    }


def desktop(page, paths):
    # Only fixture paths supplied to the run are read. No native bridge is installed.
    return page.evaluate(
        """async saves => {
      const {checkSaved} = await import('/report.js');
      const {describeReview} = await import('/review.js');
      const {renderReview} = await import('/review-view.js');
      let previous, result;
      for (const [name, data] of saves) {
        result = await checkSaved(null, Uint8Array.from(atob(data), c => c.charCodeAt(0)), {artifact:name, previous, retain:true});
        previous = result.review.incomplete ? null : result.next;
      }
      const {report, review, facts} = result;
      Object.assign(review, facts);
      const status = describeReview(review, new Set());
      document.body.innerHTML = renderReview({review,html:'',checkedLabel:'Saved'},new Set(),[],true);
      return {report, status, items:review.items, sections:[...document.querySelectorAll('[data-section]')]
        .map(el => el.dataset.section)};
    }""",
        [[p.name, base64.b64encode(p.read_bytes()).decode()] for p in paths],
    )


def capture(fn, *args):
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 - surface individual adapter failures in the report
        return {"error": str(exc)[:500] or type(exc).__name__}


def steps(cases, root):
    for case in cases:
        saves = case["saves"]
        for i, save in enumerate(saves):
            for mode in ["lint", "compare"] if i else ["lint"]:
                versions = saves[i - 1 : i + 1] if mode == "compare" else [save]
                paths = [root / case["id"] / s["file"] for s in versions]
                yield (
                    {
                        "case": case["id"],
                        "label": case["label"],
                        "mode": mode,
                        "step": i,
                        "versions": versions,
                    },
                    paths,
                )


def run(cases, root):
    from playwright.sync_api import sync_playwright

    subprocess.run(["node", "desktop/scripts/sync-core.mjs"], cwd=ROOT, check=True)
    # A read-only observer on the local build captures the exact report handed to render().
    marker = "current = {report, meta};"
    html = build_page()
    if html.count(marker) != 1:
        raise RuntimeError("Update the web render observer")
    html = html.replace(marker, marker + " if (meta.own) window.ownReport = report;")

    def serve(route):
        uri = urlparse(route.request.url)
        if uri.hostname == "suite.test" and uri.path == "/":
            route.fulfill(body=html, content_type="text/html; charset=utf-8")
        elif uri.hostname == "desktop.test" and uri.path == "/":
            route.fulfill(body="<body></body>", content_type="text/html")
        elif uri.hostname == "desktop.test" and uri.path in (
            "/changes.js",
            "/error-review.js",
            "/inflate.js",
            "/names.js",
            "/review.js",
            "/review-view.js",
            "/report.js",
            "/session.js",
            "/sheets.js",
            "/words.js",
            "/vendor/attestory-core.mjs",
        ):
            route.fulfill(
                path=UI / uri.path[1:], content_type="text/javascript; charset=utf-8"
            )
        else:
            route.abort()

    with sync_playwright() as pw, ThreadPoolExecutor(max_workers=2) as pool:
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        executable = (
            os.getenv("BROWSER_EXE")
            or shutil.which("chromium")
            or (chrome if Path(chrome).exists() else None)
        )
        browser = pw.chromium.launch(executable_path=executable)
        ctx = browser.new_context(service_workers="block")
        ctx.set_default_timeout(12000)
        ctx.route("**/*", serve)
        site, app = ctx.new_page(), ctx.new_page()
        app.goto("https://desktop.test/")
        jobs = list(steps(cases, root))
        pending = [pool.submit(capture, cli, paths) for _, paths in jobs]
        rows = []
        for (row, paths), future in zip(jobs, pending, strict=True):
            row.update(
                web=capture(web, site, paths),
                desktop=capture(desktop, app, paths),
                cli=future.result(),
            )
            rows.append(row)
            if len(rows) % 5 == 0:
                print(
                    row["case"],
                    [
                        row[k]["error"][:90]
                        for k in ("web", "desktop", "cli")
                        if "error" in row[k]
                    ],
                    flush=True,
                )
        browser.close()
        return rows
