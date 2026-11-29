"""The bridge must not let an unauthenticated caller rewrite audit history (#78)."""

import io
from pathlib import Path

import openpyxl
import pytest
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from attestory.cli import app as cli_app
from attestory.engine import commit_file, init_workspace
from attestory.server import (
    MIN_SERVER_TOKEN_LENGTH,
    SERVER_TOKEN_ENV,
    create_app,
    validate_server_token,
)

TOKEN = "t" * MIN_SERVER_TOKEN_LENGTH
SCHEMA = Path(__file__).resolve().parents[1] / "skills" / "chatgpt-action" / "openapi.yaml"
runner = CliRunner()


def _workbook(total: object = "=SUM(B2:B3)") -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = total
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    init_workspace(tmp_path)
    (tmp_path / "Q4_Forecast.xlsx").write_bytes(_workbook())
    commit_file(tmp_path, tmp_path / "Q4_Forecast.xlsx", message="baseline")
    return tmp_path


WORKSPACE_ROUTES = [
    ("get", "/v1/context"),
    ("post", "/v1/commit"),
    ("get", "/v1/diff/Q4_Forecast.xlsx"),
    ("post", "/v1/report/Q4_Forecast.xlsx"),
    ("post", "/v1/excel/edit-verify"),
    ("get", "/openapi.json"),
    ("get", "/docs"),
]


