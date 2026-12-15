"""API-key authentication for browser and machine WebSocket clients."""

import hmac
import os

from starlette.websockets import WebSocket


def ws_authorized(ws: WebSocket) -> bool:
    """Match the HTTP key policy, with a query credential for browsers."""
    expected = os.getenv("APP_API_KEY")
    if not expected:
        return True
    candidates = (
        ws.headers.get("x-api-key", "").strip(),
        ws.headers.get("authorization", "").removeprefix("Bearer ").strip(),
        ws.query_params.get("api_key", ""),
    )
    # Byte comparisons also safely reject non-ASCII invalid credentials.
    return any(hmac.compare_digest(value.encode("utf-8"), expected.encode("utf-8"))
               for value in candidates)
