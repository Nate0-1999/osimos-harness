"""SD-133: admitting a second device would give it the owner's build tools."""

import asyncio
import hashlib
import io
import json
import shutil
import socket
import ssl
import subprocess
import threading
import time
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import uvicorn
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from harness import cli, phone
from harness.onboarding import OnboardingError
from harness.phone import PhoneService, Tailnet, phone_osimos, private_mapping
from harness.phone_front import PhoneFront
from harness.private_link import PrivateEntry

FIXTURE = Path(__file__).parent / "fixtures/phone"
AUTHORITY = "studio.tail-example.ts.net"


@pytest.fixture
def admitted_front():
    front = PhoneFront(AUTHORITY, 1)
    front.addresses = {"192.0.2.1"}
    front.proof = "fixture"
    front.valid_until = time.monotonic() + 30
    return front, {
        "host": AUTHORITY,
        "x-forwarded-host": AUTHORITY,
        "x-forwarded-proto": "https",
        "x-forwarded-for": "192.0.2.1",
        "tailscale-user-login": "owner@example.test",
        "origin": "https://" + AUTHORITY,
        "sec-fetch-site": "same-origin",
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("x-forwarded-host", "other.example.test"),
        ("x-forwarded-proto", "http"),
        ("tailscale-user-login", ""),
        ("tailscale-funnel-request", "1"),
        ("origin", "https://other.example.test"),
        ("connection", "Sec-Fetch-Site"),
    ],
)
def test_front_refuses_inconsistent_request_metadata(admitted_front, field, value):
    """P2.5: Serve identity and browser metadata must agree before the socket opens."""
    front, headers = admitted_front
    front.socket = AsyncMock(side_effect=AssertionError("unexpected upstream call"))
    with pytest.raises(WebSocketDisconnect) as refused:
        with TestClient(front).websocket_connect("/ws", headers={**headers, field: value}):
            pytest.fail("unexpected upgrade")
    assert refused.value.code == 1008
    front.socket.assert_not_awaited()


def test_front_strips_forwarding_metadata_before_dispatch(admitted_front):
    """P2.5: the private daemon must receive only the adapter's proof of admission."""
    front, headers = admitted_front
    forwarded = []

    async def upstream(socket, path, fields, authority, port):
        forwarded.extend(fields)
        await socket.accept()
        await socket.close()

    front.socket = upstream
    with TestClient(front).websocket_connect(
        "/ws", headers={**headers, "Forwarded": "fixture", "cookie": "t3=private"}
    ):
        pass
    observed = Headers(raw=forwarded)
    assert observed["host"] == AUTHORITY
    assert "forwarded" not in observed
    assert "cookie" not in observed


@pytest.mark.asyncio
async def test_front_revoke_ends_active_request_and_socket(admitted_front, monkeypatch):
    """P2.5: revocation interrupts both transports even when the daemon is still waiting."""
    front, headers = admitted_front
    waiting = {kind: asyncio.Event() for kind in ("http", "websocket")}
    held = asyncio.Event()

    async def upstream_http(request):
        waiting["http"].set()
        await held.wait()

    async def upstream_socket(socket, path, fields, authority, port):
        await socket.accept()
        waiting["websocket"].set()
        await held.wait()

    front.socket = upstream_socket
    transport = httpx.MockTransport(upstream_http)
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport))
    sent, tasks = {}, []
    try:
        for kind in waiting:
            scope = {
                "type": kind,
                "method": "GET",
                "path": "/",
                "raw_path": b"/",
                "query_string": b"",
                "headers": Headers(headers).raw,
            }
            sent[kind] = AsyncMock()
            receive = AsyncMock(
                return_value={"type": kind + (".request" if kind == "http" else ".connect")}
            )
            tasks.append(asyncio.create_task(front(scope, receive, sent[kind])))
        async with asyncio.timeout(2):
            await asyncio.gather(*(event.wait() for event in waiting.values()))
            front.revoke()
            done, _ = await asyncio.wait(tasks, timeout=1)
            assert len(done) == 2
            await asyncio.gather(*tasks)
        assert sent["http"].await_args_list[0].args[0]["status"] == 403
        assert sent["websocket"].await_args.args[0] == {"type": "websocket.close", "code": 1008}
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def test_phone_status_from_the_command_line(tmp_path, monkeypatch):
    """P2.5: the owner must be able to read the actual switch state from the Mac."""
    output = io.StringIO()
    monkeypatch.setattr(cli, "load_config", lambda: SimpleNamespace(home=tmp_path))
    assert cli.main(["phone", "status"], stdout=output) == 0
    assert output.getvalue().strip() == "Phone link off."


