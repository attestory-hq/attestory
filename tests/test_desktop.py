"""The desktop app runs the browser checker's checks, unchanged (#119)."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_sync_copies_the_core_byte_for_byte():
    subprocess.run(
        ["node", str(DESKTOP / "scripts" / "sync-core.mjs")], check=True, capture_output=True
    )
    vendored = DESKTOP / "ui" / "vendor" / "attestory-core.mjs"
    assert vendored.read_bytes() == (ROOT / "web" / "attestory-core.mjs").read_bytes()


def test_the_core_is_never_committed_as_a_copy():
    ignored = (DESKTOP / ".gitignore").read_text(encoding="utf-8").split()
    assert "ui/vendor/" in ignored
    package = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))
    for script in ("dev", "build"):
        assert package["scripts"][script].startswith("npm run sync-core && ")


def test_the_window_imports_only_the_synced_core():
    """The window's scripts import nothing but each other and the synced core."""
    ui = DESKTOP / "ui"
    for script in sorted(ui.glob("*.js")):
        imports = re.findall(r'^import .* from "([^"]+)";', script.read_text(encoding="utf-8"), re.MULTILINE)
        for target in imports:
            assert target == "./vendor/attestory-core.mjs" or (
                target.startswith("./") and "/" not in target[2:] and (ui / target[2:]).is_file()
            ), f"{script.name} imports {target}"
    app = (ui / "app.js").read_text(encoding="utf-8")
    assert "./receipt.js" in app


def test_the_app_has_no_network_access():
    config = json.loads(
        (DESKTOP / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    csp = config["app"]["security"]["csp"]
    sources = " ".join(part.split(None, 1)[1] for part in csp.split(";") if part.strip())
    assert "https:" not in sources and "http:" not in sources.replace("http://ipc.localhost", "")
    assert "*" not in sources
    capabilities = json.loads(
        (DESKTOP / "src-tauri" / "capabilities" / "default.json").read_text(encoding="utf-8")
    )
    assert capabilities["permissions"] == ["core:default", "dialog:allow-open"]
    cargo = (DESKTOP / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    assert "reqwest" not in cargo and "tauri-plugin-http" not in cargo
