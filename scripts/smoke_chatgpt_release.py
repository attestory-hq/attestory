"""Exercise the installed ChatGPT Action over loopback with fixture downloads."""

import argparse
import base64
import hashlib
import io
import json
import socket
import tempfile
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.request import Request, urlopen

import openpyxl
import uvicorn
import yaml

from attestory import server

ACTION_PATH = "/v1/excel/edit-verify"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def workbook(total: str | int) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Revenue"
    sheet["B2"] = 250
    sheet["B3"] = 162
    sheet["B4"] = total
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def file_reference(file_id: str) -> dict[str, str]:
    return {
        "id": file_id,
        "name": "model.xlsx",
        "mime_type": XLSX_TYPE,
        "download_link": f"https://files.oaiusercontent.com/{file_id}",
    }


def audit(workspace: Path, payload: dict, downloads: dict[str, bytes]) -> dict:
    app = server.create_app(workspace)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        uvicorn_server = uvicorn.Server(
            uvicorn.Config(app, log_level="warning", ws="none")
        )
        thread = Thread(target=uvicorn_server.run, kwargs={"sockets": [listener]})

        def download_fixture(link: str) -> tuple[bytes, str]:
            return downloads[link], XLSX_TYPE

        with patch.object(server, "_download_openai_file_reference", download_fixture):
            thread.start()
            try:
                request = Request(
                    f"http://127.0.0.1:{port}{ACTION_PATH}",
                    data=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request, timeout=30) as response:
                    return json.load(response)
            finally:
                uvicorn_server.should_exit = True
                thread.join()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Expected installed version.")
    parser.add_argument(
        "--schema", type=Path, help="Schema to compare to the wheel copy."
    )
    args = parser.parse_args()
    installed = version("attestory")
    assert installed == args.version, f"Expected {args.version}, installed {installed}"
    schema_bytes = (
        files("attestory").joinpath("chatgpt-action.openapi.yaml").read_bytes()
    )
    if args.schema:
        assert schema_bytes == args.schema.read_bytes(), (
            "Packaged Action schema differs"
        )
    operation = yaml.safe_load(schema_bytes)["paths"][ACTION_PATH]["post"]
    assert operation["operationId"] == "editAndVerifyExcel"
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert set(schema["required"]) == {
        "openaiFileIdRefs",
        "candidate_file_id",
        "confirm_backend_processing",
    }
    properties = schema["properties"]
    assert properties["openaiFileIdRefs"]["type"] == "array"
    assert properties["openaiFileIdRefs"]["items"] == {"type": "string"}
    assert properties["candidate_file_id"]["type"] == "string"
    assert properties["original_file_id"]["type"] == "string"

    original = file_reference("file-original")
    edited = file_reference("file-edited")
    candidate_bytes = workbook(412)
    downloads = {
        original["download_link"]: workbook("=SUM(B2:B3)"),
        edited["download_link"]: candidate_bytes,
    }
    payload = {
        "confirm_backend_processing": True,
        "original_file_id": original["id"],
        "candidate_file_id": edited["id"],
        "openaiFileIdRefs": [edited, original],
    }
    with tempfile.TemporaryDirectory() as directory:
        result = audit(Path(directory), payload, downloads)
    assert result["status"] == "FAIL", result
    assert any(
        finding["kind"] == "hardcode_override" and finding["location"] == "Revenue!B4"
        for finding in result["cell_findings"]
    ), result["cell_findings"]
    attachment, receipt = result["openaiFileResponse"]
    returned_bytes = base64.b64decode(attachment["content"], validate=True)
    assert returned_bytes == candidate_bytes, "Returned workbook differs from candidate"
    digest = hashlib.sha256(returned_bytes).hexdigest()
    assert digest == result["candidate_sha256"], "Candidate response hash differs"
    assert digest.encode() in base64.b64decode(receipt["content"], validate=True), (
        "Candidate hash missing from receipt"
    )
    print(
        f"attestory {installed}: FAIL at Revenue!B4, matching receipt SHA-256 {digest}"
    )


if __name__ == "__main__":
    main()
