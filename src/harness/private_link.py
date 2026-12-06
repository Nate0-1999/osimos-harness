"""Admission to the daemon's HTTP routes and live socket (SD-133)."""

import asyncio
import hashlib
import re
from ipaddress import IPv6Address
from pathlib import Path
from secrets import compare_digest

from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

_LOCAL = frozenset({"127.0.0.1", "localhost", "rack.localhost", "[::1]"})
_AUTHORITY = re.compile(r"(?:[a-z0-9-]+(?:\.[a-z0-9-]+)*|\[::1\])(?::[0-9]+)?")
_PROOF = "x-osimos-device-proof"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""


class PrivateEntry:
    def __init__(self, app: ASGIApp, home: Path):
        self.app = app
        self.origin = home / "private-origin"
        self.proof = home / "private-device-proof.sha256"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        origins = headers.getlist("origin")
        proofs = headers.getlist(_PROOF)
        host = hosts[0].lower() if len(hosts) == 1 else ""
        local = host.rsplit(":", 1)[0] if re.search(r":\d+$", host) else host
        peer = scope.get("client")
        # WALL credentials / SD-133: a forwarding header cannot turn a browser into a local caller.
        direct = (
            peer
            and peer[0] in {"127.0.0.1", "::1"}
            and not any(name == "forwarded" or name.startswith("x-forwarded-") for name in headers)
        )
        page_navigation = (
            local != "rack.localhost"
            and scope.get("method") == "GET"
            and scope["path"] == "/"
            and not scope.get("query_string")
            and headers.get("sec-fetch-mode") == "navigate"
            and headers.get("sec-fetch-dest") == "document"
        )
        external = headers.get("sec-fetch-site") in {"cross-site", "same-site"}
        origin = "https://" + host.removesuffix(":443")
        configured = _read(self.origin).removesuffix(":443")
        if direct and local in _LOCAL and _AUTHORITY.fullmatch(host) and configured != origin:
            rack_navigation = (
                local == "rack.localhost"
                and scope["path"] == "/"
                and headers.get("sec-fetch-dest") == "iframe"
                and scope.get("method") == "GET"
            )
            if (
                not proofs
                and (not external or page_navigation or rack_navigation)
                and (not origins or origins == [f"http://{host}"])
            ):
                await self.app(scope, receive, send)
                return
        elif direct and configured == origin and _valid_private_host(host):
            same_site = headers.get("sec-fetch-site") in {None, "none", "same-origin"}
            if (same_site or (external and page_navigation)) and (
                not origins or origins == [origin]
            ):
                expected = _read(self.proof)
                if (
                    len(proofs) == 1
                    and len(proofs[0]) >= 43
                    and proofs[0].isascii()
                    and compare_digest(expected, hashlib.sha256(proofs[0].encode()).hexdigest())
                    and scope["path"] != "/v1/t3/front/open"
                    and (scope["type"] != "websocket" or origins == [origin])
                ):
                    # Keep the adapter's assertion out of route handlers, errors and browser data.
                    scope = dict(
                        scope,
                        private_origin=origin,
                        headers=[
                            (k, v) for k, v in scope["headers"] if k.lower() != _PROOF.encode()
                        ],
                    )
                    if scope["type"] == "websocket":
                        await self._socket(scope, receive, send, origin, expected)
                    else:
                        await self.app(scope, receive, send)
                    return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            refusal = Response(status_code=403, headers={"Cache-Control": "no-store"})
            await refusal(scope, receive, send)

    async def _socket(self, scope: Scope, receive: Receive, send: Send, origin: str, proof: str):
        closed = False

        async def deliver(event):
            nonlocal closed
            if closed:
                return
            if event["type"] == "websocket.close":
                closed = True
            await send(event)

        async def revoked():
            while _read(self.origin).removesuffix(":443") == origin and _read(self.proof) == proof:
                await asyncio.sleep(0.25)

        session = asyncio.create_task(self.app(scope, receive, deliver))
        watch = asyncio.create_task(revoked())
        try:
            await asyncio.wait((session, watch), return_when=asyncio.FIRST_COMPLETED)
            if session.done():
                await session
            else:
                session.cancel()
                await deliver({"type": "websocket.close", "code": 1008})
        finally:
            for task in (watch, session):
                task.cancel()
            await asyncio.gather(watch, session, return_exceptions=True)


def _valid_private_host(host: str) -> bool:
    if _AUTHORITY.fullmatch(host):
        return True
    match = re.fullmatch(r"\[([0-9a-f:.]+)\](?::[0-9]+)?", host)
    if match:
        try:
            IPv6Address(match[1])
            return True
        except ValueError:
            pass
    return False


def protect_entry(app: FastAPI, home: Path) -> FastAPI:
    app.add_middleware(PrivateEntry, home=home)
    return app
