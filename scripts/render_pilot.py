"""Expose only the authenticated Excel audit from the installed Attestory bridge."""

import os
from hmac import compare_digest

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from attestory.server import create_app

AUDIT_PATH = "/v1/excel/edit-verify"


def create_gateway() -> ASGIApp:
    token = os.environ.get("ATTESTORY_PILOT_TOKEN", "")
    if len(token) < 32 or any(not 33 <= ord(character) <= 126 for character in token):
        raise RuntimeError(
            "ATTESTORY_PILOT_TOKEN must contain at least 32 printable ASCII characters "
            "with no spaces."
        )
    expected = f"Bearer {token}".encode("ascii")
    bridge = create_app()

    async def gateway(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await bridge(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["path"] != AUDIT_PATH or scope["method"] != "POST":
            await JSONResponse({"detail": "Not found."}, status_code=404)(
                scope, receive, send
            )
            return
        credentials = Headers(scope=scope).getlist("authorization")
        if len(credentials) != 1 or not compare_digest(
            credentials[0].encode("latin-1"), expected
        ):
            await JSONResponse(
                {"detail": "Bearer authentication required."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )(scope, receive, send)
            return
        await bridge(scope, receive, send)

    return gateway