@pytest.mark.asyncio
@pytest.mark.parametrize("configuration", ["occupied", "public before start", "public on mapping"])
async def test_private_mapping_refuses_occupied_or_public_https(configuration, monkeypatch):
    """P2.5: a private phone link may never replace an existing listener or accept public Serve."""
    target = None
    name = AUTHORITY + ":443"

    def serve_status(*args):
        if configuration == "occupied":
            return {"Foreground": {"other": {"TCP": {"443": {"HTTPS": True}}}}}
        if configuration == "public before start":
            return {"AllowFunnel": {name: True}}
        if target:
            return {
                "Foreground": {
                    "pending web": {"Web": {name: None}},
                    "pending tcp": {
                        "Web": {name: {"Handlers": {"/": {"Proxy": target}}}},
                        "TCP": None,
                    },
                    "ours": {
                        "TCP": {"443": {"HTTPS": True}},
                        "AllowFunnel": {name: True},
                        "Web": {name: {"Handlers": {"/": {"Proxy": target}}}},
                    },
                }
            }
        return {}

    async def start(*args, **kwargs):
        nonlocal target
        assert configuration == "public on mapping", "existing configuration was replaced"
        target = args[-1]
        output = asyncio.StreamReader()
        output.feed_eof()
        return SimpleNamespace(returncode=None, stdin=io.BytesIO(), stdout=output, wait=AsyncMock())

    status = json.loads((FIXTURE / "status.json").read_text())
    monkeypatch.setattr(
        phone,
        "Tailnet",
        lambda: SimpleNamespace(status=lambda: status, read=serve_status, cli="fixture"),
    )
    monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
    dial = AsyncMock(side_effect=AssertionError("unsafe mapping reached HTTPS probe"))
    reason = "private HTTPS" if configuration == "public on mapping" else "443 is already in use"
    with pytest.raises(OnboardingError, match=reason):
        async with private_mapping(1, dial):
            pytest.fail("unsafe mapping offered")
    dial.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_session_clears_previous_proof(tmp_path, monkeypatch):
    """P2.5: a failed mapping must clear a previous verifier even after daemon startup."""
    service = PhoneService(tmp_path, 1)
    service.verifier.touch()
    service.origin.touch()

    def unavailable():
        raise OnboardingError("fixture unavailable")

    monkeypatch.setattr(phone, "Tailnet", unavailable)
    session = asyncio.create_task(service.run({"revision": "fixture"}))
    try:
        async with asyncio.timeout(2):
            while not service.state.exists() or json.loads(service.state.read_text())[1] is None:
                await asyncio.sleep(0.01)
        assert not service.verifier.exists() and not service.origin.exists()
    finally:
        session.cancel()
        await asyncio.gather(session, return_exceptions=True)


@pytest.mark.asyncio
async def test_damaged_approval_closes_entry_and_watcher_recovers(tmp_path, monkeypatch):
    """P2.5: a damaged owner choice must clear live admission and allow later repair."""
    service = PhoneService(tmp_path, 1)
    config = SimpleNamespace(home=tmp_path)

    async def active(choice):
        service.verifier.touch()
        service.origin.touch()
        await asyncio.Event().wait()

    monkeypatch.setattr(service, "run", active)
    await service.start()
    try:
        for damaged in ("{", "null", "[]"):
            service.choice.write_text(
                json.dumps({"revision": "fixture", "id": "one", "name": "phone"})
            )
            async with asyncio.timeout(2):
                while not service.verifier.exists():
                    await asyncio.sleep(0.01)
                service.choice.write_text(damaged)
                while service.verifier.exists():
                    await asyncio.sleep(0.01)
            state = io.StringIO()
            phone_osimos(config, state)
            assert "damaged" in state.getvalue()
            assert "osimos phone off" in state.getvalue() and "osimos phone on" in state.getvalue()
            assert not service.origin.exists() and not service.task.done()
            await asyncio.to_thread(phone_osimos, config, state, "off")
            assert not service.choice.exists()
    finally:
        await service.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["missing", "signed out", "no HTTPS"])
