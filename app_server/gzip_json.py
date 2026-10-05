"""gzip for JSON responses (ASGI middleware).

The map's per-point payloads (``/data`` pages, ``/metadata``, ``/topics``)
are highly repetitive JSON — a 2000-row stream page is ~880 KB raw and
~85 KB gzipped — and nothing in front of the app server compresses them
(the reference nginx configs don't enable gzip). This middleware gzips any
``application/json`` response at or above ``minimum_size`` bytes when the
client advertises ``Accept-Encoding: gzip``.

Deliberately narrower than Starlette's ``GZipMiddleware``: only JSON, and
only single-body responses. Streaming bodies (SSE chat turns, generated
files, thumbnails, atlases) pass through untouched — a gzip stream would
buffer SSE keepalives, and images don't compress.
"""

import gzip

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class JSONGZipMiddleware:
    def __init__(
        self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 5
    ) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        accept = Headers(scope=scope).get("accept-encoding", "")
        if "gzip" not in accept:
            await self.app(scope, receive, send)
            return

        start_message: Message | None = None
        passthrough = False

        async def send_wrapper(message: Message) -> None:
            nonlocal start_message, passthrough
            if passthrough:
                await send(message)
                return
            msg_type = message["type"]
            if msg_type == "http.response.start":
                headers = Headers(raw=message["headers"])
                content_type = headers.get("content-type", "")
                if (
                    not content_type.startswith("application/json")
                    or "content-encoding" in headers
                ):
                    passthrough = True
                    await send(message)
                    return
                # Hold the start message until the body tells us whether
                # it is a single, compressible chunk.
                start_message = message
                return
            if msg_type == "http.response.body" and start_message is not None:
                body = message.get("body", b"")
                more_body = message.get("more_body", False)
                start = start_message
                start_message = None
                if more_body or len(body) < self.minimum_size:
                    passthrough = True
                    await send(start)
                    await send(message)
                    return
                compressed = gzip.compress(body, compresslevel=self.compresslevel)
                headers = MutableHeaders(raw=start["headers"])
                headers["Content-Encoding"] = "gzip"
                headers["Content-Length"] = str(len(compressed))
                headers.add_vary_header("Accept-Encoding")
                passthrough = True
                await send(start)
                await send({"type": "http.response.body", "body": compressed})
                return
            await send(message)

        await self.app(scope, receive, send_wrapper)
