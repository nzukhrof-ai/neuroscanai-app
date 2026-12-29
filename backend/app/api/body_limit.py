"""A size limit on every request body that is not an upload (SECURITY.md section 10, D254).

Without it anybody could send gigabytes of JSON to an open address such as /auth/login, and the
framework would keep all of it in memory. The upload routes read their body in pieces and have
their own limits (services/uploads.py, services/profile_photo.py).

Plain ASGI, not `@app.middleware("http")`, for the reason given in app/api/csrf.py.
"""

import re

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY_BYTES = 1024 * 1024
TOO_LARGE = "The request is too large."
_UPLOADS = re.compile(r"/scans(/studies(/examination)?|/[^/]+/sequences/[^/]+)?|/auth/me/photo")


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or _UPLOADS.fullmatch(scope["path"]):
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            refusal = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE, content={"detail": TOO_LARGE}
            )
            await refusal(scope, receive, send)
            return
        seen = 0

        async def limited() -> Message:
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > MAX_BODY_BYTES:  # sent in pieces, without a length
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, detail=TOO_LARGE)
            return message

        await self.app(scope, limited, send)


def add_body_limit(app: FastAPI) -> None:
    app.add_middleware(BodyLimitMiddleware)
