"""M8ON / SD-170. The one-time cut must keep the owner's original data reachable."""

import io
import os
import signal
import stat
from pathlib import Path

import pytest

from harness import cli, onboarding


def source_home(root: Path, *, restored: bool = False) -> Path:
    source = root / ".nocturne"
    source.mkdir(mode=0o700)
    profile = source / "env"
    # A closed v2 Palace has no volume field. A previously restored v6 home does.
    profile.write_text(
        f'NOCTURNE_CONFIG_VERSION="{6 if restored else 2}"\n'
        'NOCTURNE_BACKUP_GENERATIONS="5"\nNOCTURNE_DB_PASSWORD="fixture"\n'
        'SPINE_TOKEN="fixture"\nOPENROUTER_API_KEY="fixture"\nMACHINE_ID="from-source"\n'
        'PRINCIPAL_ID="local"\nNOCTURNE_PORT="48239"\n'
    )
    if restored:
        with profile.open("a") as handle:
            handle.write(
                'NOCTURNE_POSTGRES_VOLUME="nocturne_restore_00000000000000000000000001"\n'
                'NOCTURNE_PALACE_MODE="local"\n'
            )
    profile.chmod(0o600)
    (source / "journal").write_text("NOCTURNE_HOME is literal user text.")
    return source


def local_identity(config):
    return {
        "project": config.compose_project,
        "volume": config.active_postgres_volume,
        "cluster": "1",
        "schema": "0033",
        "row": "fixture",
    }


@pytest.fixture
def user(tmp_path, monkeypatch, unused_tcp_port):
    from harness import adoption

    monkeypatch.setattr(adoption, "SPINE_URL", f"http://127.0.0.1:{unused_tcp_port}")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("OSIMOS_HOME", raising=False)
    monkeypatch.setenv("NOCTURNE_HOME", str(tmp_path / "unrelated"))
    return tmp_path


@pytest.mark.parametrize("flags", [[], ["--verification"]])
def test_init_beside_legacy_home_gives_adopt_command_without_writing(user, flags):
    """A-041: a routine init beside a working Palace must not mint another identity."""
    src = source_home(user)
    before = (src / "env").read_bytes()
    err = io.StringIO()
    assert cli.main(["init", "--offline", *flags], stderr=err) == 2
    assert "osimos adopt" in err.getvalue()
    assert not (user / ".osimos").exists()
    assert (src / "env").read_bytes() == before


def test_unrelated_destination_is_never_merged(user):
    """A-041: another private folder cannot silently become a completed adoption."""
    source_home(user)
    dest = user / ".osimos"
    dest.mkdir()
    (dest / "keep").touch()
    err = io.StringIO()
    assert cli.main(["adopt"], stderr=err) == 2
    assert "nonempty destination" in err.getvalue()
    assert list(dest.iterdir()) == [dest / "keep"]


@pytest.mark.parametrize("edge", ["before", "after"])
def test_killed_adoption_commits_once(user, monkeypatch, edge):
    """A-041: a process killed at either edge of the rename must be safe to retry."""
    from harness import adoption

    src = source_home(user)
    dest = user / ".osimos"
    original = (src / "env").read_bytes()

    def storage(config):
        assert config.compose_project == "nocturne"
        assert config.active_postgres_volume == "nocturne_nocturne_postgres"
        return local_identity(config)

    monkeypatch.setattr(adoption, "_local_identity", storage)
    rename = os.rename

    def interrupt(a, b):
        if edge == "after":
            rename(a, b)
        os.kill(os.getpid(), signal.SIGKILL)

    pid = os.fork()
    if pid == 0:
        try:
            os.rename = interrupt
            cli.main(["adopt"])
        finally:
            os._exit(1)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == -signal.SIGKILL
    assert dest.exists() == (edge == "after")
    assert cli.main(["adopt"]) == 0
    assert cli.main(["adopt"]) == 0
    assert (src / "env").read_bytes() == original
    assert (dest / "journal").read_bytes() == (src / "journal").read_bytes()
    assert stat.S_IMODE((dest / "env").stat().st_mode) == 0o600


