"""Check the Partner Center identity and opt-in packaged startup contract."""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
MANIFEST = ET.parse(DESKTOP / "msix/AppxManifest.xml").getroot()


def test_store_identity_and_desktop_executable():
    identity = MANIFEST.find("{*}Identity")
    assert identity.attrib == {
        "Name": "Attestory.Attestory",
        "Publisher": "CN=47058FCB-B2A9-4DD6-88F6-82CE4750469D",
        "Version": "__PACKAGE_VERSION__",
        "ProcessorArchitecture": "x64",
    }
    assert MANIFEST.findtext(".//{*}PublisherDisplayName") == "Attestory"
    assert MANIFEST.findtext(".//{*}DisplayName") == "Attestory"
    app = MANIFEST.find(".//{*}Application")
    assert app.get("Executable") == "attestory-desktop.exe"
    assert app.get("EntryPoint") == "Windows.FullTrustApplication"
    assert [c.get("Name") for c in MANIFEST.find("{*}Capabilities")] == ["runFullTrust"]
    config = json.loads((DESKTOP / "src-tauri/tauri.conf.json").read_text())
    assert config["identifier"] == "io.github.attestory-hq.attestory"


def test_packaged_startup_is_opt_in_and_background_only():
    extension = MANIFEST.find(".//{*}Extension")
    assert extension.get("Category") == "windows.startupTask"
    assert extension.get("Executable") == MANIFEST.find(".//{*}Application").get(
        "Executable"
    )
    assert (
        extension.get(
            "{http://schemas.microsoft.com/appx/manifest/uap/windows10/10}Parameters"
        )
        == "--background"
    )
    task = extension.find("{*}StartupTask")
    assert task.get("Enabled") == "false"
    assert task.get("TaskId") == "AttestoryLogin"
    login = (DESKTOP / "src-tauri/src/windows_login.rs").read_text(encoding="utf-8")
    assert '"AttestoryLogin"' in login
