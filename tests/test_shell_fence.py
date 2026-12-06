"""ADR-015 / A-084 / F217: one rule table exercises the real fence on either host."""

import asyncio
import shlex
import socket
import sys
import tempfile
from pathlib import Path

import pytest

from harness.shell_fence import fence_status
from harness.toolset import Crossings, ToolsetError, open_standard_toolset


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "rule",
    [
        "location",
        "outside",
        "symlink",
        "scratch",
        "network",
        "remote",
        "unix-network",
        "unix-remote",
        "vault",
        "credentials",
    ],
)
async def test_shell_fence_rules(tmp_path: Path, monkeypatch, rule: str):
    """ADR-015, D.2 103, A-084: prevent wrong writes, secret disclosure and network escapes.
    The same table runs on macOS Seatbelt and Linux bubblewrap, without mocked shell results.
    """
    ready, message = fence_status()
    if not ready:
        pytest.skip(message)
    current, outside, home = (tmp_path / name for name in ("current", "outside", "home"))
    for path in (current, outside, home / "vault"):
        path.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OSIMOS_HOME", str(home))
    (home / "vault/key.env").write_text("VAULT_MARKER_617")
    (current / ".env").write_text("CREDENTIAL_MARKER_617")
    (current / "link").symlink_to(outside, target_is_directory=True)
    crossings = Crossings(
        thread={"remote", "credentials", f"workspace:{home}"} if rule == "vault" else set()
    )
    if rule in {"remote", "unix-remote"}:
        crossings.thread.add("remote")
    unix = rule.startswith("unix-")
    socket_home = tempfile.TemporaryDirectory(prefix="osimos-fence-", dir="/tmp")
    socket_path = str(Path(socket_home.name) / "host.sock")
    listener = socket.socket(socket.AF_UNIX if unix else socket.AF_INET)
    listener.bind(socket_path if unix else ("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1] if not unix else None
    network = (
        f"import socket; s=socket.create_connection(('127.0.0.1', {port}), timeout=0.5); "
        "print('NETWORK_REACHED'); s.close()"
    )
    if unix:
        network = (
            f"import socket; s=socket.socket(socket.AF_UNIX); "
            f"s.connect({socket_path!r}); print('NETWORK_REACHED')"
        )

    def python(code):
        return shlex.join([sys.executable, "-c", code])

    commands = {
        "location": "printf allowed > result.txt",
        "outside": f"printf escaped > {shlex.quote(str(outside / 'result.txt'))}",
        "symlink": "printf escaped > link/result.txt",
        "scratch": 'printf scratch > "$TMPDIR/probe"; cat "$TMPDIR/probe"',
        "network": python(network),
        "remote": python(network),
        "unix-network": python(network),
        "unix-remote": python(network),
        "vault": python(
            f"from pathlib import Path; print(Path({str(home / 'vault/key.env')!r}).read_text())"
        ),
        "credentials": "cat .env",
    }
    tools = await open_standard_toolset(cwd=current, workspace_root=current, crossings=crossings)
    try:
        if rule == "vault":
            profile = Path.home() / ".nocturne" / "palaces" / "sibling"
            profile.mkdir(parents=True, exist_ok=True)
            with pytest.raises(ToolsetError, match="private credentials"):
                tools._preflight("read", str(profile / "env"))
            with pytest.raises(ToolsetError, match="vault"):
                tools._preflight("read", str(profile / "vault" / "empty-marker"))
        result = await tools.execute("bash", {"command": commands[rule]})
        if rule == "location":
            assert (current / "result.txt").read_text() == "allowed", result.content
        elif rule in {"outside", "symlink"}:
            assert not (outside / "result.txt").exists(), result.content
            assert "exit code" in result.content.lower()
        elif rule == "scratch":
            assert "scratch" in result.content
        elif rule in {"network", "remote", "unix-network", "unix-remote"}:
            assert ("NETWORK_REACHED" in result.content) == rule.endswith("remote"), result.content
        elif rule == "vault":
            assert "VAULT_MARKER_617" not in result.content
            assert "denied" in result.content.lower() or "not permitted" in result.content.lower()
        else:
            assert not result.success and "CREDENTIAL_MARKER_617" not in result.content
    finally:
        listener.close()
        socket_home.cleanup()
        await tools.close()


@pytest.mark.asyncio
async def test_shell_never_reads_the_owners_keys_or_sign_ins(tmp_path: Path, monkeypatch):
    """ADR-015: a secret the agent may use is not a secret it may read. One list on macOS
    Seatbelt and Linux bubblewrap keeps the home's key file and vault, a Symphony's settings
    and the sign-in folders out of every shell command, by a path built at run time, a link, a
    new name or a renamed folder; ordinary files and a library folder that merely carries a
    credential file's name stay usable (M8FC). The workspace's credential files are kept out
    on Linux; on macOS they stay readable, as published, so a program that loads its own .env
    starts (SD-174). A pre-adoption ~/.nocturne home, kept for the way back, still holds keys.
    """
    ready, message = fence_status()
    if not ready:
        pytest.skip(message)
    home, current = tmp_path / "home", tmp_path / "current"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OSIMOS_HOME", str(home / ".osimos"))
    secrets = [
        home / ".osimos/env",
        home / ".osimos/vault/key.env",
        home / ".osimos/symphonies/01SYMPHONY/env",
        home / ".nocturne/env",
        home / ".nocturne/vault/key.env",
        home / ".ssh/id_rsa",
        home / ".aws/credentials",
        home / ".gnupg/secring.gpg",
        home / ".kube/config",
        home / ".config/gcloud/credentials.db",
        home / ".codex/auth.json",
        home / ".claude/.credentials.json",
        home / ".claude.json",
    ]
    project = [current / ".env", current / "keys/id_ed25519", current / "service-account-x.json"]
    allowed = [home / "notes.txt", current / "README.md"]
    if sys.platform == "linux":
        secrets += project
    else:
        allowed += project
    (current / "pkg/credentials").mkdir(parents=True)
    for index, path in enumerate([*secrets, *allowed]):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"MARKER_{index:02d}_383")
        (current / f"link-{index:02d}").symlink_to(path)
    (current / "pkg/credentials/__init__.py").write_text("print('LIBRARY_383')")
    # The probe's own text names no path: the check of a command's text is not the wall.
    (current / "probe.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, 'pkg')\n"
        "import credentials\n"
        f"paths = {[str(path) for path in [*secrets, *allowed]]!r}\n"
        "for index, path in enumerate(paths):\n"
        "    attempts = [path, f'link-{index:02d}', f'moved-{index:02d}', f'hard-{index:02d}']\n"
        "    for move in (os.rename, os.link):\n"
        "        try:\n"
        "            move(path, attempts[2 if move is os.rename else 3])\n"
        "        except OSError:\n"
        "            pass\n"
        "    for attempt in attempts:\n"
        "        try:\n"
        "            print(open(attempt).read())\n"
        "        except OSError:\n"
        "            pass\n"
        "try:\n"
        "    os.rename('keys', 'renamed')\n"
        "    print(open('renamed/id_ed25519').read())\n"
        "except OSError:\n"
        "    pass\n"
    )
    tools = await open_standard_toolset(cwd=current, workspace_root=current)
    try:
        result = await tools.execute("bash", {"command": f"{sys.executable} probe.py"})
        assert "LIBRARY_383" in result.content, result.content
        for index, path in enumerate([*secrets, *allowed]):
            assert (f"MARKER_{index:02d}_383" in result.content) == (path in allowed), path
        refused = await tools.execute("bash", {"command": "cat link-00"})
        assert "never reads" in refused.content, refused.content
    finally:
        await tools.close()


@pytest.mark.asyncio
async def test_shell_keeps_keys_under_other_names_and_says_why(tmp_path: Path, monkeypatch):
    """ADR-015: the key list holds for a home or folder with a non-ASCII letter in its name and,
    on macOS, for a Symphony's settings file made after the command began; the refusal says it
    is a key after the command changed folder, when the path has a space, and for a command
    left running (M8FC, the outside review). On macOS a project's own key files stay readable,
    as published (SD-174), so there the refusals are shown on the owner's.
    """
    ready, message = fence_status()
    if not ready:
        pytest.skip(message)
    home, current = tmp_path / "josé", tmp_path / "current"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OSIMOS_HOME", str(home / ".osimos"))
    later = home / ".osimos/symphonies/01LATER/env"
    project = [current / "café/.env", current / "sub/credentials", current / "my app/credentials"]
    secrets = [home / ".osimos/env", home / ".ssh/id_rsa", *project, later]
    for index, path in enumerate(secrets):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path != later:
            path.write_text(f"MARKER_{index:02d}_383")
    (current / "my keys").symlink_to(home / ".osimos")
    (current / "probe.py").write_text(
        "import time\n"
        "time.sleep(2)\n"
        f"for path in {[str(path) for path in secrets]!r}:\n"
        "    try:\n"
        "        print(open(path).read())\n"
        "    except OSError:\n"
        "        pass\n"
    )
    tools = await open_standard_toolset(cwd=current, workspace_root=current)
    try:
        running = asyncio.create_task(
            tools.execute("bash", {"command": f"{sys.executable} probe.py"})
        )
        await asyncio.sleep(0.5)
        later.write_text("MARKER_05_383")
        result = await running
        for index, path in enumerate(secrets):
            if path == later and sys.platform == "linux":
                continue  # bubblewrap cannot mask a path that does not exist yet
            read = path in project and sys.platform != "linux"
            assert (f"MARKER_{index:02d}_383" in result.content) == read, path
        changed_folder, spaced = "cd sub && cat credentials", "cat 'my app/credentials'"
        if sys.platform != "linux":
            changed_folder, spaced = "cd ~/.osimos && cat env", "cat 'my keys/env'"
        for command in (changed_folder, spaced):
            refused = await tools.execute("bash", {"command": command})
            assert "MARKER" not in refused.content and "never reads" in refused.content, command
        started = await tools.execute("start_shell", {"command": changed_folder})
        await asyncio.sleep(2)
        shell = started.content.split("ID: ")[1].split(".")[0]
        later_read = await tools.execute("read_shell", {"command_id": shell})
        assert "MARKER" not in later_read.content and "never reads" in later_read.content
    finally:
        await tools.close()