@pytest.mark.usefixtures("memory_package")
def test_restored_pointer_required_and_never_taken_from_shell(user, monkeypatch):
    """A-041: starting with a missing restored database must not create an empty replacement."""
    from harness import adoption

    src = source_home(user, restored=True)
    volume = "nocturne_restore_" + "0" * 25 + "1"
    monkeypatch.setenv("OSIMOS_HOME", str(user / "custom"))
    monkeypatch.setenv("OSIMOS_POSTGRES_VOLUME", "foreign")
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    config = adoption.adopt(src)
    assert config.active_postgres_volume == volume
    assert config.compose_project == "nocturne"
    assert config.process_environment()["OSIMOS_HOME"] == str(user / "custom")
    assert "NOCTURNE_HOME" not in config.process_environment()
    monkeypatch.setattr(onboarding, "_docker_volume_exists", lambda name: False)
    with pytest.raises(onboarding.OnboardingError, match="volume is missing"):
        onboarding.up_osimos()
    assert not (config.home / "transcripts").exists()
    # Once the volume exists, inspect the actual first Compose invocation from up.
    from types import SimpleNamespace

    monkeypatch.setattr(onboarding, "_docker_volume_exists", lambda name: name == volume)
    monkeypatch.setattr(
        onboarding, "_daemon_preflight", lambda _: SimpleNamespace(existing=False, failures=[])
    )
    monkeypatch.setattr(onboarding, "_warn_if_low_disk", lambda *a, **kw: None)

    def observe(command, *, env, **kwargs):
        assert command[:2] == ["docker", "compose"] and str(config.path) in command
        assert env is not None and "OSIMOS_POSTGRES_VOLUME" not in env
        assert "NOCTURNE_HOME" not in env
        raise InterruptedError("observed Compose environment")

    monkeypatch.setattr(onboarding.subprocess, "run", observe)
    with pytest.raises(InterruptedError, match="observed Compose environment"):
        onboarding.up_osimos()


def test_rollback_and_nested_profile_keep_separate_local_writes(user, monkeypatch):
    """A-041: after selecting an adopted profile, the old profile must still reopen unchanged."""
    from harness import adoption

    src = source_home(user, restored=True)
    mirror = src / "palaces" / "mirror"
    mirror.mkdir(parents=True)
    raw = (src / "env").read_text().replace('MODE="local"', 'MODE="remote"')
    (mirror / "env").write_text(
        raw.replace(
            "nocturne_restore_", adoption._compose_project(mirror, "nocturne") + "_restore_"
        )
        + 'NOCTURNE_PALACE_NAME="mirror"\nSPINE_URL="http://127.0.0.1:41000"\n'
        + 'NOCTURNE_TRANSCRIPT_BACKUP="false"\n'
    )
    (mirror / "env").chmod(0o600)
    (src / "palace-selection").write_text("mirror")
    original = (mirror / "env").read_bytes()

    async def verify_remote(c):
        assert c.spine_url == "http://127.0.0.1:41000"
        return {"url": c.spine_url, "row": "fixture"}

    monkeypatch.setattr(adoption, "_remote_identity", verify_remote)
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    config = adoption.adopt()
    assert config.home == user / ".osimos" / "palaces" / "mirror"
    onboarding.set_transcript_backup(config, True)
    assert onboarding.load_config().transcript_backup
    assert (mirror / "env").read_bytes() == original


def test_live_old_listener_refuses_cut(user, monkeypatch):
    """A-041: the adopted worker must not duplicate work while the old launcher is active."""
    from harness import adoption

    source_home(user)
    monkeypatch.setattr(adoption, "_port_available", lambda unused: False)
    err = io.StringIO()
    assert cli.main(["adopt"], stderr=err) == 2
    assert "Stop the old daemon" in err.getvalue()
    assert not (user / ".osimos").exists()


def test_explicit_disposable_init_while_old_home_exists(user, monkeypatch):
    """A-041: keeping the rollback installation must leave explicit verification homes usable."""
    source_home(user)
    monkeypatch.setenv("OSIMOS_HOME", str(user / "test-home"))
    monkeypatch.setattr(cli, "prepare_t3", lambda *args, **kwargs: None)
    assert cli.main(["init", "--verification", "--offline"]) == 0
    assert (user / "test-home/env").is_file()