async def test_unavailable_private_network_opens_nothing(tmp_path, monkeypatch, failure):
    """P2.5: a setup error must not leave an old device credential active."""
    status = json.loads((FIXTURE / "status.json").read_text())
    monkeypatch.setenv("PHONE_FIXTURE", str(tmp_path))
    monkeypatch.setattr(
        shutil, "which", lambda _: None if failure == "missing" else str(FIXTURE / "tailscale")
    )
    monkeypatch.setattr(Path, "is_file", lambda _: False)
    if failure == "signed out":
        status["BackendState"] = "NeedsLogin"
    if failure == "no HTTPS":
        status["CertDomains"] = []
    (tmp_path / "status.json").write_text(json.dumps(status))
    for name in ("private-origin", "private-device-proof.sha256"):
        (tmp_path / name).touch()
    service = PhoneService(tmp_path, 1)
    service.choice.write_text(
        json.dumps({"revision": "saved", "id": "node-phone", "name": "phone"})
    )
    await service.start()
    try:
        async with asyncio.timeout(10):
            while not service.state.exists() or json.loads(service.state.read_text())[1] is None:
                await asyncio.sleep(0.025)
        state = io.StringIO()
        phone_osimos(SimpleNamespace(home=tmp_path), state)
        assert {"missing": "Install", "signed out": "sign in", "no HTTPS": "HTTPS"}[
            failure
        ] in state.getvalue()
        assert not list(tmp_path.glob("private-*"))
        assert not (tmp_path / "mapping.json").exists()
        with pytest.raises(
            OnboardingError,
            match={"missing": "Install", "signed out": "sign in", "no HTTPS": "HTTPS"}[failure],
        ):
            await asyncio.to_thread(
                phone_osimos, SimpleNamespace(home=tmp_path), io.StringIO(), "on"
            )
        assert json.loads(service.choice.read_text())["id"] == "node-phone"
        for action, message in (("revoke", "Phone shut out."), ("off", "Phone link off.")):
            output = io.StringIO()
            await asyncio.to_thread(phone_osimos, SimpleNamespace(home=tmp_path), output, action)
            assert output.getvalue().strip() == message
            assert not list(tmp_path.glob("private-*"))
            if service.choice.exists():
                assert "id" not in json.loads(service.choice.read_text())
        assert not service.choice.exists()
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_one_phone_all_transports_revoke_and_off(tmp_path, monkeypatch, caplog):
    """P2.5: only the approved device may use a browser route or hold its socket."""
    project = tmp_path / "project"
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    monkeypatch.chdir(project)
    shutil.copy(FIXTURE / "status.json", tmp_path)
    monkeypatch.setenv("PHONE_FIXTURE", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda _: str(FIXTURE / "tailscale"))
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(tmp_path / "fixture.key"),
            "-out",
            str(tmp_path / "fixture.crt"),
            "-days",
            "1",
            "-subj",
            f"/CN={AUTHORITY}",
        ],
        check=True,
        capture_output=True,
    )
    outputs = io.StringIO()
    observed = []

    async def app(scope, receive, send):
        if scope["type"] == "websocket":
            ws = WebSocket(scope, receive, send)
            await ws.accept()
            event = await ws.receive()
            if event.get("text") == "echo":
                await ws.send_text("echo")
                await ws.send_bytes(await ws.receive_bytes())
                await ws.close(1013, "snapshot resync required")
        else:
            await PlainTextResponse("stage")(scope, receive, send)

    protected = PrivateEntry(app, tmp_path)

    async def daemon(scope, receive, send):
        headers = Headers(scope=scope)
        if headers.get("host") == AUTHORITY:
            proof = headers.getlist("x-osimos-device-proof")
            assert len(proof) == 1
            assert not any(
                h.startswith(("x-forwarded-", "tailscale-")) or h == "forwarded" for h in headers
            )
            observed.append(proof[0])
        await protected(scope, receive, send)

    async def until(predicate):
        async with asyncio.timeout(10):
            while not predicate():
                await asyncio.sleep(0.025)

    async def fixture_tls(authority):
        name, _, public_port = authority.partition(":")
        file = f"fixture-{public_port}.json" if public_port else "fixture.json"
        port = json.loads((tmp_path / file).read_text())["phone"]
        return await asyncio.open_connection(
            "127.0.0.1",
            port,
            ssl=ssl.create_default_context(cafile=tmp_path / "fixture.crt"),
            server_hostname=name,
        )

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(daemon, lifespan="off", proxy_headers=False, access_log=False)
        )
        runner = asyncio.create_task(server.serve(sockets=[listener]))
        service = PhoneService(tmp_path, port, fixture_tls)

        async def command(action):
            await asyncio.to_thread(
                phone_osimos, SimpleNamespace(home=tmp_path), outputs, action, io.StringIO("1\n")
            )

        await service.start()
        try:
            await command("on")
            assert "Approved phone." in outputs.getvalue()
            again = io.StringIO()
            phone_osimos(SimpleNamespace(home=tmp_path), again, "on", io.StringIO())
            assert "osimos phone revoke, then osimos phone on" in again.getvalue()
            first_digest = service.verifier.read_bytes()
            assert service.choice.stat().st_mode & 0o777 == 0o600
            await service.stop()
            assert not service.origin.exists() and not (tmp_path / "mapping.json").exists()
            await service.start()
            await until(service.verifier.exists)
            assert service.verifier.read_bytes() != first_digest
            info = json.loads((tmp_path / "fixture.json").read_text())
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls.check_hostname = False
            tls.verify_mode = ssl.CERT_NONE

            def ws(device):
                return connect(
                    "wss://" + AUTHORITY + "/ws",
                    host="127.0.0.1",
                    port=info[device],
                    ssl=tls,
                    proxy=None,
                    origin="https://" + AUTHORITY,
                )

            async with httpx.AsyncClient(verify=tls, trust_env=False) as client:

                async def visit(device, path):
                    return await client.get(
                        f"https://127.0.0.1:{info[device]}{path}",
                        headers={
                            "Host": AUTHORITY,
                            "X-Osimos-Device-Proof": "untrusted",
                            "Forwarded": "untrusted",
                        },
                    )

                for path in ("/", "/private-rack.html", "/v1/threads", "/assets/index.js"):
                    allowed = await visit("phone", path)
                    assert (allowed.status_code, allowed.text) == (200, "stage")
                    assert (await visit("tablet", path)).status_code == 403
                with pytest.raises(InvalidStatus) as rejected:
                    async with ws("tablet"):
                        pytest.fail("second device upgraded")
                assert rejected.value.response.status_code == 403
                # A local browser may supply the identity fields, but its Host names loopback.
                local_page = await client.get(
                    f"http://127.0.0.1:{info['backend']}/",
                    headers={
                        "X-Forwarded-Host": AUTHORITY,
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-For": "100.64.0.1",
                        "Tailscale-User-Login": "owner@example.test",
                    },
                )
                assert local_page.status_code == 403
                token = observed[0]
                async with ws("phone") as echo:
                    await echo.send("echo")
                    assert await asyncio.wait_for(echo.recv(), 2) == "echo"
                    await echo.send(b"binary")
                    assert await asyncio.wait_for(echo.recv(), 2) == b"binary"
                    await asyncio.wait_for(echo.wait_closed(), 2)
                    assert (echo.close_code, echo.close_reason) == (
                        1013,
                        "snapshot resync required",
                    )
                assert len(token) >= 43 and set(observed) == {token}
                assert token not in str(allowed.headers) + allowed.text + outputs.getvalue()
                digest = tmp_path / "private-device-proof.sha256"
                assert digest.read_text().strip() == hashlib.sha256(token.encode()).hexdigest()
                assert (tmp_path / "private-origin").read_text().strip() == "https://" + AUTHORITY
                assert set(project.iterdir()) == {project / ".git"}
                assert all(
                    (tmp_path / p).stat().st_mode & 0o777 == 0o600
                    for p in ("private-origin", digest.name)
                )
                get_addresses = Tailnet.addresses
                original_digest = digest.read_bytes()
                replies = 0

                def slow(network, device):
                    nonlocal replies
                    time.sleep(0.5)
                    addresses = get_addresses(network, device)
                    replies += 1
                    return addresses

                with monkeypatch.context() as patch:
                    patch.setattr(Tailnet, "addresses", slow)
                    async with ws("phone") as live:
                        await until(lambda: replies >= 4)
                        assert (await visit("phone", "/")).status_code == 200
                        assert digest.read_bytes() == original_digest
                        assert live.close_code is None
                        status_path = tmp_path / "status.json"
                        saved_status = status_path.read_text()
                        status_path.write_text(json.dumps({**json.loads(saved_status), "Peer": {}}))
                        async with asyncio.timeout(5):
                            await live.wait_closed()
                            assert live.close_code == 1008
                            assert not digest.exists()
                            assert (await visit("phone", "/")).status_code == 403
                        status_path.write_text(saved_status)
                await until(digest.exists)

                # A stopped reply must also close the existing socket without waiting
                # for the status process to finish.
                reading, release = threading.Event(), threading.Event()

                def stalled(network, device):
                    reading.set()
                    release.wait(10)
                    return get_addresses(network, device)

                async with ws("phone") as live:
                    with monkeypatch.context() as patch:
                        patch.setattr(Tailnet, "addresses", stalled)
                        assert await asyncio.to_thread(reading.wait, 2)
                        try:
                            async with asyncio.timeout(5):
                                await live.wait_closed()
                                assert live.close_code == 1008
                                assert not digest.exists()
                                assert (await visit("phone", "/")).status_code == 403
                        finally:
                            release.set()
                await until(digest.exists)
                async with ws("phone") as live:
                    await command("revoke")
                    with pytest.raises(ConnectionClosed):
                        await asyncio.wait_for(live.recv(), 5)
                await service.stop()
                await service.start()
                assert not list(tmp_path.glob("mapping*.json"))
                assert not service.choice.exists()
                assert not digest.exists()
                await command("on")
                info = json.loads((tmp_path / "fixture.json").read_text())
                async with ws("phone") as live:
                    await command("off")
                    with pytest.raises(ConnectionClosed):
                        await asyncio.wait_for(live.recv(), 5)
                assert not service.choice.exists() and not service.state.exists()
                assert (await client.get(f"http://127.0.0.1:{port}/")).status_code == 200
            assert not list(tmp_path.glob("private-*")) and not (tmp_path / "mapping.json").exists()
            assert token not in outputs.getvalue() + caplog.text
            assert set(project.iterdir()) == {project / ".git"}
        finally:
            await service.stop()
            server.should_exit = True
            await runner


