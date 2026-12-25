"""Routes whose errors never repeat what was typed (D207, D212)."""

from collections.abc import Callable, Coroutine, Mapping
from typing import Any

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute


def quiet_route(field_errors: Mapping[str, str], not_valid: str) -> type[APIRoute]:
    """FastAPI's own reply to a refused body repeats the values that were sent. This one names the
    field and says what is allowed."""

    class QuietRoute(APIRoute):
        def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
            handler = super().get_route_handler()

            async def quiet(request: Request) -> Response:
                try:
                    return await handler(request)
                except RequestValidationError as exc:
                    names = [str(error["loc"][-1]) for error in exc.errors() if error["loc"]]
                    detail: object = [
                        {"loc": ["body", name], "msg": message}
                        for name, message in field_errors.items()
                        if name in names
                    ]
                return JSONResponse({"detail": detail or not_valid}, status_code=422)

            return quiet

    return QuietRoute