@pytest.mark.parametrize(
    "command", [["init", "--offline"], ["doctor"], ["workflow", "new", "recipe"]]
)
@pytest.mark.parametrize("override", ["NOCTURNE_HOME", "OSIMOS_HOME"])
def test_custom_legacy_guidance_precedes_any_write(user, monkeypatch, command, override):
    """A-041: every entry point must tell the operator which custom installation to copy."""
    src = source_home(user).rename(user / "old home")
    monkeypatch.chdir(user)
    monkeypatch.setenv(override, str(src))
    err = io.StringIO()
    assert cli.main(command, stderr=err) == 2
    assert f"adopt --source '{src}'" in err.getvalue()
    assert not (user / ".osimos").exists() and not (user / "recipe").exists()


def test_verification_source_refused_before_staging(user, monkeypatch):
    """A-041: the rollback copy must never commit an unusable verification identity at default."""
    from harness import adoption

    src = source_home(user)
    path = src / "env"
    path.write_text(
        path.read_text().replace(
            'PRINCIPAL_ID="local"', 'PRINCIPAL_ID="nocturne-verification-test"'
        )
    )
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    err = io.StringIO()
    assert cli.main(["adopt"], stderr=err) == 2
    assert "disposable" in err.getvalue() and not (user / ".osimos").exists()


@pytest.mark.parametrize("pointer", [None, "unrelated_restore"])
def test_remote_home_needs_no_docker_settings(user, monkeypatch, pointer):
    """A-041: a remote installation must reopen and save settings without local storage."""
    from harness import adoption

    src = source_home(user, restored=True)
    path = src / "env"
    lines = [
        line
        for line in path.read_text().splitlines()
        if not line.startswith(("NOCTURNE_POSTGRES_VOLUME=", "NOCTURNE_DB_PASSWORD="))
    ]
    lines += ['SPINE_URL="http://127.0.0.1:49318"', 'NOCTURNE_TRANSCRIPT_BACKUP="false"']
    if pointer:
        lines += [f'NOCTURNE_POSTGRES_VOLUME="{pointer}"']
    path.write_text(("\n".join(lines) + "\n").replace('MODE="local"', 'MODE="remote"'))

    async def verified(config):
        return {"url": config.spine_url, "row": "fixture"}

    monkeypatch.setattr(adoption, "_remote_identity", verified)
    config = adoption.adopt(src)
    onboarding.set_transcript_backup(config, True)
    assert onboarding.load_config().palace_mode == "remote"
    assert (
        not {
            "OSIMOS_COMPOSE_PROJECT",
            "OSIMOS_VOLUME_EXTERNAL",
            "OSIMOS_POSTGRES_VOLUME",
            "OSIMOS_DB_PASSWORD",
            "OSIMOS_POSTGRES_PORT",
        }
        & onboarding._parse_config(config.path).keys()
    )


def test_custom_source_and_root_named_palaces(user, monkeypatch):
    """A-041: a parent directory name cannot change which source owns the rollback data."""
    from harness import adoption

    src = source_home(user).rename(user / "prior")
    dest = user / "palaces" / "ordinary-home"
    monkeypatch.setenv("OSIMOS_HOME", str(dest))
    project = adoption._compose_project(src, "nocturne")
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    assert cli.main(["adopt", "--source", str(src)]) == 0
    assert onboarding.load_config().active_postgres_volume == f"{project}_nocturne_postgres"


@pytest.mark.parametrize("fault", ["file", "live", "dangling", "selection", "cycle", "alias"])
def test_unusable_layout_stops_with_actionable_error(user, monkeypatch, fault):
    """A-041: refuse invalid layouts before committing or editing either home."""
    from harness import adoption

    src = source_home(user)
    dest = user / ".osimos"
    message = {
        "file": "directory",
        "live": "symlink",
        "dangling": "symlink",
        "selection": "palace-selection",
        "cycle": "link",
        "alias": "link",
    }[fault]
    if fault == "file":
        dest.touch()
    elif fault in {"live", "dangling"}:
        other = user / "other"
        if fault == "live":
            other.mkdir()
        dest.symlink_to(other)
    elif fault == "selection":
        (src / "palace-selection").mkdir()
    elif fault == "cycle":
        (src / "cycle").symlink_to("cycle")
    else:
        folder = src / "palaces/mirror"
        folder.mkdir(parents=True)
        (folder / "env").write_bytes((src / "env").read_bytes())
        (folder / "env").chmod(0o600)
        (folder.parent / "alias").symlink_to("mirror")
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    err = io.StringIO()
    assert cli.main(["adopt"], stderr=err) == 2
    assert message in err.getvalue().lower()
    if fault in {"file", "live", "dangling"}:
        err = io.StringIO()
        assert cli.main(["init", "--offline"], stderr=err) == 2
        assert message in err.getvalue().lower()
    assert not (dest / "adoption.json").is_file()