@pytest.mark.parametrize("value", ["", "{}", "[]", '"state"', '["r", true, 12]'])
def test_damaged_runtime_state_recovers_without_losing_approval(tmp_path, monkeypatch, value):
    """P2.5: the disposable status record must not prevent the owner reading the switch."""
    (tmp_path / "phone-device.json").write_text(
        json.dumps({"revision": "r", "id": "one", "name": "phone"})
    )
    (tmp_path / "phone-state.json").write_text(value)
    monkeypatch.setattr(phone, "_running", lambda _: True)
    out = io.StringIO()
    phone_osimos(SimpleNamespace(home=tmp_path), out)
    assert "Approved phone" in out.getvalue() and "closed" in out.getvalue()


@pytest.mark.parametrize("change", [{"id": 3}, {"address": 4}, {"name": []}, {"revision": [1]}])
def test_wrong_approval_types_are_reported_as_damage(tmp_path, change):
    """P2.5: an invalid device selection cannot become an approval."""
    (tmp_path / "phone-device.json").write_text(
        json.dumps({"revision": "r", "id": "one", "name": "phone", **change})
    )
    out = io.StringIO()
    phone_osimos(SimpleNamespace(home=tmp_path), out)
    assert "damaged" in out.getvalue()


@pytest.mark.asyncio
async def test_https_probe_retries_transient_startup():
    """P2.5: a first connection refusal can precede a valid certificate and mapping."""
    front = PhoneFront(AUTHORITY, 1)
    writer = AsyncMock()
    reader = AsyncMock()
    reader.readline.return_value = b"HTTP/1.1 403 Forbidden\r\n"
    attempts = 0

    async def dial(_):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionRefusedError
        front.startup_check = None
        return reader, SimpleNamespace(write=lambda _: None, drain=writer.drain, close=lambda: None)

    await phone.check_private_https(front, dial)
    assert attempts == 2