@pytest.mark.parametrize(("method", "path"), WORKSPACE_ROUTES)
@pytest.mark.parametrize("header", [None, "Bearer wrong-token", f"Basic {TOKEN}", TOKEN])
def test_token_is_required_on_every_other_route(workspace: Path, method, path, header):
    client = TestClient(create_app(workspace, token=TOKEN))
    headers = {"Authorization": header} if header else {}
    response = getattr(client, method)(path, headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_correct_token_reaches_the_routes(workspace: Path):
    client = TestClient(
        create_app(workspace, token=TOKEN),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert client.get("/v1/context").status_code == 200
    commit = client.post("/v1/commit", json={"file_path": "Q4_Forecast.xlsx"})
    assert commit.status_code == 200
    # Without consent the Action refuses, but it's past authentication.
    assert client.post("/v1/excel/edit-verify", files={}).status_code != 401


def test_health_and_download_links_stay_public(workspace: Path):
    client = TestClient(create_app(workspace, token=TOKEN))
    assert client.get("/health").status_code == 200
    # Download links are random, short-lived capability URLs followed by a
    # browser without headers; an unknown ID is "expired", not unauthorized.
    for kind in ("candidate", "receipt"):
        response = client.get(f"/v1/excel/edit-verify/{'0' * 32}/{kind}")
        assert response.status_code == 410
    # Only GET/HEAD downloads are public.
    assert client.post(f"/v1/excel/edit-verify/{'0' * 32}/receipt").status_code == 401


def test_downloads_from_an_authenticated_audit_work_without_the_token(workspace: Path):
    client = TestClient(create_app(workspace, token=TOKEN))
    # Built once: an .xlsx is a zip with timestamps, so rebuilding it can
    # produce different bytes.
    candidate = _workbook(412)
    response = client.post(
        "/v1/excel/edit-verify",
        headers={"Authorization": f"Bearer {TOKEN}"},
        files={
            "original_file": ("Forecast.xlsx", _workbook(), "application/octet-stream"),
            "candidate_file": ("Forecast.xlsx", candidate, "application/octet-stream"),
        },
        data={"confirm_backend_processing": "true"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "FAIL"
    download = client.get(response.json()["candidate_download_url"].split("testserver", 1)[1])
    assert download.status_code == 200
    assert download.content == candidate


def test_no_token_keeps_the_local_bridge_open(workspace: Path):
    client = TestClient(create_app(workspace))
    assert client.get("/v1/context").status_code == 200


@pytest.mark.parametrize("value", ["short", "x" * (MIN_SERVER_TOKEN_LENGTH - 1)])
def test_short_tokens_are_rejected(workspace: Path, value: str):
    with pytest.raises(ValueError, match=SERVER_TOKEN_ENV):
        create_app(workspace, token=value)


def test_empty_token_means_no_token():
    assert validate_server_token("") is None
    assert validate_server_token(None) is None


def test_upload_cannot_poison_a_workspace_files_baseline(workspace: Path):
    client = TestClient(create_app(workspace))
    # An uploaded copy of the workspace file, with the total hardcoded.
    upload = client.post(
        "/v1/commit",
        files={"file": ("Q4_Forecast.xlsx", _workbook(412), "application/octet-stream")},
    )
    assert upload.status_code == 200
    assert upload.json()["file"] == ".attestory/uploads/Q4_Forecast.xlsx"

    # The real file's history is untouched: re-auditing it still compares
    # against its own baseline, and a hardcode in it still fails.
    (workspace / "Q4_Forecast.xlsx").write_bytes(_workbook(412))
    real = client.post("/v1/commit", json={"file_path": "Q4_Forecast.xlsx"})
    assert real.json()["file"] == "Q4_Forecast.xlsx"
    assert real.json()["version"] == 2
    assert real.json()["audit_status"] == "FAIL"


def test_commit_reports_the_outcome(workspace: Path):
    client = TestClient(create_app(workspace))
    (workspace / "Q4_Forecast.xlsx").write_bytes(_workbook(412))
    result = client.post("/v1/commit", json={"file_path": "Q4_Forecast.xlsx"}).json()
    assert result["audit_status"] == "FAIL"
    assert result["passed"] is False
    assert result["baseline_eligible"] is False
    assert result["audit_id"].startswith("aud_")
    assert isinstance(result["incomplete_findings"], list)


def test_commit_refuses_files_inside_the_metadata_folder(workspace: Path):
    target = workspace / ".attestory" / "uploads" / "x.xlsx"
    target.parent.mkdir(parents=True)
    target.write_bytes(_workbook())
    client = TestClient(create_app(workspace))
    response = client.post("/v1/commit", json={"file_path": ".attestory/uploads/x.xlsx"})
    assert response.status_code == 400


def test_shipped_action_schema_exposes_only_edit_and_verify():
    schema = yaml.safe_load(SCHEMA.read_text(encoding="utf-8"))
    assert set(schema["paths"]) == {
        "/health",
        "/v1/excel/edit-verify",
        "/v1/excel/edit-verify/{audit_id}/candidate",
        "/v1/excel/edit-verify/{audit_id}/receipt",
    }
    assert schema["security"] == [{"bearerAuth": []}]
    assert schema["components"]["securitySchemes"]["bearerAuth"] == {
        "type": "http",
        "scheme": "bearer",
        "description": "The value of ATTESTORY_SERVER_TOKEN on the bridge.",
    }
    public = {
        path
        for path, operations in schema["paths"].items()
        for operation in operations.values()
        if operation.get("security") == []
    }
    assert "/v1/excel/edit-verify" not in public
    # Every documented route exists on the bridge.
    routes = {route.path for route in create_app(Path.cwd()).routes}
    assert set(schema["paths"]) <= routes


@pytest.fixture
def no_uvicorn(monkeypatch):
    calls = []
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, host, port: calls.append((host, port)))
    return calls


def test_serve_refuses_a_public_interface_without_a_token(tmp_path, monkeypatch, no_uvicorn):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(SERVER_TOKEN_ENV, raising=False)
    result = runner.invoke(cli_app, ["serve", "--host", "0.0.0.0"])
    assert result.exit_code == 1
    assert "Refusing to listen" in result.output
    assert no_uvicorn == []


def test_serve_allows_a_public_interface_with_a_token(tmp_path, monkeypatch, no_uvicorn):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(SERVER_TOKEN_ENV, TOKEN)
    result = runner.invoke(cli_app, ["serve", "--host", "0.0.0.0"])
    assert result.exit_code == 0
    assert no_uvicorn == [("0.0.0.0", 8765)]


def test_serve_override_and_loopback(tmp_path, monkeypatch, no_uvicorn):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(SERVER_TOKEN_ENV, raising=False)
    assert runner.invoke(cli_app, ["serve", "--host", "0.0.0.0", "--allow-unauthenticated"]).exit_code == 0
    local = runner.invoke(cli_app, ["serve"])
    assert local.exit_code == 0
    assert "every route is open" in local.output
    assert no_uvicorn == [("0.0.0.0", 8765), ("127.0.0.1", 8765)]


def test_serve_rejects_a_short_token(tmp_path, monkeypatch, no_uvicorn):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(SERVER_TOKEN_ENV, "short")
    result = runner.invoke(cli_app, ["serve"])
    assert result.exit_code == 1
    assert no_uvicorn == []