def test_symlinked_home_keeps_default_guard(user, monkeypatch):
    """A-041: canonical paths keep the default cut and child process attached to the right home."""
    link = user / "alias"
    link.symlink_to(user)
    source_home(user)
    monkeypatch.setenv("HOME", str(link))
    monkeypatch.delenv("NOCTURNE_HOME")
    monkeypatch.setenv("OSIMOS_HOME", str(user / "unrelated-new"))
    with pytest.raises(onboarding.OnboardingError, match="adopt"):
        onboarding.load_config(home=link / ".osimos")


def test_child_environment_resolves_relative_home(user, monkeypatch):
    """A-041: a child launched from another folder must retain the same installation."""
    monkeypatch.chdir(user)
    config = onboarding.OsimosConfig(Path("child"), "", "", "", "test")
    assert config.process_environment({})["OSIMOS_HOME"] == str(user / "child")


def test_removed_container_has_recovery_instructions(user, monkeypatch):
    """A-041: after compose down the operator must have a way to verify the retained volume."""
    from harness import adoption

    config = onboarding.OsimosConfig(user, "", "", "", "test")
    monkeypatch.setattr(adoption, "_docker", lambda *args: "")
    with pytest.raises(onboarding.OnboardingError, match="docker volume inspect") as error:
        adoption._local_identity(config)
    assert "OLD_COMPOSE_FILE" not in str(error.value)
    assert "external: true" in str(error.value) and "--pull never" in str(error.value)


@pytest.mark.parametrize("legacy_url", ["", "http://127.0.0.1", "http://127.0.0.1:1"])
def test_running_local_palace_prevents_adoption(user, monkeypatch, legacy_url):
    """A-041: a local Palace that is still accepting requests can race the cut."""
    import socket

    from harness import adoption

    src = source_home(user, restored=True)
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        monkeypatch.setattr(adoption, "SPINE_URL", f"http://127.0.0.1:{listener.getsockname()[1]}")
        checked = []

        def available(port):
            checked.append(port)
            return onboarding._port_available(port) if port == listener.getsockname()[1] else True

        monkeypatch.setattr(adoption, "_port_available", available)
        with (src / "env").open("a") as f:
            f.write(f'SPINE_URL="{legacy_url}"\n')
        err = io.StringIO()
        assert cli.main(["adopt"], stderr=err) == 2
        assert checked == [48239, listener.getsockname()[1]]
        assert "Stop the old local Palace" in err.getvalue() and not (user / ".osimos").exists()


@pytest.mark.asyncio
async def test_receipt_error_stops_toolset_cleanly(user):
    """A-084: an unreadable custody record must stop the agent before opening a shell."""
    from harness.toolset import open_standard_toolset

    (user / "adoption.json").write_text("{}")
    with pytest.raises(onboarding.OnboardingError, match="adoption receipt"):
        await open_standard_toolset(home=user, cwd=user, workspace_root=user)


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("adopted", [False, True])
async def test_private_paths_cover_all_profiles(user, monkeypatch, platform, adopted):
    """A-084: every file tool and the Linux shell must mask all known profile roots."""
    import json
    import sys

    from harness import pydantic_harness_adapter as adapter
    from harness.toolset import ToolsetError, open_standard_toolset

    dest, old = user / "current", user / "original"
    roots = [dest, user / ".nocturne"]
    if adopted:
        roots.append(old)
    profiles = [root / rel for root in roots for rel in (".", "palaces/nested", "palaces/sibling")]
    for profile in profiles:
        (profile / "vault").mkdir(parents=True)
        (profile / "env").touch()
    if adopted:
        (dest / "adoption.json").write_text(
            json.dumps(
                {
                    "source": str(old),
                    "destination": str(dest),
                    "profiles": {
                        p.relative_to(dest).as_posix(): {
                            "identity": ["m", "p"],
                            "storage": {"url": "http://127.0.0.1:48919", "row": "fixture"},
                        }
                        for p in profiles
                        if p.is_relative_to(dest)
                    },
                }
            )
        )
    (dest / "palace-selection").write_text("nested")
    monkeypatch.setattr(sys, "platform", platform)
    if platform == "linux":
        monkeypatch.setattr(adapter.shutil, "which", lambda _: sys.executable)
        monkeypatch.setattr(adapter, "network_filter", lambda path: path.touch())
    for selected in (dest, dest / "palaces/nested"):
        tools = await open_standard_toolset(home=selected, cwd=user, workspace_root=user)
        try:
            if platform == "linux":
                _, _, command = tools._shell_command({"command": "true"})
            for profile in profiles:
                with pytest.raises(ToolsetError, match="The Palace env holds private credentials."):
                    tools._preflight("read", str(profile / "env"))
                with pytest.raises(ToolsetError, match="vault"):
                    tools._preflight("read", str(profile / "vault" / "empty-marker"))
                if platform == "linux":
                    assert f"{profile / 'env'} " in command
                    assert f"--tmpfs {profile / 'vault'} " in command
        finally:
            await tools.close()


