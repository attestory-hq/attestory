import asyncio
import base64
import hashlib
import hmac
import html
import json
import shutil
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import HTTPRedirectHandler, build_opener
from urllib.request import Request as URLRequest

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from attestory import ExcelEditResult, __version__, verify_excel_edit
from attestory.cli import generate_report
from attestory.engine import (
    ATTESTORY_DIR,
    artifact_key,
    audited_baseline,
    commit_file,
    commits_for_artifact,
    diff_file_snapshots,
)

SUPPORTED_EXTENSIONS = {".xlsx", ".pptx", ".html", ".csv"}
MAX_EXCEL_ACTION_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_OPENAI_FILE_RESPONSE_BYTES = 10 * 1024 * 1024
EXCEL_ACTION_RESULT_TTL_SECONDS = 15 * 60
SERVER_TOKEN_ENV = "ATTESTORY_SERVER_TOKEN"
MIN_SERVER_TOKEN_LENGTH = 32
UPLOAD_ARTIFACT_PREFIX = f"{ATTESTORY_DIR}/uploads"
# Reachable without the bearer token: the health check, and the edit-and-verify
# download links, which a browser follows without headers. Those links contain
# a random 128-bit audit ID and expire after EXCEL_ACTION_RESULT_TTL_SECONDS.
_PUBLIC_PATHS = {"/health"}
_PUBLIC_DOWNLOAD_PREFIX = "/v1/excel/edit-verify/"
_PUBLIC_DOWNLOAD_SUFFIXES = ("/candidate", "/receipt")


def _is_public(method: str, path: str) -> bool:
    if path in _PUBLIC_PATHS:
        return True
    return (
        method in {"GET", "HEAD"}
        and path.startswith(_PUBLIC_DOWNLOAD_PREFIX)
        and path.endswith(_PUBLIC_DOWNLOAD_SUFFIXES)
    )


def validate_server_token(token: str | None) -> str | None:
    """Return the token, or None when unset; reject tokens too short to be secret."""
    if token is None or token == "":
        return None
    if len(token) < MIN_SERVER_TOKEN_LENGTH:
        raise ValueError(
            f"{SERVER_TOKEN_ENV} must be at least {MIN_SERVER_TOKEN_LENGTH} characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    return token
TRUSTED_OPENAI_FILE_HOSTS = {
    "files.oaiusercontent.com",
    "api.openai.com",
}


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _download_openai_file_reference(download_link: str) -> tuple[bytes, str]:
    """Download one trusted OpenAI file reference with strict limits."""
    parsed = urlparse(download_link)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in TRUSTED_OPENAI_FILE_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
    ):
        raise ValueError("The file reference is from an untrusted source.")

    expires = parse_qs(parsed.query).get("se")
    if expires:
        try:
            expiration = datetime.fromisoformat(expires[0])
            if expiration.tzinfo is None:
                expiration = expiration.replace(tzinfo=UTC)
            if expiration <= datetime.now(UTC):
                raise TimeoutError("The file reference has expired.")
        except (TypeError, ValueError):
            pass

    opener = build_opener(_NoRedirectHandler())
    request = URLRequest(download_link, method="GET")
    try:
        with opener.open(request, timeout=10) as response:
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > MAX_EXCEL_ACTION_UPLOAD_BYTES:
                raise ValueError("The workbook is larger than 25 MiB.")
            chunks: list[bytes] = []
            downloaded = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > MAX_EXCEL_ACTION_UPLOAD_BYTES:
                    raise ValueError("The workbook is larger than 25 MiB.")
                chunks.append(chunk)
            content_type = response.headers.get("Content-Type", "")
            return b"".join(chunks), content_type
    except TimeoutError as error:
        raise TimeoutError("The file reference expired or timed out.") from error
    except HTTPError as error:
        if error.code in (400, 403, 404, 410):
            raise TimeoutError("The file reference is expired or unavailable.") from error
        raise RuntimeError("The file reference could not be downloaded.") from error
    except URLError as error:
        raise TimeoutError("The file reference expired or timed out.") from error


