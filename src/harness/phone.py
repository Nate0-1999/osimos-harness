"""The daemon-owned private phone link (SD-133, SD-136)."""

import asyncio
import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import select
import shutil
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

import uvicorn

from harness.onboarding import OnboardingError, _atomic_write_config
from harness.phone_front import FRAME_PORT, PhoneFront

_DNS = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]+")
_POLL_INTERVAL = 0.85
_REPLY_WINDOW = 2.5
_DAMAGED = object()
_REPAIR = (
    "Phone entry closed. phone-device.json is damaged. Run osimos phone off, then osimos phone on."
)


class Tailnet:
    def __init__(self):
        self.cli = shutil.which("tailscale")
        if not self.cli:
            app_cli = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
            if app_cli.is_file():
                self.cli = str(app_cli)
            else:
                raise OnboardingError("Install the Tailscale Mac app and sign in on this Mac.")

    def read(self, *args):
        try:
            result = subprocess.run(
                [self.cli, *args, "--json"],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=5,
                check=True,
            )
            data = json.loads(result.stdout)
            if data is None and args == ("serve", "status"):
                return {}
            if isinstance(data, dict):
                return data
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        raise OnboardingError("Open Tailscale on this Mac, sign in and connect, then try again.")

    def status(self):
        status = self.read("status")
        if status.get("BackendState") != "Running":
            raise OnboardingError(
                "Open Tailscale on this Mac, sign in and connect, then try again."
            )
        return status

    def addresses(self, device):
        for peer in owner_devices(self.status()):
            if peer["ID"] == device:
                return set(peer.get("TailscaleIPs") or [])
        return set()


def owner_devices(status):
    owner = (status.get("Self") or {}).get("UserID")
    return [
        p
        for p in (status.get("Peer") or {}).values()
        if owner
        and p.get("UserID") == owner
        and p.get("ID")
        and not p.get("Expired")
        and not p.get("Tags")
        and p.get("TailscaleIPs")
        and _DNS.fullmatch((p.get("DNSName") or "").rstrip(".").lower())
    ]


def _write_private(path, text):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        out.write(text + "\n")


async def open_https(authority):
    hostname, _, port = authority.partition(":")
    return await asyncio.open_connection(
        hostname, int(port or 443), ssl=ssl.create_default_context()
    )


async def check_private_https(front, dial):
    # The named certificate and a fresh challenge confirm the private route to this front.
    try:
        async with asyncio.timeout(90):
            while True:
                front.startup_check = secrets.token_hex(16)
                try:
                    reader, writer = await dial(front.authority)
                    try:
                        probe = (
                            f"GET / HTTP/1.1\r\nHost: {front.authority}\r\n"
                            f"X-Osimos-Phone-Check: {front.startup_check}\r\n"
                            "Connection: close\r\n\r\n"
                        )
                        writer.write(probe.encode("ascii"))
                        await writer.drain()
                        status = (await reader.readline()).split()
                        if status[1:2] == [b"403"] and front.startup_check is None:
                            return
                    finally:
                        writer.close()
                except OSError:
                    pass
                await asyncio.sleep(0.25)
    except TimeoutError:
        pass
    raise OnboardingError(
        "Osimos could not verify private HTTPS from the Tailscale Mac app. "
        "Check that the app is connected and HTTPS is enabled, then try again."
    )


def _field(record, *keys):
    for key in keys:
        if record is None:
            return None
        if not isinstance(record, dict):
            raise OnboardingError("Tailscale returned an unreadable Serve configuration.")
        record = record.get(key)
    return record


async def _serve_consent(stream, inform):
    message = None
    async for line in stream:
        link = re.search(
            rb"(?:^|\s)(https://login\.tailscale\.com/[A-Za-z0-9./_?=%&+~-]+)(?=\s|$)", line
        )
        if link:
            message = "Open this Tailscale consent page on the Mac: " + link[1].decode(
                "ascii", "replace"
            )
            if inform:
                inform(message)
    return message


