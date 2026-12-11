"""Saved formula results, as an app saves them: LibreOffice headless opens
each workbook and saves it again, which calculates every formula.

Workbooks written by openpyxl store formulas without results; compare can't
check a changed formula it can't calculate and says INCOMPLETE, which would
hide what the benchmark measures. Both sides of a pair go through the same
round trip. Results are cached by content hash.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CACHE = Path(os.environ.get("ATTESTORY_BENCH_CACHE", Path(tempfile.gettempdir()) / "attestory-bench-cache"))
BATCH = 40


def available() -> bool:
    return shutil.which("soffice") is not None


def version() -> str | None:
    if not available():
        return None
    run = subprocess.run(["soffice", "--version"], capture_output=True, text=True, timeout=60, check=False)
    return run.stdout.strip() or None


def _key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:24]


def recalculate(workbooks: list[bytes]) -> list[bytes]:
    """Each workbook as LibreOffice saves it, in the same order."""
    CACHE.mkdir(parents=True, exist_ok=True)
    keys = [_key(data) for data in workbooks]
    todo = {key: data for key, data in zip(keys, workbooks, strict=True) if not (CACHE / f"{key}.xlsx").exists()}
    items = list(todo.items())
    for start in range(0, len(items), BATCH):
        chunk = items[start : start + BATCH]
        with tempfile.TemporaryDirectory(prefix="attestory-bench-") as folder:
            folder = Path(folder)
            (folder / "in").mkdir()
            for key, data in chunk:
                (folder / "in" / f"{key}.xlsx").write_bytes(data)
            subprocess.run(
                [
                    "soffice", f"-env:UserInstallation={(folder / 'profile').as_uri()}", "--headless",
                    "--calc", "--convert-to", "xlsx", "--outdir", str(folder / "out"),
                    *[str(folder / "in" / f"{key}.xlsx") for key, _ in chunk],
                ],
                capture_output=True, timeout=60 + 20 * len(chunk), check=False,
            )
            for key, _ in chunk:
                made = folder / "out" / f"{key}.xlsx"
                if made.exists():
                    shutil.move(str(made), CACHE / f"{key}.xlsx")
    out = []
    for key, data in zip(keys, workbooks, strict=True):
        path = CACHE / f"{key}.xlsx"
        if not path.exists():
            raise RuntimeError(f"LibreOffice didn't convert a workbook ({key})")
        out.append(path.read_bytes())
    return out