def create_app(root: Path | None = None, *, token: str | None = None) -> FastAPI:
    """Create the local HTTP bridge scoped to a single workspace.

    With ``token`` set, every route except the health check and the
    edit-and-verify download links requires ``Authorization: Bearer <token>``.
    """
    workspace = (root or Path.cwd()).resolve()
    token = validate_server_token(token)
    app = FastAPI(title="Attestory Local Audit API", version=__version__)
    excel_action_results: dict[str, dict[str, Any]] = {}

    if token is not None:
        expected = f"Bearer {token}".encode()

        @app.middleware("http")
        async def require_bearer_token(request: Request, call_next):
            if not _is_public(request.method, request.url.path):
                supplied = request.headers.get("authorization", "").encode()
                if not hmac.compare_digest(supplied, expected):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "Missing or invalid bearer token."},
                        headers={"WWW-Authenticate": "Bearer"},
                    )
            return await call_next(request)

    def resolve_workspace_file(file_path: str) -> Path:
        candidate = Path(file_path).expanduser()
        if not candidate.is_absolute():
            candidate = workspace / candidate
        resolved = candidate.resolve()
        if not resolved.is_relative_to(workspace):
            raise HTTPException(
                status_code=400, detail="file_path must be inside the workspace."
            )
        if resolved.is_relative_to(workspace / ATTESTORY_DIR):
            raise HTTPException(
                status_code=400,
                detail=f"file_path must not be inside {ATTESTORY_DIR}/.",
            )
        if resolved.suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status_code=400,
                detail="Supported formats are .xlsx, .pptx, .html, and .csv.",
            )
        if not resolved.is_file():
            raise HTTPException(status_code=404, detail="File not found.")
        return resolved

    def load_history() -> dict:
        path = workspace / ATTESTORY_DIR / "history.json"
        if not path.exists():
            raise HTTPException(status_code=404, detail="No Attestory history found.")
        return json.loads(path.read_text(encoding="utf-8"))

    def resolve_artifact_key(filename: str) -> str:
        try:
            return artifact_key(workspace, Path(filename))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    def get_excel_action_result(audit_id: str) -> dict[str, Any]:
        result = excel_action_results.get(audit_id)
        if result is None or result["expires_at"] <= time.monotonic():
            excel_action_results.pop(audit_id, None)
            raise HTTPException(
                status_code=410,
                detail=(
                    "Audit download has expired. Re-upload the workbook and run "
                    "the audit again to obtain new downloadable files."
                ),
            )
        return result

    async def expire_excel_action_result(audit_id: str) -> None:
        await asyncio.sleep(EXCEL_ACTION_RESULT_TTL_SECONDS)
        excel_action_results.pop(audit_id, None)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.get("/v1/context")
    async def context() -> dict:
        meta_dir = workspace / ATTESTORY_DIR
        rules_path = meta_dir / "rules.yaml"
        changelog_path = meta_dir / "changelog.md"
        if not rules_path.exists():
            raise HTTPException(status_code=404, detail="No Attestory rules found.")
        changelog = (
            changelog_path.read_text(encoding="utf-8")
            if changelog_path.exists()
            else ""
        )
        entries = changelog.split("\n## ")
        recent_entries = entries[-20:]
        if recent_entries and not recent_entries[0].startswith("#"):
            recent_entries[0] = "## " + recent_entries[0]
        return {
            "rules_yaml": rules_path.read_text(encoding="utf-8"),
            "recent_changelog": "\n".join(recent_entries)[-20000:],
        }

    @app.post("/v1/excel/edit-verify")
    async def edit_verify_excel(
        request: Request,
    ) -> dict[str, Any]:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith("application/json"):
            body = await request.json()
            if not body.get("confirm_backend_processing"):
                raise HTTPException(
                    status_code=400,
                    detail="Confirm backend processing before using workbook references.",
                )

            refs = body.get("openaiFileIdRefs")
            if not isinstance(refs, list):
                raise HTTPException(
                    status_code=422,
                    detail="openaiFileIdRefs must be an array.",
                )

            candidate_id = body.get("candidate_file_id")
            if not isinstance(candidate_id, str) or not candidate_id.strip():
                raise HTTPException(
                    status_code=422, detail="candidate_file_id must be a non-empty string."
                )
            original_id = body.get("original_file_id")
            role_ids = {"candidate": candidate_id}
            if "original_file_id" in body:
                if not isinstance(original_id, str) or not original_id.strip():
                    raise HTTPException(
                        status_code=422, detail="original_file_id must be a non-empty string."
                    )
                if original_id == candidate_id:
                    raise HTTPException(
                        status_code=422,
                        detail="original_file_id and candidate_file_id must be distinct.",
                    )
                role_ids["original"] = original_id

            by_id: dict[str, dict[str, Any]] = {}
            for ref in refs:
                if not isinstance(ref, dict):
                    raise HTTPException(
                        status_code=422,
                        detail="Each workbook file reference must be an object.",
                    )
                file_id = ref.get("id")
                if not isinstance(file_id, str) or not file_id.strip():
                    raise HTTPException(
                        status_code=422,
                        detail="Each workbook file reference must have a non-empty id.",
                    )
                if file_id in by_id:
                    raise HTTPException(
                        status_code=422, detail="Duplicate workbook file reference id."
                    )
                by_id[file_id] = ref

            by_role = {}
            for role, file_id in role_ids.items():
                if file_id not in by_id:
                    raise HTTPException(
                        status_code=422,
                        detail=f"Unknown {role}_file_id in openaiFileIdRefs.",
                    )
                by_role[role] = by_id[file_id]
            if len(by_id) != len(by_role):
                raise HTTPException(
                    status_code=422,
                    detail="Every workbook reference must match a workbook file ID argument.",
                )

            download_results: dict[str, bytes] = {}
            for role, ref in by_role.items():
                download_link = ref.get("download_link")
                name = str(ref.get("name") or f"{role}.xlsx")
                if not isinstance(download_link, str):
                    raise HTTPException(
                        status_code=422,
                        detail=f"The {role} workbook reference has no download_link.",
                    )
                if Path(name).suffix.lower() != ".xlsx":
                    raise HTTPException(
                        status_code=400,
                        detail=f"The {role} workbook reference must be an XLSX file.",
                    )
                try:
                    downloaded, _ = await asyncio.to_thread(
                        _download_openai_file_reference, download_link
                    )
                except TimeoutError as error:
                    raise HTTPException(
                        status_code=410,
                        detail=f"The {role} workbook reference is expired or unavailable.",
                    ) from error
                except ValueError as error:
                    raise HTTPException(
                        status_code=400,
                        detail=f"The {role} workbook reference is invalid: {error}",
                    ) from error
                except RuntimeError as error:
                    raise HTTPException(
                        status_code=502,
                        detail=f"The {role} workbook reference could not be downloaded.",
                    ) from error
                download_results[role] = downloaded

            original_bytes = download_results.get("original")
            candidate_bytes = download_results["candidate"]
            candidate_name = str(by_role["candidate"].get("name") or "candidate.xlsx")
            candidate_name = Path(candidate_name).name
            if len(candidate_bytes) > MAX_EXCEL_ACTION_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Each XLSX download must be 25 MiB or smaller.",
                )
        else:
            form = await request.form()
            original_file = form.get("original_file")
            candidate_upload = form.get("candidate_file")
            confirm_backend_processing = str(
                form.get("confirm_backend_processing", "")
            ).lower() in {"true", "1", "yes"}
            if not confirm_backend_processing:
                raise HTTPException(
                    status_code=400,
                    detail="Confirm backend processing before uploading workbooks.",
                )

            if candidate_upload is None or not hasattr(candidate_upload, "read"):
                raise HTTPException(
                    status_code=422,
                    detail="candidate_file is required.",
                )
            candidate_name = Path(
                str(getattr(candidate_upload, "filename", "") or "")
            ).name
            if (
                (
                    original_file is not None
                    and Path(str(getattr(original_file, "filename", "") or "")).suffix.lower()
                    != ".xlsx"
                )
                or Path(candidate_name).suffix.lower() != ".xlsx"
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Provided files must be XLSX files.",
                )

            original_bytes = (
                await original_file.read(MAX_EXCEL_ACTION_UPLOAD_BYTES + 1)
                if original_file is not None
                else None
            )
            candidate_bytes = await candidate_upload.read(
                MAX_EXCEL_ACTION_UPLOAD_BYTES + 1
            )
            if (
                (
                    original_bytes is not None
                    and len(original_bytes) > MAX_EXCEL_ACTION_UPLOAD_BYTES
                )
                or len(candidate_bytes) > MAX_EXCEL_ACTION_UPLOAD_BYTES
            ):
                raise HTTPException(
                    status_code=413,
                    detail="Each XLSX upload must be 25 MiB or smaller.",
                )

        try:
            result = verify_excel_edit(
                original_bytes,
                candidate_bytes,
                filename=candidate_name,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

        audit_id = uuid.uuid4().hex
        candidate_sha256 = hashlib.sha256(candidate_bytes).hexdigest()
        receipt_html = result.receipt_html or _incomplete_excel_receipt(result)
        receipt_bytes = receipt_html.encode("utf-8")
        receipt_sha256 = hashlib.sha256(receipt_bytes).hexdigest()
        expires_at = time.monotonic() + EXCEL_ACTION_RESULT_TTL_SECONDS
        excel_action_results[audit_id] = {
            "candidate": candidate_bytes,
            "candidate_sha256": candidate_sha256,
            "receipt": receipt_bytes,
            "receipt_sha256": receipt_sha256,
            "expires_at": expires_at,
        }
        asyncio.create_task(expire_excel_action_result(audit_id))

        base_url = str(request.base_url).rstrip("/")
        incomplete_findings = result.outcome.get("incomplete_findings", [])
        actionable_findings = [
            finding
            for finding in result.cell_findings
            if finding.get("kind") != "incomplete"
        ]
        openai_file_response: list[dict[str, str]] = []
        undelivered_files: list[dict[str, str]] = []

        if len(candidate_bytes) <= MAX_OPENAI_FILE_RESPONSE_BYTES:
            openai_file_response.append(
                {
                    "name": candidate_name,
                    "mime_type": (
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                    "content": base64.b64encode(candidate_bytes).decode("ascii"),
                }
            )
        else:
            undelivered_files.append(
                {
                    "name": candidate_name,
                    "reason": (
                        "The audited workbook exceeds the 10 MiB ChatGPT "
                        "attachment limit."
                    ),
                }
            )

        if len(receipt_bytes) <= MAX_OPENAI_FILE_RESPONSE_BYTES:
            openai_file_response.append(
                {
                    "name": "audit-receipt.html",
                    "mime_type": "text/html",
                    "content": base64.b64encode(receipt_bytes).decode("ascii"),
                }
            )
        else:
            undelivered_files.append(
                {
                    "name": "audit-receipt.html",
                    "reason": (
                        "The audit receipt exceeds the 10 MiB ChatGPT "
                        "attachment limit."
                    ),
                }
            )

        if undelivered_files:
            attachment_delivery = {
                "status": "partial" if openai_file_response else "failed",
                "undelivered": undelivered_files,
                "recovery": (
                    "The audit outcome is preserved. The 10 MiB attachment limit "
                    "was exceeded. Reduce the workbook size and re-upload it, "
                    "or retry the audit to generate attachments."
                ),
            }
        else:
            attachment_delivery = {
                "status": "delivered",
                "undelivered": [],
                "recovery": None,
            }

        return {
            "audit_id": audit_id,
            "filename": candidate_name,
            "status": result.status,
            "audit_outcome": result.status,
            "verified": result.verified,
            "outcome": {
                "status": result.status,
                "passed": result.status == "PASS",
                "verified": result.verified,
            },
            "original_sha256": result.original_sha256,
            "candidate_sha256": candidate_sha256,
            "baseline_sha256": result.baseline_sha256,
            "receipt_sha256": receipt_sha256,
            "findings": result.findings,
            "cell_findings": result.cell_findings,
            "actionable_findings": actionable_findings,
            "incomplete_findings": incomplete_findings,
            "required_checks": result.record.get("required_checks", [])
            if result.record
            else [],
            "openaiFileResponse": openai_file_response,
            "attachment_delivery": attachment_delivery,
            "candidate_download_url": (
                f"{base_url}/v1/excel/edit-verify/{audit_id}/candidate"
            ),
            "receipt_download_url": (
                f"{base_url}/v1/excel/edit-verify/{audit_id}/receipt"
            ),
            "downloads_expire_in_seconds": EXCEL_ACTION_RESULT_TTL_SECONDS,
        }

    @app.get("/v1/excel/edit-verify/{audit_id}/candidate")
    async def download_excel_candidate(audit_id: str) -> Response:
        result = get_excel_action_result(audit_id)
        return Response(
            content=result["candidate"],
            media_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            headers={
                "Content-Disposition": 'attachment; filename="candidate.xlsx"',
                "Cache-Control": "no-store",
                "X-Attestory-SHA256": result["candidate_sha256"],
            },
        )

    @app.get("/v1/excel/edit-verify/{audit_id}/receipt")
    async def download_excel_receipt(audit_id: str) -> Response:
        result = get_excel_action_result(audit_id)
        return Response(
            content=result["receipt"],
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="audit-receipt.html"',
                "Cache-Control": "no-store",
                "X-Attestory-SHA256": result["receipt_sha256"],
            },
        )

    @app.post("/v1/commit")
    async def commit(request: Request) -> dict:
        content_type = request.headers.get("content-type", "")
        staged_dir: Path | None = None
        target_file: Path
        artifact_path: str | None = None
        message = ""
        try:
            if content_type.startswith("multipart/form-data"):
                form = await request.form()
                message = str(form.get("message", ""))
                upload = form.get("file") or form.get("upload")
                file_path = form.get("file_path")
                if upload is not None:
                    filename = Path(str(getattr(upload, "filename", ""))).name
                    if (
                        not filename
                        or Path(filename).suffix.lower() not in SUPPORTED_EXTENSIONS
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail="Upload must use a supported file format.",
                        )
                    staged_dir = (
                        workspace / ATTESTORY_DIR / ".incoming" / uuid.uuid4().hex
                    )
                    staged_dir.mkdir(parents=True, exist_ok=False)
                    target_file = staged_dir / filename
                    # Uploads get their own history, so an upload can't add
                    # audits to (or become the baseline of) a workspace file
                    # with the same name.
                    artifact_path = f"{UPLOAD_ARTIFACT_PREFIX}/{filename}"
                    target_file.write_bytes(await upload.read())
                elif file_path:
                    target_file = resolve_workspace_file(str(file_path))
                else:
                    raise HTTPException(
                        status_code=400,
                        detail="Provide file_path or upload a file.",
                    )
            else:
                body = await request.json()
                if not isinstance(body, dict):
                    raise HTTPException(
                        status_code=400, detail="JSON request body must be an object."
                    )
                file_path = body.get("file_path")
                if not file_path:
                    raise HTTPException(
                        status_code=400, detail="file_path is required."
                    )
                message = str(body.get("message", ""))
                target_file = resolve_workspace_file(str(file_path))

            result = commit_file(
                workspace,
                target_file,
                message=message,
                artifact_path=artifact_path,
            )
        except HTTPException:
            raise
        except (ValueError, json.JSONDecodeError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        finally:
            if staged_dir is not None:
                shutil.rmtree(staged_dir)

        record = result["record"]
        diff = result["diff"] or {}
        return {
            "file": record["file"],
            "version": record["version"],
            "sha256": record["sha256"],
            "audit_id": record.get("audit_id"),
            "audit_status": record["audit_status"],
            "passed": record["audit_status"] == "PASS",
            "baseline_eligible": record.get("baseline_eligible"),
            "incomplete_findings": record.get("incomplete_findings", []),
            "diff_summary": record["diff_summary"],
            "hardcode_overrides": diff.get("hardcode_overrides", []),
            "formula_changes": diff.get("formula_changes", []),
            "formula_to_blanks": diff.get("formula_to_blanks", []),
            "missing_formula_cells": diff.get("missing_formula_cells", []),
            "rule_violations": record["rule_violations"],
        }

    @app.get("/v1/diff/{filename:path}")
    async def diff(filename: str) -> dict:
        history = load_history()
        key = resolve_artifact_key(filename)
        commits = commits_for_artifact(history, key)
        baseline = audited_baseline(commits, commits[-1]) if commits else None
        if baseline is None:
            raise HTTPException(
                status_code=404,
                detail=f"The latest audit of {key} has no baseline to diff against.",
            )
        report = diff_file_snapshots(
            workspace / baseline["snapshot"],
            workspace / commits[-1]["snapshot"],
            key,
        )
        return {
            "file": key,
            "from_version": baseline["version"],
            "to_version": commits[-1]["version"],
            **report,
        }

    @app.post("/v1/report/{filename:path}")
    async def report(
        filename: str,
        version: int | None = None,
        audit_id: str | None = None,
    ) -> dict:
        try:
            return generate_report(
                workspace,
                resolve_artifact_key(filename),
                version=version,
                audit_id=audit_id,
            )
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    return app


def _incomplete_excel_receipt(result: ExcelEditResult) -> str:
    payload = html.escape(
        json.dumps(
            {
                "status": result.status,
                "original_sha256": result.original_sha256,
                "candidate_sha256": result.candidate_sha256,
                "findings": result.findings,
                "incomplete_findings": result.outcome.get(
                    "incomplete_findings", []
                ),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return (
        "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\">"
        "<title>Attestory incomplete audit receipt</title>"
        "<h1>INCOMPLETE - verification not completed</h1>"
        "<p>This integration receipt records unavailable audit evidence. "
        "It is not a signed workspace report.</p>"
        f"<pre>{payload}</pre></html>"
    )