@contextlib.asynccontextmanager
async def private_mapping(daemon_port, dial, inform=None, *, https_port=443, t3=None):
    tailnet = Tailnet()
    status = await asyncio.to_thread(tailnet.status)
    authority = (_field(status, "Self", "DNSName") or "").rstrip(".").lower()
    if not _DNS.fullmatch(authority):
        raise OnboardingError("In Tailscale DNS settings, enable MagicDNS and HTTPS certificates.")
    mapping = f"{authority}:{https_port}"
    configs = await asyncio.to_thread(tailnet.read, "serve", "status")
    for cfg in [configs, *(configs.get("Foreground") or {}).values()]:
        if str(https_port) in (_field(cfg, "TCP") or {}) or _field(cfg, "AllowFunnel", mapping):
            raise OnboardingError(
                f"Tailscale port {https_port} is already in use. Free it on this Mac first."
            )
    frame = https_port == FRAME_PORT
    front = PhoneFront(
        mapping if frame else authority,
        daemon_port,
        frame_parent="https://" + authority if frame else None,
        t3=t3,
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        backend = "http://127.0.0.1:" + str(listener.getsockname()[1])
        server = uvicorn.Server(
            uvicorn.Config(
                front,
                proxy_headers=False,
                lifespan="off",
                interface="asgi3",
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=2,
            )
        )
        server.capture_signals = contextlib.nullcontext  # The outer daemon owns OS signals.
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        child = None
        consent = None
        waiting = asyncio.Event()

        def report_consent(message):
            waiting.set()
            if inform:
                inform(message)

        remedy = (
            "Tailscale could not open private HTTPS. Check Serve permission and access on this Mac."
        )
        try:
            child = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "harness.phone",
                tailnet.cli,
                str(https_port),
                backend,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            consent = asyncio.create_task(_serve_consent(child.stdout, report_consent))
            # Read the configuration. CLI announcements vary between releases.
            async with asyncio.timeout(12) as startup:
                while child.returncode is None:
                    if waiting.is_set():
                        startup.reschedule(
                            None
                        )  # Keep the pending Serve session alive for the owner.
                    cfg = await asyncio.to_thread(tailnet.read, "serve", "status")
                    owned = [
                        c
                        for c in (cfg.get("Foreground") or {}).values()
                        if _field(c, "Web", mapping, "Handlers", "/", "Proxy") == backend
                        and _field(c, "TCP", str(https_port), "HTTPS")
                    ]
                    if len(owned) == 1:
                        break
                    await asyncio.sleep(0.1)
                else:
                    raise OnboardingError(await consent or remedy)
            if any(
                _field(c, "AllowFunnel", mapping)
                for c in [cfg, *(cfg.get("Foreground") or {}).values()]
            ):
                raise OnboardingError("Tailscale did not confirm a private HTTPS address.")
            if authority not in {
                name.lower().rstrip(".") for name in status.get("CertDomains") or []
            }:
                refreshed = await asyncio.to_thread(tailnet.status)
                if authority not in {
                    name.lower().rstrip(".") for name in refreshed.get("CertDomains") or []
                }:
                    raise OnboardingError("In Tailscale DNS settings, enable HTTPS certificates.")
            await check_private_https(front, dial)
            yield front, tailnet, child
        except TimeoutError:
            raise OnboardingError(remedy) from None
        finally:
            front.revoke()
            if child:
                child.stdin.close()
                await child.wait()
            if consent:
                consent.cancel()
                await asyncio.gather(consent, return_exceptions=True)
            server.should_exit = True
            await serving


def _read(path):
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if (
        isinstance(state, list)
        and len(state) == 3
        and isinstance(state[0], str)
        and (state[1] is None or isinstance(state[1], bool))
        and isinstance(state[2], str)
    ):
        return state
    return None


def _save(path, value):
    _atomic_write_config(path, json.dumps(value) + "\n")


def _read_choice(path):
    try:
        choice = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return _DAMAGED
    if (
        not isinstance(choice, dict)
        or not isinstance(choice.get("revision"), str)
        or not choice["revision"]
    ):
        return _DAMAGED
    if any(
        choice.get(key) is not None and not isinstance(choice[key], str)
        for key in ("id", "name", "address")
    ):
        return _DAMAGED
    if choice.get("id") and not choice.get("name"):
        return _DAMAGED
    return choice


class PhoneService:
    """The packaged daemon watches the Mac owner's private approval file."""

    def __init__(self, home, port, dial=open_https, *, t3=None):
        self.home, self.port, self.dial = home, port, dial
        self.choice = home / "phone-device.json"
        self.state = home / "phone-state.json"
        self.origin = home / "private-origin"
        self.verifier = home / "private-device-proof.sha256"
        self.task = self.lock = None
        self.t3 = t3

    def clear(self):
        self.verifier.unlink(missing_ok=True)
        self.origin.unlink(missing_ok=True)
        self.state.unlink(missing_ok=True)

    async def start(self):
        if not self.home.is_dir():
            return
        lock = os.open(self.home, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(lock)
            return
        self.lock = lock
        self.clear()
        self.task = asyncio.create_task(self.watch())

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.release()
            self.task = None

    def release(self):
        if self.lock is not None:
            try:
                self.clear()
            finally:
                os.close(self.lock)
                self.lock = None

    async def watch(self):
        session = previous = None
        try:
            while True:
                choice = _read_choice(self.choice)
                if choice != previous:
                    if session:
                        session.cancel()
                        await asyncio.gather(session, return_exceptions=True)
                    self.clear()
                    session = (
                        asyncio.create_task(self.run(choice))
                        if choice and choice is not _DAMAGED
                        else None
                    )
                    previous = choice
                await asyncio.sleep(0.1)
        finally:
            if session:
                session.cancel()
                await asyncio.gather(session, return_exceptions=True)
            self.release()

    async def run(self, choice):
        def inform(message):
            _save(self.state, [choice["revision"], False, message])

        while True:
            if not self.state.exists():
                _save(self.state, [choice["revision"], None, "Starting private HTTPS."])
            try:
                async with (
                    private_mapping(self.port, self.dial, inform) as (front, tailnet, child),
                    private_mapping(
                        self.port, self.dial, inform, https_port=FRAME_PORT, t3=self.t3
                    ) as (frame, _, frame_child),
                ):
                    if frame.frame_parent != "https://" + front.authority:
                        raise OnboardingError("The Mac's Tailscale name changed during setup.")
                    await self.admit(choice, front, tailnet, child, frame, frame_child)
            except (OnboardingError, OSError, ValueError, subprocess.SubprocessError) as exc:
                self.clear()
                message = (
                    str(exc)
                    if isinstance(exc, OnboardingError)
                    else "Check Tailscale and try again."
                )
                _save(self.state, [choice["revision"], False, "Private entry closed. " + message])
            await asyncio.sleep(3)

    async def admit(self, choice, front, tailnet, child, frame=None, frame_child=None):
        device = choice.get("id")
        address = "https://" + front.authority
        expiry = None

        def expire():
            self.verifier.unlink(missing_ok=True)
            front.revoke()
            if frame:
                frame.revoke()

        try:
            while child.returncode is None and (
                frame_child is None or frame_child.returncode is None
            ):
                sampled = time.monotonic()
                addresses = await asyncio.to_thread(tailnet.addresses, device) if device else set()
                received = time.monotonic()
                next_poll = max(sampled + _POLL_INTERVAL, received)
                if _read_choice(self.choice) != choice:
                    return
                if expiry:
                    expiry.cancel()
                late = received - sampled > _REPLY_WINDOW
                if late:
                    addresses = set()
                if addresses != front.addresses:
                    expire()
                if addresses:
                    if not front.proof:
                        front.proof = secrets.token_urlsafe(32)
                        _write_private(
                            self.verifier, hashlib.sha256(front.proof.encode()).hexdigest()
                        )
                        if not self.origin.exists():
                            _write_private(self.origin, address)
                    front.addresses = addresses
                    # Allow a full reply window for the next poll. Even if this reply
                    # sampled before withdrawal, two reply windows bound its use.
                    front.valid_until = next_poll + _REPLY_WINDOW
                    if frame:
                        frame.proof = front.proof
                        frame.addresses = addresses.copy()
                        frame.valid_until = front.valid_until
                    expiry = asyncio.get_running_loop().call_later(
                        front.valid_until - time.monotonic(), expire
                    )
                    message = f"On. Approved {choice['name']} ({device}). Open {address}"
                elif device:
                    message = (
                        f"On, entry closed. Connect the phone to Tailscale. Address: {address}"
                    )
                else:
                    message = f"On. No phone approved. Address: {address}"
                if late:
                    message = "Private entry closed while waiting for a fresh device status."
                state = [
                    choice["revision"],
                    None if late else bool(addresses) or not device,
                    message,
                ]
                if _read(self.state) != state:
                    _save(self.state, state)
                await asyncio.sleep(max(0, next_poll - time.monotonic()))
            raise OnboardingError("The Tailscale link ended. Check that Tailscale is connected.")
        finally:
            if expiry:
                expiry.cancel()
            expire()


def _running(home):
    try:
        lock = os.open(home, os.O_RDONLY)
    except FileNotFoundError:
        raise OnboardingError("Osimos is not initialized. Run `osimos init` first.") from None
    try:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(lock)
    return False


def phone_osimos(config, stdout, action="status", stdin=None):
    home = config.home
    choice_path = home / "phone-device.json"
    choice = _read_choice(choice_path)
    state_path = home / "phone-state.json"
    running = _running(home)
    if choice is _DAMAGED:
        if action == "on":
            raise OnboardingError(_REPAIR)
        if action == "status":
            print(_REPAIR, file=stdout)
            return
        choice = None
    approved = choice and choice.get("id")
    live = running and (home / "private-device-proof.sha256").is_file()
    if action == "status" or (action == "on" and approved and live):
        state = _read(state_path)
        if not choice:
            message = "Phone link off."
        elif running and state and state[0] == choice["revision"]:
            message = state[2]
            if (
                choice.get("id")
                and state[1]
                and not (home / "private-device-proof.sha256").exists()
            ):
                message = "On, private entry closed while device status refreshes."
        else:
            message = (
                "On, private entry closed. Starting the link."
                if running
                else "On, private entry closed. Start Osimos."
            )
        if choice and choice.get("id") and choice["id"] not in message:
            message += f" Approved {choice['name']} ({choice['id']})."
        if choice and choice.get("address") and choice["address"] not in message:
            message += f" Configured address: {choice['address']}"
        if action == "on":
            message += " To change phones, run osimos phone revoke, then osimos phone on."
        print(message, file=stdout)
        return
    if action == "on" and approved:
        if not running:
            raise OnboardingError("Start Osimos on the Mac first.")
        state = _read(state_path)
        if state and state[0] == choice["revision"] and "https://login.tailscale.com/" in state[2]:
            raise OnboardingError(state[2])
    elif action == "on":
        if not running:
            raise OnboardingError("Start Osimos on the Mac first.")
        status = Tailnet().status()
        devices = owner_devices(status)
        if not devices:
            raise OnboardingError("Connect the phone to the Mac’s Tailscale account.")
        for number, peer in enumerate(devices, 1):
            print(f"{number}. {peer['DNSName'].rstrip('.')} ({peer['ID']})", file=stdout)
        print("Enter the number of the phone to approve:", file=stdout, flush=True)
        answer = (stdin or sys.stdin).readline().strip()
        if answer not in {str(i) for i in range(1, len(devices) + 1)}:
            raise OnboardingError("No phone approved.")
        peer = devices[int(answer) - 1]
        choice = {"id": peer["ID"], "name": peer["DNSName"].rstrip(".")}
        authority = (_field(status, "Self", "DNSName") or "").rstrip(".").lower()
        if _DNS.fullmatch(authority):
            choice["address"] = "https://" + authority
    else:
        choice = None
    if choice is None:
        try:
            choice_path.unlink(missing_ok=True)
        except OSError as exc:
            raise OnboardingError(
                "Move the damaged phone-device.json aside, then run osimos phone off."
            ) from exc
    else:
        choice["revision"] = secrets.token_hex(8)
        _save(choice_path, choice)
    if action in {"off", "revoke"}:
        (home / "private-device-proof.sha256").unlink(missing_ok=True)
    if not running:
        for name in ("private-origin", "private-device-proof.sha256", "phone-state.json"):
            (home / name).unlink(missing_ok=True)
    else:
        deadline = time.monotonic() + 125
        while _running(home) and time.monotonic() < deadline:
            if _read_choice(choice_path) != choice:
                raise OnboardingError("Another phone command changed the switch.")
            state = _read(state_path)
            if not choice and not state and not (home / "private-origin").exists():
                break
            if choice and state and state[0] == choice["revision"]:
                if action == "revoke":
                    break  # The previous session has ended, even if Serve cannot restart.
                if state[1] is not None:
                    if not state[1]:
                        raise OnboardingError(state[2])
                    print(state[2], file=stdout)
                    return
            time.sleep(0.05)
        else:
            raise OnboardingError("Check the phone switch with osimos phone status.")
    print("Phone shut out." if action == "revoke" else "Phone link off.", file=stdout)


if __name__ == "__main__":
    # A pipe closes even if the daemon is killed. Its foreground Serve child must
    # then exit too, so an abandoned mapping cannot survive on a reused port.
    with subprocess.Popen(
        [sys.argv[1], "serve", "--https=" + sys.argv[2], sys.argv[3]], stdin=subprocess.DEVNULL
    ) as serve:
        while serve.poll() is None:
            if select.select([sys.stdin], [], [], 0.25)[0]:
                serve.terminate()
                try:
                    serve.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    serve.kill()
                break