def test_directory_in_place_of_approval_is_closed(tmp_path):
    """P2.5: an unreadable approval never acts as a saved phone."""
    (tmp_path / "phone-device.json").mkdir()
    state = io.StringIO()
    phone_osimos(SimpleNamespace(home=tmp_path), state)
    assert "damaged" in state.getvalue()


@pytest.mark.asyncio
async def test_consent_is_reported_while_the_foreground_command_waits(tmp_path, monkeypatch):
    """P2.5: the Mac owner must receive the consent request before the waiting Serve exits."""
    shutil.copy(FIXTURE / "status.json", tmp_path)
    exe = tmp_path / "stand-in"
    exe.write_text(
        "#!/bin/sh\n"
        'case "$1 $2" in\n'
        '"status --json") cat "$PHONE_FIXTURE/status.json";;\n'
        '"serve status") echo null;;\n'
        '"serve --https=443") echo "visit https://login.tailscale.com/f/serve-fixture" >&2; '
        "exec /bin/sleep 20;;\n"
        "esac\n"
    )
    exe.chmod(0o700)
    monkeypatch.setenv("PHONE_FIXTURE", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda _: str(exe))
    service = PhoneService(tmp_path, 1)
    service.choice.write_text(json.dumps({"revision": "r", "id": "one", "name": "phone"}))
    await service.start()
    try:
        async with asyncio.timeout(4):
            while (
                not service.state.exists()
                or "https://login.tailscale.com/f/serve-fixture" not in service.state.read_text()
            ):
                await asyncio.sleep(0.02)
        assert not service.verifier.exists()
        with pytest.raises(OnboardingError, match="consent page"):
            await asyncio.to_thread(
                phone_osimos, SimpleNamespace(home=tmp_path), io.StringIO(), "on"
            )
    finally:
        await service.stop()