def test_bundle_uses_selected_home(user, monkeypatch):
    """A-084: a standalone bundle command and its saved job must agree on the Palace."""
    from harness.jobs_cli import bundle_osimos

    root = user / "new"
    monkeypatch.setenv("OSIMOS_HOME", str(root))
    root.mkdir()
    selected = root / "palaces/mirror"
    selected.mkdir(parents=True)
    (root / "palace-selection").write_text("mirror")
    args = cli.build_parser().parse_args(["vault", "set", "workflow", "MARKER"])
    assert bundle_osimos(args, stdout=io.StringIO(), stdin=io.StringIO("fixture")) == 0
    assert (selected / "vault/workflow.env").is_file()
    assert not (root / "vault").exists()


def test_compose_child_uses_only_recorded_settings(user, monkeypatch):
    """A-041: both startup and lifecycle Compose invocations must isolate the recorded volume."""
    import subprocess

    from harness import lifecycle

    monkeypatch.setenv("OSIMOS_POSTGRES_VOLUME", "other")
    environments = []

    def capture(command, **kwargs):
        environments.append(kwargs.get("env"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", capture)
    command = ["docker", "compose", "version"]
    onboarding._run(command)
    lifecycle._run(command)
    assert len(environments) == 2
    for environment in environments:
        assert (
            environment is not None
            and "OSIMOS_POSTGRES_VOLUME" not in environment
            and "NOCTURNE_HOME" not in environment
        )


@pytest.mark.parametrize("version", ["1", "2", "6"])
def test_early_remote_profile_preserves_its_owned_graph_node(user, monkeypatch, version):
    """A-041: remote ownership evidence can follow a different principal's node."""
    from types import SimpleNamespace

    from harness import adoption

    source = source_home(user)
    profile = source / "env"
    text = profile.read_text().replace('VERSION="2"', f'VERSION="{version}"')
    profile.write_text(
        text
        + 'NOCTURNE_PALACE_MODE="remote"\nNOCTURNE_POSTGRES_VOLUME="unrelated"\nSPINE_URL="http://127.0.0.1:48153"\n'
    )

    async def transcripts(self, principal):
        return SimpleNamespace(principal_id=principal, records=[])

    async def graph(self, query):
        return SimpleNamespace(
            nodes=[
                {"memory": {"principal_id": "other", "memory_id": "first"}},
                {"memory": {"principal_id": query.principal_id, "memory_id": "mine"}},
            ]
        )

    monkeypatch.setattr(adoption.SpineClient, "transcripts", transcripts)
    monkeypatch.setattr(adoption.SpineClient, "memory_graph", graph)
    config = adoption.adopt(source)
    assert config.palace_mode == "remote" and config.postgres_volume is None
    assert onboarding.adoption_receipt(config.home)["profiles"]["."]["storage"]["row"] == "mine"


@pytest.mark.usefixtures("memory_package")
def test_fresh_remote_home_loads_without_a_receipt(user, monkeypatch):
    """A-041: fresh remote installs must reopen without a local database project receipt."""
    monkeypatch.setattr(onboarding, "_ensure_tool_runtimes", lambda *a, **kw: None)
    root = user / "remote"
    onboarding.init_osimos(
        home=root,
        remote="http://127.0.0.1:48153",
        verification=True,
        environ={"SPINE_TOKEN": "fixture", "OPENROUTER_API_KEY": "fixture"},
        prompt=lambda _: "n",
    )
    config = onboarding.load_config(home=root)
    assert config.palace_mode == "remote" and config.home == root
    assert config.postgres_volume is None and onboarding.adoption_receipt(root) is None


@pytest.mark.parametrize(
    "command", [["init", "--offline"], ["workflow", "new", "recipe"], ["adopt"]]
)
@pytest.mark.parametrize("kind", ["malformed", "link", "dangling"])
def test_invalid_receipt_precedes_dispatch(user, monkeypatch, command, kind):
    """A-041: every command must stop before acting on a damaged or linked receipt."""
    target = user / ".osimos"
    target.mkdir()
    receipt = target / "adoption.json"
    if kind == "malformed":
        receipt.write_text("{}")
    else:
        receipt.symlink_to(user / "copy")
        if kind == "link":
            (user / "copy").write_text("{}")
    monkeypatch.chdir(user)
    err = io.StringIO()
    assert cli.main(command, stderr=err) == 2
    assert "adoption receipt" in err.getvalue()
    assert not (user / "recipe").exists() and not (target / "env").exists()


def test_parent_receipt_must_record_the_nested_profile(user):
    """A-041: an unrelated parent installation cannot claim a fresh custom root."""
    import json

    root = user / "installation"
    fresh = root / "palaces" / "independent"
    fresh.mkdir(parents=True)
    (root / "env").touch()
    assert onboarding.installation_root(fresh) == fresh
    receipt = root / "adoption.json"
    receipt.write_text(
        json.dumps(
            {
                "destination": str(root),
                "source": str(user / "old"),
                "profiles": {
                    ".": {
                        "identity": ["m", "p"],
                        "storage": {"url": "http://127.0.0.1:48919", "row": "fixture"},
                    }
                },
            }
        )
    )
    assert onboarding.installation_root(fresh) == fresh
    receipt.unlink()
    receipt.symlink_to(user / "missing")
    with pytest.raises(onboarding.OnboardingError, match="adoption receipt"):
        onboarding.installation_root(fresh)


@pytest.mark.parametrize(
    "case",
    [
        "source-loop",
        "override-loop",
        "selection",
        "directory-env",
        "verification-old-default",
        "empty-mode",
    ],
)
def test_invalid_paths_and_profile_modes_stop_before_commit(user, monkeypatch, case):
    """A-041: ambiguous sources and unsafe destinations cannot commit an adoption."""
    from harness import adoption

    source = source_home(user, restored=True).rename(user / "original")
    target = user / ".osimos"
    args = ["adopt", "--source", str(source)]
    monkeypatch.setattr(adoption, "_local_identity", local_identity)
    if case.endswith("loop"):
        loop = user / "cycle"
        loop.symlink_to(loop)
        monkeypatch.setenv("NOCTURNE_HOME", str(loop))
        args = ["adopt", "--source", str(loop)] if case == "source-loop" else ["doctor"]
        expected = "link"
    elif case == "selection":
        target.mkdir()
        (target / "palace-selection").symlink_to("missing")
        with pytest.raises(onboarding.OnboardingError, match="palace-selection"):
            onboarding.selected_home(target)
        return
    elif case == "directory-env":
        (source / "palaces/bad/env").mkdir(parents=True)
        expected = "file"
    elif case == "verification-old-default":
        path = source / "env"
        path.write_text(
            path.read_text().replace(
                'PRINCIPAL_ID="local"', 'PRINCIPAL_ID="nocturne-verification-test"'
            )
        )
        target = user / ".nocturne"
        monkeypatch.setenv("OSIMOS_HOME", str(target))
        expected = "disposable"
    else:
        path = source / "env"
        path.write_text(path.read_text().replace('MODE="local"', 'MODE=""'))
        monkeypatch.setattr(
            adoption, "_copy_home", lambda *args: pytest.fail("invalid mode reached copy")
        )
        expected = "must be local, remote or standalone"
    err = io.StringIO()
    assert cli.main(args, stderr=err) == 2
    assert expected in err.getvalue() and not target.exists()
