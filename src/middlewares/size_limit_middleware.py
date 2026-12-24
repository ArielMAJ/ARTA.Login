from fastapi import HTTPException, status
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BYTES = 32 * 1024
"""The largest form has a name, an email and two passwords"""


class SizeLimitMiddleware:
    """
    Stops reading a body when it gets too large. It counts what arrives, since the size a
    request says it has can be missing or a lie.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        size = 0

        async def receive_and_count() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BYTES:
                raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
            return message

        await self.app(scope, receive_and_count, send)