@pytest.mark.parametrize(
    "record,path",
    [
        ({"TCP": None}, ("TCP", "443", "HTTPS")),
        ({"Web": {"studio:443": None}}, ("Web", "studio:443", "Handlers", "/", "Proxy")),
        ({"Self": {"DNSName": None}}, ("Self", "DNSName")),
    ],
)
def test_incomplete_serve_status_has_no_usable_endpoint(record, path):
    """P2.5: a nullable Serve status must neither admit nor interrupt setup."""
    assert phone._field(record, *path) is None


@pytest.mark.asyncio
async def test_late_first_device_sample_waits_for_a_fresh_one(tmp_path, monkeypatch):
    """P2.5: initial device latency must neither authenticate from stale data nor fail approval."""
    service = PhoneService(tmp_path, 1)
    choice = {"revision": "saved", "id": "one", "name": "phone"}
    service.choice.write_text(json.dumps(choice))
    front = PhoneFront(AUTHORITY, 1)
    states = []
    sample = phone._save

    def observe(path, state):
        states.append(state[1])
        sample(path, state)

    monkeypatch.setattr(phone, "_save", observe)
    monkeypatch.setattr(phone, "_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(phone, "_REPLY_WINDOW", 0.1)
    replies = 0

    def addresses(_):
        nonlocal replies
        replies += 1
        if replies == 1:
            time.sleep(0.15)
        return {"192.0.2.1"}

    session = asyncio.create_task(
        service.admit(
            choice, front, SimpleNamespace(addresses=addresses), SimpleNamespace(returncode=None)
        )
    )
    try:
        async with asyncio.timeout(2):
            while not service.verifier.exists():
                await asyncio.sleep(0.01)
        assert states[:2] == [None, True]
    finally:
        session.cancel()
        await asyncio.gather(session, return_exceptions=True)
