"""Forward admitted Serve requests to the existing loopback daemon (SD-133)."""

import asyncio
import contextlib
import posixpath
import secrets
import time
from urllib.parse import quote, urlsplit

import httpx
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from harness.t3_client import T3Error
from harness.t3_passthrough import hosting_answer

FRAME_PORT = 8443

_PROOF = b"x-osimos-device-proof"
_HOP = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"proxy-connection",
    b"te",
    b"trailer",
    b"transfer-encoding",
    b"upgrade",
}


def _headers(raw, upgrade=False):
    nominated = {
        v.strip().lower()
        for k, value in raw
        if k.lower() == b"connection"
        for v in value.split(b",")
    }
    return [
        (k, v)
        for k, v in raw
        if k.lower() not in (_HOP | nominated | {_PROOF})
        and not k.lower().startswith((b"x-forwarded-", b"tailscale-"))
        and k.lower() != b"forwarded"
        and not (upgrade and k.lower().startswith(b"sec-websocket-"))
    ]


class PhoneFront:
    def __init__(self, authority, daemon_port, *, frame_parent=None, t3=None):
        self.authority = authority.lower()
        self.port = daemon_port
        self.addresses = set()
        self.valid_until = 0.0
        self.proof = ""
        self.active = set()
        self.startup_check = None
        self.frame_parent = frame_parent
        self.t3 = t3

    def frame_request(self, scope, headers, path):
        origin = "https://" + self.authority
        if headers.getlist("origin") not in ([], [origin]):
            return False
        site = headers.get("sec-fetch-site")
        if site in {"same-site", "cross-site"}:
            # The sole cross-origin resource is the native frame's initial document.
            return (
                site == "same-site"
                and scope.get("method") == "GET"
                and headers.get("sec-fetch-dest") == "iframe"
                and headers.get("referer", "").rstrip("/") == self.frame_parent
                and not path.startswith(("/api/", "/oauth/", "/.well-known/"))
            )
        if scope["type"] == "websocket":
            return path == "/ws"
        if path.startswith(("/api/", "/oauth/", "/.well-known/")):
            return path in {
                "/.well-known/t3/environment",
                "/api/auth/session",
                "/api/auth/browser-session",
                "/api/auth/websocket-ticket/rpc",
            } or (scope["method"] == "GET" and path.startswith("/api/orchestration/"))
        return scope["method"] in {"GET", "HEAD"}

    def revoke(self):
        self.addresses.clear()
        self.proof = ""
        for task in tuple(self.active):
            task.cancel()

    async def __call__(self, scope, receive, send):
        headers = Headers(scope=scope)
        proof = self.proof
        websocket = scope["type"] == "websocket"
        path = scope["path"]
        if self.frame_parent:
            # ASGI supplies the decoded path. Authorize and dispatch the same absolute path.
            path = path.replace("\\", "/")
            directory = path.endswith(("/", "/.", "/.."))
            path = posixpath.normpath("/" + path.lstrip("/"))
            if directory and path != "/":
                path += "/"
        authorities = {self.authority}
        if ":" not in self.authority:
            authorities.add(self.authority + ":443")
        if self.startup_check and headers.get("x-osimos-phone-check") == self.startup_check:
            self.startup_check = None
        # WALL credentials / SD-133: Serve supplies the device address. A browser hitting
        # this loopback port directly cannot supply the private Host.
        permitted = (
            proof
            and time.monotonic() < self.valid_until
            and all(
                len(values := headers.getlist(name)) == 1 and values[0].lower() in authorities
                for name in ("host", "x-forwarded-host")
            )
            and headers.getlist("x-forwarded-proto") == ["https"]
            and len(headers.getlist("x-forwarded-for")) == 1
            and headers["x-forwarded-for"] in self.addresses
            and bool(headers.get("tailscale-user-login"))
            and "tailscale-funnel-request" not in headers
            and (not websocket or headers.getlist("origin") == ["https://" + self.authority])
            and (not self.frame_parent or self.frame_request(scope, headers, path))
        )
        if not permitted:
            if websocket:
                await send({"type": "websocket.close", "code": 1008})
            else:
                await Response(status_code=403, headers={"Cache-Control": "no-store"})(
                    scope, receive, send
                )
            return
        task = asyncio.current_task()
        self.active.add(task)
        socket = WebSocket(scope, receive, send) if websocket else None
        try:
            # Host, browser Origin and Fetch Metadata must survive unchanged.
            # Reject attempts to nominate them as hop-by-hop headers.
            fields = _headers(scope["headers"], websocket)
            for name in (
                "host",
                "origin",
                "sec-fetch-site",
                "sec-fetch-mode",
                "sec-fetch-dest",
                "sec-fetch-user",
            ):
                if Headers(raw=fields).getlist(name) != headers.getlist(name):
                    if websocket:
                        await send({"type": "websocket.close", "code": 1008})
                    else:
                        await Response(status_code=403)(scope, receive, send)
                    return
            port = self.port
            authority = self.authority
            if self.frame_parent:
                if not self.t3 or not self.t3.running:
                    raise T3Error("T3 is stopped")
                port = urlsplit((await self.t3.client()).origin).port
                authority = f"127.0.0.1:{port}"
                fields = [
                    (k, v) for k, v in fields if k.lower() not in {b"host", b"origin", b"referer"}
                ]
                fields.append((b"host", authority.encode()))
                if "origin" in headers:
                    fields.append((b"origin", ("http://" + authority).encode()))
            else:
                # Cookies cover a hostname across ports. T3's credential belongs only to T3.
                fields = [(k, v) for k, v in fields if k.lower() != b"cookie"]
                fields.append((_PROOF, proof.encode("ascii")))
            raw_path = (
                quote(path, safe="/!$&'()*+,;=:@").encode()
                if self.frame_parent
                else scope["raw_path"]
            )
            target = raw_path + (b"?" + scope["query_string"] if scope["query_string"] else b"")
            if socket is not None:
                await self.socket(socket, target, fields, authority, port)
            else:
                request = Request(scope, receive)
                url = httpx.URL(f"http://127.0.0.1:{port}").copy_with(raw_path=target)
                async with httpx.AsyncClient(trust_env=False, timeout=None) as client:
                    async with client.stream(
                        request.method, url, headers=fields, content=request.stream()
                    ) as upstream:
                        response = StreamingResponse(
                            upstream.aiter_raw(), status_code=upstream.status_code
                        )
                        response.raw_headers = _headers(upstream.headers.raw)
                        if self.frame_parent:
                            response.raw_headers = hosting_answer(
                                response.raw_headers, self.frame_parent, private=True
                            )
                            if (
                                path == "/api/auth/browser-session"
                                and request.method == "POST"
                                and upstream.is_success
                                and "set-cookie" in upstream.headers
                            ):
                                # Confirm the exchange without exposing T3's credential.
                                response.set_cookie(
                                    "__Host-osimos-t3-pair", secrets.token_hex(16), secure=True
                                )
                        response.headers["Cache-Control"] = "no-store"
                        await response(scope, receive, send)
        except (OSError, T3Error, httpx.HTTPError, WebSocketException):
            if socket is not None:
                with contextlib.suppress(RuntimeError, OSError):
                    if self.frame_parent and socket.application_state == WebSocketState.CONNECTING:
                        # Admission succeeded. Send the unavailable-server code on the wire.
                        await socket.accept()
                    await socket.close(code=1011)
            else:
                with contextlib.suppress(RuntimeError, OSError):
                    await Response(status_code=502)(scope, receive, send)
        except asyncio.CancelledError:
            if websocket:
                with contextlib.suppress(RuntimeError, OSError):
                    await send({"type": "websocket.close", "code": 1008})
            else:
                with contextlib.suppress(RuntimeError, OSError):
                    await Response(status_code=403)(scope, receive, send)
        finally:
            self.active.discard(task)

    async def socket(self, socket, path, fields, authority, port):
        # The URI supplies Host. The explicit host and port pin the TCP dial to the daemon.
        extra = [(k.decode("ascii"), v.decode("latin1")) for k, v in fields if k.lower() != b"host"]
        async with connect(
            "ws://" + authority + path.decode("ascii"),
            host="127.0.0.1",
            port=port,
            proxy=None,
            additional_headers=extra,
            subprotocols=socket.scope["subprotocols"] or None,
            max_size=None,
            close_timeout=1,
        ) as upstream:
            await socket.accept(subprotocol=upstream.subprotocol)

            async def to_daemon():
                while True:
                    event = await socket.receive()
                    if event["type"] == "websocket.disconnect":
                        return
                    await upstream.send(
                        event["bytes"] if event.get("bytes") is not None else event["text"]
                    )

            async def to_phone():
                async for data in upstream:
                    if isinstance(data, bytes):
                        await socket.send_bytes(data)
                    else:
                        await socket.send_text(data)

            tasks = [asyncio.create_task(f()) for f in (to_daemon, to_phone)]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                code = upstream.close_code
                if code in (1000, 1008, 1013):
                    await socket.close(code, upstream.close_reason or "")
                else:
                    await socket.close(1011 if self.frame_parent and code != 1001 else 1001)
