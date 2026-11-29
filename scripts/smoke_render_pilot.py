"""Owner smoke test for the Render pilot, with a hidden bearer-token prompt."""

import argparse
import base64
import getpass
import hashlib
import http.client
import io
import json
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from openpyxl import load_workbook

AUDIT_PATH = "/v1/excel/edit-verify"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", help="Render HTTPS origin")
    parser.add_argument("forecast", type=Path, help="Synthetic Forecast.xlsx fixture")
    args = parser.parse_args()
    url = urlsplit(args.origin)
    if (
        not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or (
            url.scheme != "https"
            and (url.scheme, url.hostname) != ("http", "127.0.0.1")
        )
    ):
        parser.error("Provide an HTTPS origin or a local http://127.0.0.1 test origin.")

    connection_type = (
        http.client.HTTPSConnection
        if url.scheme == "https"
        else http.client.HTTPConnection
    )
    with_token = getpass.getpass("Render pilot bearer token: ")

    def post(body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        connection = connection_type(url.hostname, url.port, timeout=120)
        try:
            connection.request("POST", AUDIT_PATH, body, headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    status, _ = post(b"{}", {"Content-Type": "application/json"})
    if status != 401:
        raise SystemExit(f"Unauthenticated audit returned HTTP {status}, expected 401.")
    print("Unauthenticated audit rejected with HTTP 401.")

    original = args.forecast.read_bytes()
    edited = load_workbook(io.BytesIO(original))
    edited["Revenue"]["B4"] = 380_000
    buffer = io.BytesIO()
    edited.save(buffer)
    candidate = buffer.getvalue()
    boundary = uuid.uuid4().hex
    parts = []
    for name, filename, data in (
        ("confirm_backend_processing", None, b"true"),
        ("original_file", "Forecast.xlsx", original),
        ("candidate_file", "Forecast.xlsx", candidate),
    ):
        disposition = f'Content-Disposition: form-data; name="{name}"'
        if filename:
            disposition += f'; filename="{filename}"'
        parts.append(f"--{boundary}\r\n{disposition}\r\n\r\n".encode() + data + b"\r\n")
    body = b"".join(parts) + f"--{boundary}--\r\n".encode()
    status, response = post(
        body,
        {
            "Authorization": f"Bearer {with_token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    if status != 200:
        raise SystemExit(f"Authenticated audit returned HTTP {status}, expected 200.")
    result = json.loads(response)
    if result["status"] != "FAIL" or not any(
        finding["location"] == "Revenue!B4" and finding["kind"] == "hardcode_override"
        for finding in result["cell_findings"]
    ):
        raise SystemExit("Expected a hardcoded formula override at Revenue!B4.")
    workbook, receipt = result["openaiFileResponse"]
    returned = base64.b64decode(workbook["content"], validate=True)
    digest = hashlib.sha256(returned).hexdigest()
    if (
        returned != candidate
        or digest != result["candidate_sha256"]
        or digest.encode() not in base64.b64decode(receipt["content"], validate=True)
    ):
        raise SystemExit(
            "Returned workbook or receipt hash did not match the candidate."
        )
    print(
        f"Authenticated audit: FAIL at Revenue!B4, matching receipt SHA-256 {digest}."
    )


if __name__ == "__main__":
    main()
