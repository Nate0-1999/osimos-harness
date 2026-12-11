"""Clone-free local onboarding for the public ``osimos`` command."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from importlib import resources
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as distribution_version
from pathlib import Path
from typing import TextIO
from urllib.parse import quote, urlsplit

from packaging.version import Version

from harness import __version__, memory_installed
from harness._shared.installation import is_uv_tool
from harness.browser_runtime import (
    BrowserRuntimeError,
    browser_runtime_is_ready,
    browser_runtime_path,
    ensure_browser_runtime,
)
from harness.lifecycle import (
    DoctorReport,
    PreparedRestore,
    _docker_volume_exists,
    activate_local_restore,
    compose_environment,
    create_local_backup,
    discard_prepared_restore,
    inspect_local_palace,
    prepare_local_restore,
)
from harness.resources import (
    MEMORY_THRESHOLD_SHARE,
    current_rss_bytes,
    local_storage_snapshot,
    memory_threshold_bytes,
    system_memory_bytes,
)
from harness.transcript import JournalCloudRecord, TranscriptJournal, TranscriptJournalUnavailable

LOCAL_URL = "http://127.0.0.1:8765"
SPINE_URL = "http://127.0.0.1:8000"
_CONFIG_FILE = "env"
_CONFIG_VERSION = "6"
VERIFICATION_PREFIXES = (
    "osimos-verification-",
    "nocturne-verification-",
    "osimos-deploy-verify-",
    "nocturne-deploy-verify-",
)
_LOCAL_STORAGE_KEYS = {
    "OSIMOS_DB_PASSWORD",
    "OSIMOS_POSTGRES_PORT",
    "OSIMOS_POSTGRES_VOLUME",
    "OSIMOS_COMPOSE_PROJECT",
    "OSIMOS_VOLUME_EXTERNAL",
}
_DEFAULT_BACKUP_GENERATIONS = 5
_LOWER_ULID_PATTERN = re.compile(r"[0-7][0-9a-hjkmnp-tv-z]{25}\Z")
_API_CONTRACT_SEMVER_PATTERN = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
API_CONTRACT_MIN_VERSION = "0.1.0"
API_CONTRACT_MAX_VERSION = "0.2.0"
API_CONTRACT_RANGE = f">={API_CONTRACT_MIN_VERSION},<{API_CONTRACT_MAX_VERSION}"
PALACE_CHECKING_LINE = "Checking your Palace — a few seconds…"
PALACE_WARMING_LINE = "warming up your Palace — a few more seconds…"
STARTUP_SPEAKING_BUDGET_SECONDS = 2.0
PALACE_PROBE_TIMEOUT_SECONDS = 4.0
PALACE_COLD_PROBE_TIMEOUT_SECONDS = 30.0


class OnboardingError(RuntimeError):
    """A safe, user-actionable onboarding failure."""


def require_memory_package() -> None:
    if not memory_installed():
        command = (
            f"uv tool install 'osimos-harness[memory]=={__version__}'"
            if is_uv_tool()
            else f"pipx inject osimos-harness 'osimos-memory=={__version__}'"
        )
        raise OnboardingError(f"Memory is required for this Palace. Run {command}.")


def check_profile_package(home: Path) -> None:
    """Check before a startup can migrate an older profile or open a journal."""
    path = selected_home(home) / _CONFIG_FILE
    if not memory_installed() and path.is_file():
        if _parse_config(path).get("OSIMOS_PALACE_MODE") != "standalone":
            require_memory_package()


if memory_installed():
    from spine.api_contract import API_CONTRACT_VERSION


class _ApiContractVersionError(OnboardingError):
    """A reachable Palace declared a malformed public API contract version."""


@dataclass(frozen=True)
class OsimosConfig:
    """Private settings for one local daemon and its selected Palace rung."""

    home: Path
    openrouter_api_key: str
    spine_token: str
    database_password: str
    machine_id: str
    palace_mode: str = "local"
    spine_url: str = SPINE_URL
    postgres_port: int = 5432
    backup_generations: int = _DEFAULT_BACKUP_GENERATIONS
    postgres_volume: str | None = None
    database_project: str | None = None
    transcript_backup: bool = False
    principal_id: str = "local"
    local_model: str = ""
    local_embedding_model: str = "qwen3-embedding:4b"
    local_model_url: str = "http://127.0.0.1:11434/v1"
    palace_name: str = "main"
    daemon_port: int = 8765
    targets: dict[str, str] = field(default_factory=dict)

    @property
    def local_url(self) -> str:
        return f"http://127.0.0.1:{self.daemon_port}"

    @property
    def path(self) -> Path:
        return self.home / _CONFIG_FILE

    @property
    def database_url(self) -> str:
        password = quote(self.database_password, safe="")
        return f"postgresql+asyncpg://spine:{password}@127.0.0.1:{self.postgres_port}/spine"

    @property
    def compose_project(self) -> str:
        return self.database_project or _compose_project(self.home)

    @property
    def active_postgres_volume(self) -> str:
        return self.postgres_volume or _default_postgres_volume(self.home)

    def process_environment(self, base: Mapping[str, str] | None = None) -> dict[str, str]:
        environment = child_environment(self.home, os.environ if base is None else base)
        environment.update(
            {
                "OPENROUTER_API_KEY": self.openrouter_api_key,
                "SPINE_OPENAI_API_KEY": self.openrouter_api_key,
                "SPINE_TOKEN": self.spine_token,
                "SPINE_URL": self.spine_url,
                "OSIMOS_PALACE_NAME": self.palace_name,
                "OSIMOS_PALACE_MODE": self.palace_mode,
                "OSIMOS_PORT": str(self.daemon_port),
                "PRINCIPAL_ID": self.principal_id,
                "MACHINE_ID": self.machine_id,
                "AGENT_ID": "osimos",
                "OSIMOS_TRANSCRIPT_BACKUP": "true" if self.transcript_backup else "false",
            }
        )
        if self.palace_mode == "local":
            environment.update(
                {
                    "SPINE_DATABASE_URL": self.database_url,
                    "OSIMOS_BACKUP_GENERATIONS": str(self.backup_generations),
                    "OSIMOS_POSTGRES_VOLUME": self.active_postgres_volume,
                }
            )
        if self.local_model:
            environment.update(
                {
                    "OPENROUTER_API_KEY": "",
                    "OPENAI_API_KEY": "local",
                    "OPENAI_BASE_URL": self.local_model_url,
                    "CHAT_MODEL": f"openai:{self.local_model}",
                    "MODEL_POLICY_CHAT": f"pinned:openai:{self.local_model}",
                    "MODEL_CONTEXT_TOKENS": "32768",
                    "SPINE_OPENAI_API_KEY": "local",
                    "SPINE_EMBED_BASE_URL": self.local_model_url,
                    "SPINE_EMBED_MODEL": self.local_embedding_model,
                    "SPINE_CHAT_BASE_URL": self.local_model_url,
                    "SPINE_CHAT_MODEL": self.local_model,
                }
            )
        if browser_runtime_is_ready(self.home):
            environment["PLAYWRIGHT_BROWSERS_PATH"] = str(browser_runtime_path(self.home))
        return environment


@dataclass(frozen=True, slots=True)
class DaemonPreflight:
    """Read-only startup dependencies shared by ``up`` and ``doctor``."""

    existing: bool
    web_assets: str
    port: str
    toolchain: str
    failures: tuple[str, ...]
    memory_bytes: int | None = None  # FL-166 (M3HW): the running daemon's resident memory


def osimos_home(environ: Mapping[str, str] | None = None) -> Path:
    """Return the one overridable install-state root."""

    values = os.environ if environ is None else environ
    override = values.get("OSIMOS_HOME", "").strip()
    return _resolve_home(Path(override) if override else Path.home() / ".osimos")


def _resolve_home(path: Path) -> Path:
    path = path.expanduser()
    if (
        path.is_symlink()
        and path.parent.resolve() == Path.home().resolve()
        and path.name == ".osimos"
    ):
        raise OnboardingError(
            "The default Osimos home is a symlink. Move it aside before continuing."
        )
    try:
        path = path.resolve(strict=True)
    except FileNotFoundError:
        path = path.resolve()
    except (OSError, RuntimeError) as exc:
        raise OnboardingError("Cannot resolve the home path. Check for a circular link.") from exc
    if path.exists() and not path.is_dir():
        raise OnboardingError("The Osimos home must be a directory. Move the file aside.")
    return path


def require_adoption(home: Path | None = None, environ: Mapping[str, str] | None = None) -> Path:
    values = os.environ if environ is None else environ
    target = _resolve_home(home) if home is not None else osimos_home(values)
    _, receipt = _home_and_receipt(target)
    default_source = Path.home() / ".nocturne"
    profile = target / _CONFIG_FILE
    if profile.is_file() and any(k.startswith("NOCTURNE_") for k in _parse_config(profile)):
        source = target
    elif (
        receipt is not None
        or (home is not None and target != (Path.home() / ".osimos").resolve())
        or (home is None and values.get("OSIMOS_HOME", "").strip())
    ):
        return target
    else:
        old = values.get("NOCTURNE_HOME", "").strip()
        source = _resolve_home(Path(old)) if old else default_source
        if (
            old
            and not (source / _CONFIG_FILE).is_file()
            and (default_source / _CONFIG_FILE).is_file()
        ):
            source = default_source
        if not old and not (source / _CONFIG_FILE).is_file():
            return target
    command = "osimos adopt"
    if source.resolve() != default_source.resolve():
        command += " --source " + shlex.quote(str(source.resolve()))
    raise OnboardingError(
        f"Run `{command}` with a separate Osimos destination to adopt this Nocturne home."
    )


def selected_home(root: Path) -> Path:
    from harness.palaces import palace_home

    selection = root / "palace-selection"
    if (selection.exists() or selection.is_symlink()) and not selection.is_file():
        raise OnboardingError(
            "palace-selection must be a file containing the selected Palace name."
        )
    return palace_home(root, selection.read_text().strip()) if selection.is_file() else root


def installation_root(home: Path) -> Path:
    return _home_and_receipt(home)[0]


def _home_and_receipt(home: Path) -> tuple[Path, dict | None]:
    receipt = adoption_receipt(home)
    if receipt is None and home.parent.name == "palaces":
        parent = home.parent.parent
        parent_receipt = adoption_receipt(parent)
        if parent_receipt and home.relative_to(parent).as_posix() in parent_receipt["profiles"]:
            return parent, parent_receipt
    return home, receipt


def adoption_receipt(root: Path) -> dict | None:
    receipt = root / "adoption.json"
    if not receipt.exists() and not receipt.is_symlink():
        return None
    try:
        if receipt.is_symlink():
            raise ValueError
        saved = json.loads(receipt.read_text())
        if (
            saved["destination"] != str(root)
            or not Path(saved["source"]).is_absolute()
            or not isinstance(saved["profiles"], dict)
            or "." not in saved["profiles"]
        ):
            raise ValueError
        for name, profile in saved["profiles"].items():
            if name != "." and not re.fullmatch(r"palaces/[a-z][a-z0-9-]{0,29}", name):
                raise ValueError
            identity, storage = profile["identity"], profile["storage"]
            if (
                not isinstance(identity, list)
                or len(identity) != 2
                or not all(isinstance(value, str) and value for value in identity)
                or not isinstance(storage, dict)
            ):
                raise ValueError
            fields = (
                ("url", "row")
                if "url" in storage
                else ("project", "volume", "cluster", "schema", "row")
            )
            if not all(isinstance(storage.get(key), str) and storage[key] for key in fields):
                raise ValueError
        return saved
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise OnboardingError(
            "Invalid adoption receipt. Restore the completed receipt before continuing."
        ) from exc


def child_environment(home: Path, environment: Mapping[str, str]) -> dict[str, str]:
    return {
        **{k: v for k, v in environment.items() if not k.startswith("NOCTURNE_")},
        "OSIMOS_HOME": str(home.expanduser().resolve()),
    }


def _terminal_prompt(question: str) -> str:
    """M3EX-24: a y/N question is visible, a secret is hidden; no terminal answers blank."""
    try:
        if question.rstrip().endswith("[y/N]"):
            return input(question)
        return getpass.getpass(question)
    except EOFError:
        return ""


def init_osimos(
    *,
    remote: str | None = None,
    with_memory: bool = False,
    no_memory: bool = False,
    verification: bool = False,
    offline: bool = False,
    local_model: str = "qwen3:1.7b",
    embedding_model: str = "qwen3-embedding:4b",
    model_url: str = "http://127.0.0.1:11434/v1",
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    prompt: Callable[[str], str] = _terminal_prompt,
    stdout: TextIO = sys.stdout,
) -> Path:
    """Create one private config for a local or remote Palace."""

    values = os.environ if environ is None else environ
    target_home = require_adoption(home, values)
    target = target_home / _CONFIG_FILE
    if no_memory and (remote or with_memory):
        raise OnboardingError("Choose either standalone Harness or a Palace connection.")
    if remote or with_memory:
        require_memory_package()
    standalone = no_memory or not memory_installed()
    existing = None
    if verification and target_home in {
        (Path.home() / name).resolve() for name in (".osimos", ".nocturne")
    }:
        raise OnboardingError("Set OSIMOS_HOME to a disposable folder before verification setup.")
    if target.exists():
        if verification and not _config_principal(_parse_config(target)).startswith(
            VERIFICATION_PREFIXES
        ):
            raise OnboardingError("This home is not a verification identity. Use a fresh folder.")
        existing = load_config(home=target_home)
        if existing.palace_mode != "standalone" or not (with_memory or remote):
            if not existing.local_model and existing.openrouter_api_key:
                _ensure_tool_runtimes(target_home, stdout=stdout)
            print(f"Osimos is already initialized at {target_home}.", file=stdout)
            return target
        offline = offline or bool(existing.local_model)

    if existing is None and target_home.exists() and any(target_home.iterdir()):
        raise OnboardingError("Choose an empty folder for the new Osimos home.")
    if offline:
        if remote or urlsplit(model_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise OnboardingError("Offline mode needs a local Palace and a loopback model URL.")
    elif not standalone and not with_memory:
        remote = remote if remote is not None else values.get("SPINE_URL", "").strip() or None
    if remote is not None:
        _parse_remote_url(remote)
    discovered = (
        None
        if standalone or with_memory or offline or (remote and values.get("SPINE_TOKEN"))
        else _discover_cloud_palace(values, remote)
    )
    if discovered is not None:
        project, region, discovered_url = discovered
        answer = prompt(f"Found your Palace ({project}, {region}) — reconnect? [y/N] ").strip()
        if answer.lower() in {"y", "yes"}:
            remote = discovered_url
            discovered_token = _read_discovered_palace_token(project, values)
        else:
            discovered_token = None
    else:
        discovered_token = None
    palace_mode = "standalone" if standalone else "remote" if remote is not None else "local"
    spine_url = "" if standalone else _parse_remote_url(remote) if remote is not None else SPINE_URL
    openrouter_key = "" if offline else values.get("OPENROUTER_API_KEY", "").strip()
    if existing:
        openrouter_key = existing.openrouter_api_key
    if not openrouter_key and not offline and palace_mode != "remote":
        openrouter_key = prompt("OpenRouter API key: ").strip()
    if not openrouter_key and not offline and palace_mode != "remote":
        raise OnboardingError("An OpenRouter API key is required.")
    spine_token = "" if standalone else secrets.token_urlsafe(32)
    if palace_mode == "remote":
        spine_token = discovered_token or values.get("SPINE_TOKEN", "").strip()
        if not spine_token:
            raise OnboardingError(
                "No access token for this Palace. Sign in to gcloud as its owner "
                "(`gcloud auth login`) or set SPINE_TOKEN, then retry."
            )
    postgres_port = _parse_port(values.get("OSIMOS_POSTGRES_PORT", "5432"))
    transcript_backup = (
        not standalone
        and not offline
        and prompt("Back up conversation transcripts to cloud? [y/N] ").strip().lower()
        in {"y", "yes"}
    )
    from harness.palaces import palace_for_url

    config = OsimosConfig(
        home=target_home,
        openrouter_api_key=openrouter_key,
        spine_token=spine_token,
        database_password=secrets.token_urlsafe(24) if palace_mode == "local" else "",
        machine_id=f"osimos-{uuid.uuid4()}",
        palace_mode=palace_mode,
        spine_url=spine_url,
        postgres_port=postgres_port,
        daemon_port=_parse_port(values.get("OSIMOS_PORT", "8765"), "OSIMOS_PORT"),
        transcript_backup=transcript_backup,
        principal_id=f"osimos-verification-{uuid.uuid4()}" if verification else "local",
        local_model=local_model if offline else "",
        local_embedding_model=embedding_model,
        local_model_url=model_url,
        # M3W5B-29: a test Palace's URL names that Palace; only main's (or a foreign) URL is main.
        palace_name=(palace_for_url(spine_url) if palace_mode == "remote" else None) or "main",
    )
    if existing:
        config = replace(
            existing,
            openrouter_api_key=openrouter_key,
            palace_mode=palace_mode,
            palace_name=config.palace_name,
            spine_url=spine_url,
            spine_token=spine_token,
            database_password=config.database_password,
            transcript_backup=transcript_backup,
            postgres_port=postgres_port,
        )
    if existing is None:
        _write_config(config)
    if not offline and openrouter_key:
        _ensure_tool_runtimes(target_home, stdout=stdout)
    if existing is not None:
        _write_config(config, attaching=True, new_key=openrouter_key != existing.openrouter_api_key)
    print(f"Initialized Osimos at {target_home}. Run `osimos up`.", file=stdout)
    return target


def _ensure_tool_runtimes(home: Path, *, stdout: TextIO) -> None:
    if not browser_runtime_is_ready(home):
        print("Preparing Osimos's headless browser…", file=stdout, flush=True)
    try:
        ensure_browser_runtime(home)
    except BrowserRuntimeError as exc:
        raise OnboardingError(str(exc)) from exc


def load_config(*, home: Path | None = None) -> OsimosConfig:
    """Load, preserve-upgrade, and validate the generated local config."""

    target_home = selected_home(require_adoption(home))
    config = _load_profile(target_home, os.environ)
    root, saved = _home_and_receipt(target_home)
    if saved or config.compose_project.startswith("nocturne"):
        try:
            if not saved:
                raise ValueError
            profile = saved["profiles"].get(target_home.relative_to(root).as_posix())
            if profile:
                if profile["identity"] != [config.machine_id, config.principal_id]:
                    raise ValueError
                if (
                    config.palace_mode == "local"
                    and profile["storage"]["project"] != config.compose_project
                ):
                    raise ValueError
            elif config.compose_project.startswith("nocturne"):
                raise ValueError
        except (OSError, KeyError, AttributeError, TypeError, ValueError) as exc:
            raise OnboardingError(
                "The home does not match its completed adoption receipt."
            ) from exc
    return config


def _load_profile(target_home: Path, environment: Mapping[str, str]) -> OsimosConfig:
    path = target_home / _CONFIG_FILE
    if not path.is_file():
        raise OnboardingError("Osimos is not initialized. Run `osimos init` first.")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise OnboardingError(
            f"Refusing insecure config permissions {mode:o}; run `chmod 600 {path}`."
        )
    values = _parse_config(path)
    if any(key.startswith("NOCTURNE_") for key in values):
        raise OnboardingError("Use `osimos adopt` to copy the existing Nocturne home.")
    version = values.get("OSIMOS_CONFIG_VERSION")
    if version == "1":
        _upgrade_v1_config(path)
        values = _parse_config(path)
        version = values.get("OSIMOS_CONFIG_VERSION")
    if version == "2":
        _upgrade_v2_config(path, target_home)
        values = _parse_config(path)
        version = values.get("OSIMOS_CONFIG_VERSION")
    if version == "3":
        _upgrade_v3_config(path)
        values = _parse_config(path)
        version = values.get("OSIMOS_CONFIG_VERSION")
    if version == "4":
        _upgrade_v4_config(path)
        values = _parse_config(path)
        version = values.get("OSIMOS_CONFIG_VERSION")
    if version == "5":
        lines = path.read_text().splitlines(keepends=True)
        for index, line in enumerate(lines):
            if line.startswith("OSIMOS_CONFIG_VERSION="):
                lines[index] = 'OSIMOS_CONFIG_VERSION="6"\n'
        _atomic_write_config(
            path,
            "".join(lines) + 'OSIMOS_TARGETS="{}"\n',
        )
        values = _parse_config(path)
        version = values.get("OSIMOS_CONFIG_VERSION")
    if version != _CONFIG_VERSION:
        raise OnboardingError("Unsupported Osimos config version; reinstall or reinitialize.")
    for key in (
        "OSIMOS_PORT",
        "OSIMOS_LOCAL_MODEL",
        "OSIMOS_LOCAL_EMBEDDING_MODEL",
        "OSIMOS_LOCAL_MODEL_URL",
        "OSIMOS_BACKUP_GENERATIONS",
        "OSIMOS_TRANSCRIPT_BACKUP",
    ):
        if key in environment:
            values[key] = environment[key]
    palace_mode = _parse_palace_mode(values.get("OSIMOS_PALACE_MODE", ""))
    project = postgres_volume = None
    port = 5432
    if palace_mode == "local":
        project = values.get("OSIMOS_COMPOSE_PROJECT", _compose_project(target_home))
        if not re.fullmatch(r"(osimos|nocturne)(-[0-9a-f]{8})?", project):
            raise OnboardingError("Invalid database project in the home configuration.")
        if project.startswith("nocturne") and values.get("OSIMOS_VOLUME_EXTERNAL") != "true":
            raise OnboardingError("An adopted Palace requires its recorded external volume.")
        port = _parse_port(values.get("OSIMOS_POSTGRES_PORT", "5432"))
        postgres_volume = _parse_postgres_volume(values.get("OSIMOS_POSTGRES_VOLUME", ""), project)
    backup_generations = _parse_backup_generations(
        values.get("OSIMOS_BACKUP_GENERATIONS", str(_DEFAULT_BACKUP_GENERATIONS))
    )
    transcript_backup = _parse_bool(
        values.get("OSIMOS_TRANSCRIPT_BACKUP", "false"),
        "OSIMOS_TRANSCRIPT_BACKUP",
    )
    spine_url = (
        ""
        if palace_mode == "standalone"
        else SPINE_URL
        if palace_mode == "local"
        else _parse_remote_url(values.get("SPINE_URL", ""))
    )
    required = ("MACHINE_ID",) if palace_mode == "standalone" else ("SPINE_TOKEN", "MACHINE_ID")
    if palace_mode == "local":
        required += ("OSIMOS_DB_PASSWORD",)
    if palace_mode == "local" and not values.get("OSIMOS_LOCAL_MODEL"):
        required += ("OPENROUTER_API_KEY",)
    missing = [name for name in required if not values.get(name, "").strip()]
    if missing:
        raise OnboardingError(f"Osimos config is missing required fields: {', '.join(missing)}")
    return OsimosConfig(
        home=target_home,
        openrouter_api_key=values.get("OPENROUTER_API_KEY", ""),
        spine_token=values.get("SPINE_TOKEN", ""),
        database_password=values.get("OSIMOS_DB_PASSWORD", ""),
        machine_id=values["MACHINE_ID"],
        palace_mode=palace_mode,
        spine_url=spine_url,
        postgres_port=port,
        daemon_port=_parse_port(values.get("OSIMOS_PORT", "8765"), "OSIMOS_PORT"),
        targets=json.loads(values.get("OSIMOS_TARGETS", "{}")),
        backup_generations=backup_generations,
        postgres_volume=postgres_volume,
        database_project=project,
        transcript_backup=transcript_backup,
        principal_id=_config_principal(values),
        palace_name=values.get("OSIMOS_PALACE_NAME", "main"),
        local_model=values.get("OSIMOS_LOCAL_MODEL", ""),
        local_embedding_model=values.get("OSIMOS_LOCAL_EMBEDDING_MODEL", "qwen3-embedding:4b"),
        local_model_url=values.get("OSIMOS_LOCAL_MODEL_URL", "http://127.0.0.1:11434/v1"),
    )


def _config_principal(values: Mapping[str, str]) -> str:
    principal = values.get("PRINCIPAL_ID", "local").strip()
    if not principal:
        raise OnboardingError("Osimos config has an empty PRINCIPAL_ID.")
    return principal


def up_osimos(
    *,
    home: Path | None = None,
    open_browser: bool = True,
    prompt: Callable[[str], str] = input,
    stdout: TextIO = sys.stdout,
) -> int:
    """Start pgvector, migrate, supervise Spine + Harness, and open the browser."""

    check_profile_package(home or osimos_home())
    config = load_config(home=home)
    if (
        config.palace_mode == "local"
        and config.compose_project.startswith("nocturne")
        and not _docker_volume_exists(config.active_postgres_volume)
    ):
        raise OnboardingError("The adopted Palace volume is missing. Reattach its original volume.")
    _warn_if_low_disk(config.home, stdout=stdout)
    require_writable_working_folder()
    preflight = _daemon_preflight(config)
    if preflight.existing:
        print(f"Osimos is already running at {config.local_url}; using it.", file=stdout)
        if open_browser:
            _open_browser(config.local_url, stdout=stdout)
        return 0
    if preflight.failures:
        raise OnboardingError(preflight.failures[0])
    _require_writable_journal(config.home)
    if config.palace_mode == "standalone":
        return _start_harness(config, open_browser=open_browser, stdout=stdout)
    if config.palace_mode == "remote":
        return _up_remote(config, open_browser=open_browser, prompt=prompt, stdout=stdout)
    with resources.as_file(
        resources.files("harness").joinpath("resources", "docker-compose.yml")
    ) as compose_file:
        compose = [
            "docker",
            "compose",
            "--project-name",
            config.compose_project,
            "--env-file",
            str(config.path),
            "--file",
            str(compose_file),
        ]
        if not config.local_model:
            _run([*compose, "pull", "postgres"])
        _run(
            [
                *compose,
                "up",
                "--detach",
                "--wait",
                *(["--pull", "never"] if config.local_model else []),
                "postgres",
            ]
        )

    create_local_backup(config, reason="pre_migration", stdout=stdout)
    _upgrade_database(config.database_url)
    environment = config.process_environment()
    spine = _start_service(
        "spine.main:create_app",
        port=8000,
        environment=environment,
    )
    harness: subprocess.Popen[str] | None = None
    try:
        _wait_for_url(f"{SPINE_URL}/healthz", token=config.spine_token, process=spine)
        _restore_transcripts_from_palace(config, stdout=stdout)
        harness = _start_service(
            "harness.packaged:create_app",
            port=config.daemon_port,
            environment=environment,
        )
        _wait_for_url(config.local_url, process=harness, stop_on_refusal=True)
        print(f"Osimos is running at {config.local_url}. Press Ctrl-C to stop it.", file=stdout)
        if open_browser:
            _open_browser(config.local_url, stdout=stdout)
        _supervise((spine, harness))
        return 0
    finally:
        _stop_processes(tuple(process for process in (harness, spine) if process is not None))


def update_osimos(
    *,
    prompt: Callable[[str], str] = input,
    stdout: TextIO = sys.stdout,
    announce_current: bool = False,
) -> bool:
    """Offer a complete published pair and update this installation together."""
    packages = ("osimos-memory", "osimos-harness")
    config = load_config()
    if getattr(config, "palace_mode", "local") == "standalone":
        if announce_current:
            installer = "uv tool" if is_uv_tool() else "pipx"
            print(
                f"Update standalone Harness with {installer} upgrade osimos-harness.", file=stdout
            )
        return False
    if config.local_model:
        if announce_current:
            print(
                "Offline mode. Skipped the PyPI check for " + " and ".join(packages) + ".",
                file=stdout,
            )
        return False
    published = []
    installed = []
    for package in packages:
        try:
            current = Version(distribution_version(package))
        except (PackageNotFoundError, OSError, TypeError, ValueError, KeyError):
            print(
                f"Could not read the installed version of {package}. Keeping the installed pair.",
                file=stdout,
            )
            return False
        installed.append(current)
        try:
            with urllib.request.urlopen(
                f"https://pypi.org/pypi/{package}/json", timeout=4
            ) as response:
                releases = json.loads(response.read())["releases"]
            available = {
                Version(number)
                for number, files in releases.items()
                if not Version(number).is_prerelease
                and any(not file.get("yanked", False) for file in files)
            }
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                print(f"PyPI could not check {package} (HTTP {exc.code}).", file=stdout)
                return False
            available = set()
        except (OSError, ValueError, KeyError):
            print(f"The PyPI release check for {package} is unavailable.", file=stdout)
            return False
        published.append(available)
        if announce_current:
            latest_text = str(max(available)) if available else "no published stable release"
            print(
                f"{package}: installed {current}, PyPI: {latest_text}.",
                file=stdout,
            )
    paired = published[0] & published[1]
    if not paired:
        print("No matching Osimos release is available. Keeping the installed pair.", file=stdout)
        return False
    latest = max(paired)
    if latest < max(installed) or all(latest == current for current in installed):
        if announce_current:
            print(f"Latest matching release: {latest}. Keeping the installed pair.", file=stdout)
        return False
    answer = prompt(
        f"Osimos {latest} is available. Update the app and Memory Palace together? [y/N] "
    )
    if answer.strip().lower() not in {"y", "yes"}:
        return False
    pins = [f"{package}=={latest}" for package in packages]
    uv = shutil.which("uv")
    command = (
        [uv, "pip", "install", "--python", sys.executable]
        if uv
        else [sys.executable, "-m", "pip", "install"]
    )
    _run([*command, "--upgrade", "--index-url", "https://pypi.org/simple", *pins])
    print(f"Updated both packages to Osimos {latest}.", file=stdout)
    return True


def _up_remote(
    config: OsimosConfig,
    *,
    open_browser: bool,
    prompt: Callable[[str], str],
    stdout: TextIO,
) -> int:
    """Start only the local daemon against an owner-operated remote Palace."""

    print(PALACE_CHECKING_LINE, file=stdout, flush=True)
    remote_contract, relation = _remote_palace_status(config, stdout=stdout)
    if relation == "newer":
        raise OnboardingError(_app_older_refusal())
    if config.palace_name == "main" and (
        relation == "older"
        or (
            remote_contract
            and _api_contract_semver(remote_contract) < _api_contract_semver(API_CONTRACT_VERSION)
        )
    ):
        from harness.deploy import DeployError, preflight_release_guard

        try:
            release_guard = preflight_release_guard(
                openrouter_key=config.openrouter_api_key,
            )
        except DeployError as exc:
            raise OnboardingError(
                f"The Palace update guard could not be checked: {exc}. Run "
                "`osimos deploy --dry-run`, fix the reported problem, then run "
                "`osimos up` again."
            ) from exc
        if release_guard.blocked:
            print(
                "Your app includes unreleased changes; your Palace is compatible; "
                "Osimos will start normally.",
                file=stdout,
            )
        else:
            from harness.deploy import run_cloud_deploy

            print(
                "Updating your Palace; Osimos backs it up first. This takes a few minutes.",
                file=stdout,
            )
            run_cloud_deploy(
                dry_run=False,
                openrouter_key=config.openrouter_api_key,
                home=config.home,
            )
    _restore_transcripts_from_palace(config, stdout=stdout)
    if config.openrouter_api_key and not browser_runtime_is_ready(config.home):
        _ensure_tool_runtimes(config.home, stdout=stdout)
    return _start_harness(config, open_browser=open_browser, stdout=stdout)


def _start_harness(config: OsimosConfig, *, open_browser: bool, stdout: TextIO) -> int:
    harness = _start_service(
        "harness.packaged:create_app",
        port=config.daemon_port,
        environment=config.process_environment(),
    )
    try:
        _wait_for_url(config.local_url, process=harness, stop_on_refusal=True)
        print(f"Osimos is running at {config.local_url}. Press Ctrl-C to stop it.", file=stdout)
        if open_browser:
            _open_browser(config.local_url, stdout=stdout)
        _supervise((harness,))
        return 0
    finally:
        _stop_processes((harness,))


def _read_palace_json(
    request: urllib.request.Request,
    *,
    stdout: TextIO,
    failure_message: str,
) -> object:
    """Read one Palace response, allowing exactly one scale-to-zero warm-up retry."""

    def read_once(timeout: float) -> object:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())

    try:
        return read_once(PALACE_PROBE_TIMEOUT_SECONDS)
    except urllib.error.HTTPError as exc:
        raise OnboardingError(failure_message) from exc
    except OSError:
        print(PALACE_WARMING_LINE, file=stdout, flush=True)
        try:
            return read_once(PALACE_COLD_PROBE_TIMEOUT_SECONDS)
        except (OSError, ValueError) as exc:
            raise OnboardingError(failure_message) from exc
    except ValueError as exc:
        raise OnboardingError(failure_message) from exc


def _remote_api_contract_version(
    service_url: str,
    token: str,
    *,
    stdout: TextIO = sys.stdout,
) -> str | None:
    request = urllib.request.Request(
        f"{service_url.rstrip('/')}/health",
        headers={"Authorization": f"Bearer {token}"},
    )
    payload = _read_palace_json(
        request,
        stdout=stdout,
        failure_message=(
            "The remote Palace API contract could not be read; check its health and try again."
        ),
    )
    if not isinstance(payload, Mapping):
        raise OnboardingError(
            "The remote Palace API contract could not be read; check its health and try again."
        )
    if "api_contract_version" not in payload:
        return None
    value = payload["api_contract_version"]
    if not isinstance(value, str):
        raise _invalid_api_contract_version()
    _api_contract_semver(value)
    return value


def _invalid_api_contract_version() -> _ApiContractVersionError:
    return _ApiContractVersionError(
        "The remote Palace reported an invalid API contract version. Update the Palace "
        "software, then run `osimos doctor` again."
    )


def _api_contract_semver(value: str) -> tuple[int, int, int]:
    match = _API_CONTRACT_SEMVER_PATTERN.fullmatch(value)
    if match is None:
        raise _invalid_api_contract_version()
    return tuple(int(part) for part in match.groups())


def _api_contract_relation(remote_contract: str | None) -> str:
    """Classify one Palace against the pinned pre-1.0 same-minor range."""

    if remote_contract is None:
        return "older"
    remote = _api_contract_semver(remote_contract)
    minimum = _api_contract_semver(API_CONTRACT_MIN_VERSION)
    maximum = _api_contract_semver(API_CONTRACT_MAX_VERSION)
    if remote < minimum:
        return "older"
    return "compatible" if remote < maximum else "newer"


def _remote_palace_status(
    config: OsimosConfig,
    *,
    stdout: TextIO = sys.stdout,
) -> tuple[str | None, str]:
    """Probe the remote Palace and compare only its public API contract."""

    remote_contract = _remote_api_contract_version(
        config.spine_url,
        config.spine_token,
        stdout=stdout,
    )
    return remote_contract, _api_contract_relation(remote_contract)


def _app_older_refusal() -> str:
    return "This Osimos app is older than your Palace. Upgrade Osimos, then run osimos up again."


def open_osimos(*, home: Path | None = None, stdout: TextIO = sys.stdout) -> int:
    """Open the running local Osimos UI after a bounded reachability check."""

    config = load_config(home=home)
    preflight = _daemon_preflight(config)
    if not preflight.existing:
        if "Another Osimos identity" in " ".join(preflight.failures):
            raise OnboardingError(" ".join(preflight.failures))
        raise OnboardingError("Osimos isn't running — run `osimos up`.")
    _open_browser(config.local_url, stdout=stdout)
    return 0


def backup_osimos(*, home: Path | None = None, stdout: TextIO = sys.stdout) -> Path:
    """Publish one verified backup generation for the selected Palace rung."""

    config = load_config(home=home)
    if config.palace_mode == "remote":
        _require_command("gcloud")
        from harness.deploy import create_owner_cloud_backup

        receipt = create_owner_cloud_backup(
            openrouter_key=config.openrouter_api_key,
            home=config.home,
        )
        print(f"Cloud SQL backup verified. Receipt: {receipt}", file=stdout)
        return receipt
    _require_command("docker")
    return create_local_backup(config, reason="manual", stdout=stdout)


def restore_osimos(
    backup_id: str,
    *,
    home: Path | None = None,
    prompt: Callable[[str], str] = input,
    stdout: TextIO = sys.stdout,
) -> int:
    """Prepare an informed side-by-side restore and switch only after confirmation."""

    config = load_config(home=home)
    _require_local_palace(config, operation="Restore")
    _require_command("docker")
    if _service_reachable(config.local_url) or _service_reachable(
        f"{SPINE_URL}/healthz", token=config.spine_token
    ):
        raise OnboardingError("Stop `osimos up` before restoring the local Palace.")

    prepared = prepare_local_restore(config, backup_id)
    switched = False
    try:
        _print_rollback_manifest(prepared, stdout=stdout)
        expected = f"RESTORE {backup_id}"
        answer = prompt(f"Type {expected} to switch Palaces: ").strip()
        if answer != expected:
            print("Restore cancelled. The live Palace was not changed.", file=stdout)
            return 1
        receipt = activate_local_restore(
            config,
            prepared,
            set_active_volume=lambda volume: _set_active_postgres_volume(config, volume),
        )
        switched = True
        print(f"Restore complete. Rollback receipt: {receipt}.", file=stdout)
        return 0
    finally:
        if not switched:
            discard_prepared_restore(prepared)


def doctor_osimos(*, home: Path | None = None, stdout: TextIO = sys.stdout) -> int:
    """Print a safe, read-only health report for the selected Palace rung."""

    check_profile_package(home or osimos_home())
    config = load_config(home=home)
    preflight = _daemon_preflight(config)
    print(f"Identity: {config.principal_id}; home: {config.home}", file=stdout)
    from harness.shell_fence import fence_status

    _, shell_status = fence_status()
    print(f"Shell fence: {shell_status}", file=stdout)
    _print_local_models(config, stdout=stdout)
    if config.palace_mode == "standalone":
        _print_daemon_preflight(preflight, stdout=stdout)
        return 2 if preflight.failures else 0
    print(
        f"Conversation transcript backup: {'on' if config.transcript_backup else 'off'}",
        file=stdout,
    )
    if config.transcript_backup:
        _print_transcript_backup_status(config, stdout=stdout)
    if config.palace_mode == "remote":
        _print_cloud_breaker(config, stdout=stdout)
        return _doctor_remote(config, preflight=preflight, stdout=stdout)
    report = inspect_local_palace(config)
    _print_doctor_report(report, preflight=preflight, stdout=stdout)
    return 2 if preflight.failures else report.exit_code


def _print_local_models(config: OsimosConfig, *, stdout: TextIO) -> None:
    import asyncio

    from harness.config import HarnessSettings
    from harness.model_router import LocalCompletionAdapter

    path = config.home / "local-model.json"
    saved = json.loads(path.read_text()) if path.exists() else {}
    settings = HarnessSettings(
        _env_file=None,
        local_model_url=saved.get("url")
        or (config.local_model_url if config.local_model else None),
    )
    catalog = asyncio.run(LocalCompletionAdapter(settings).load())
    print(
        "Local models: "
        + (
            ", ".join(entry.model_id for entry in catalog.listing)
            or "none detected; start Ollama or llama.cpp, or set a URL in Models"
        ),
        file=stdout,
    )
    print(f"Local when offline: {'on' if saved.get('when_offline') else 'off'}", file=stdout)


def _print_cloud_breaker(config: OsimosConfig, *, stdout: TextIO) -> None:
    """FL-149: report the managed project's observed budget and D2 breaker."""

    from harness.deploy import PROJECT_ID, DeployError, GcloudDeployBackend
    from harness.palaces import palace_for_url

    # M3W5B-30: named Palaces run in main's project, under the same budget and breaker.
    if palace_for_url(config.spine_url) is None:
        return
    print(f"GCP project: {PROJECT_ID}", file=stdout)
    try:
        backend = GcloudDeployBackend(image_tag="doctor", openrouter_key=config.openrouter_api_key)
        target = backend.discover_target()
        state = backend.observe_billing_breaker(target)
    except (DeployError, OSError) as exc:
        print(f"Monthly cost circuit breaker: not verified ({exc})", file=stdout)
        return
    print(f"Monthly cost circuit breaker: USD 100/month; {state.value}", file=stdout)
    print(f"Billing budget: {target.budget_resource}", file=stdout)


def _doctor_remote(
    config: OsimosConfig,
    *,
    preflight: DaemonPreflight,
    stdout: TextIO,
) -> int:
    """Inspect the remote service plus the durable state still owned by this daemon."""

    storage = local_storage_snapshot(config.home)
    remote_healthy = True
    contract_warning: str | None = None
    contract_failure: str | None = None
    remote_contract: str | None = None
    contract_display = "not reported"
    try:
        remote_contract, relation = _remote_palace_status(config, stdout=stdout)
        contract_display = remote_contract or "not reported"
        if relation == "older" or (
            remote_contract
            and _api_contract_semver(remote_contract) < _api_contract_semver(API_CONTRACT_VERSION)
        ):
            contract_warning = (
                f"Remote Palace API contract {remote_contract or 'not reported'} is older than "
                f"this app's supported range {API_CONTRACT_RANGE}; run `osimos up` and "
                "complete the automatic update."
            )
        elif relation == "newer":
            contract_failure = _app_older_refusal()
    except _ApiContractVersionError as exc:
        contract_display = "invalid"
        contract_failure = str(exc)
    except OnboardingError:
        remote_healthy = False
    low_disk = storage.low_disk
    failed = not remote_healthy or contract_failure is not None or bool(preflight.failures)
    warned = low_disk or contract_warning is not None
    status = "failed" if failed else "warning" if warned else "healthy"
    print(f"Palace doctor: {status}", file=stdout)
    print(
        f"Remote Palace: {'healthy' if remote_healthy else 'unreachable'} at {config.spine_url}",
        file=stdout,
    )
    print(f"Conversation journal: {_human_bytes(storage.journal_bytes)}", file=stdout)
    print(
        f"Disk: {_human_bytes(storage.disk_free_bytes)} free of "
        f"{_human_bytes(storage.disk_total_bytes)}",
        file=stdout,
    )
    _print_daemon_preflight(preflight, stdout=stdout)
    print("Local database and backup checks are skipped for a remote Palace.", file=stdout)
    if remote_healthy:
        print(
            f"Palace API contract: {contract_display} (app supports {API_CONTRACT_RANGE})",
            file=stdout,
        )
    if not remote_healthy:
        print(
            "Problem: Remote Palace is unreachable; check its URL and access token, then run "
            "`osimos doctor` again.",
            file=stdout,
        )
    if contract_failure is not None:
        print(f"Problem: {contract_failure}", file=stdout)
    if contract_warning is not None:
        print(f"Warning: {contract_warning}", file=stdout)
    if low_disk:
        print("Warning: Free disk space is below the early warning boundary.", file=stdout)
    return 2 if failed else 1 if warned else 0


def _print_doctor_report(
    report: DoctorReport,
    *,
    preflight: DaemonPreflight,
    stdout: TextIO,
) -> None:
    database = (
        "unavailable" if report.database_bytes is None else _human_bytes(report.database_bytes)
    )
    status = "failed" if preflight.failures else report.status
    print(f"Palace doctor: {status}", file=stdout)
    print(f"Database: {database}", file=stdout)
    print(f"Conversation journal: {_human_bytes(report.journal_bytes)}", file=stdout)
    print(
        f"Backups: {report.backup_generations} verified, {_human_bytes(report.backup_bytes)}",
        file=stdout,
    )
    print(
        f"Disk: {_human_bytes(report.disk_free_bytes)} free of "
        f"{_human_bytes(report.disk_total_bytes)}",
        file=stdout,
    )
    _print_daemon_preflight(preflight, stdout=stdout)
    for warning in report.warnings:
        print(f"Warning: {warning}", file=stdout)
    for failure in report.failures:
        print(f"Problem: {failure}", file=stdout)


def _print_rollback_manifest(prepared: PreparedRestore, *, stdout: TextIO) -> None:
    manifest = prepared.manifest
    print(f"Rollback manifest for backup {prepared.backup_id}", file=stdout)
    for heading, memories in (
        ("Memories that come back", manifest.memories_returned),
        ("Memories lost", manifest.memories_lost),
        ("Edits reverted", manifest.edits_reverted),
        ("Pins undone", manifest.pins_undone),
    ):
        print(f"{heading}: {len(memories)}", file=stdout)
        for memory in memories:
            suffix = (
                ""
                if memory.candidate_revision is None
                else f" (revision {memory.current_revision} -> {memory.candidate_revision})"
            )
            print(f"  - {memory.label} [{memory.memory_id}]{suffix}", file=stdout)
    print("Event counts (current -> restored, delta):", file=stdout)
    for count in manifest.event_counts:
        print(
            f"  - {count.table}: {count.current} -> {count.candidate} "
            f"({count.candidate - count.current:+d})",
            file=stdout,
        )


def _human_bytes(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.1f} {unit}"
        amount /= 1024
    raise AssertionError("unreachable")


def _warn_if_low_disk(home: Path, *, stdout: TextIO) -> None:
    if local_storage_snapshot(home).low_disk:
        print(
            "Warning: Free disk space is low. Osimos will continue; run `osimos doctor` "
            "for details.",
            file=stdout,
        )


def _write_config(config: OsimosConfig, *, attaching: bool = False, new_key: bool = False) -> None:
    config.home.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(config.home, 0o700)
    values = {
        "OSIMOS_CONFIG_VERSION": _CONFIG_VERSION,
        "OSIMOS_HOME": str(config.home.resolve()),
        "PRINCIPAL_ID": config.principal_id,
        "OSIMOS_PALACE_MODE": config.palace_mode,
        "OSIMOS_PALACE_NAME": config.palace_name,
        "SPINE_URL": config.spine_url,
        "OPENROUTER_API_KEY": config.openrouter_api_key,
        "SPINE_TOKEN": config.spine_token,
        "OSIMOS_PORT": str(config.daemon_port),
        "OSIMOS_TARGETS": json.dumps(config.targets),
        "OSIMOS_BACKUP_GENERATIONS": str(config.backup_generations),
        "OSIMOS_TRANSCRIPT_BACKUP": "true" if config.transcript_backup else "false",
        "MACHINE_ID": config.machine_id,
        "OSIMOS_LOCAL_MODEL": config.local_model,
        "OSIMOS_LOCAL_EMBEDDING_MODEL": config.local_embedding_model,
        "OSIMOS_LOCAL_MODEL_URL": config.local_model_url,
    }
    if attaching:
        # Preserve provider credentials, other settings and comments exactly as the owner left them.
        keys = (
            "OSIMOS_PALACE_MODE",
            "OSIMOS_PALACE_NAME",
            "SPINE_URL",
            "SPINE_TOKEN",
            "OSIMOS_TRANSCRIPT_BACKUP",
        )
        values = {key: values[key] for key in keys}
        if new_key:
            values["OPENROUTER_API_KEY"] = config.openrouter_api_key
    if config.palace_mode == "local":
        values.update(
            OSIMOS_DB_PASSWORD=config.database_password,
            OSIMOS_POSTGRES_PORT=str(config.postgres_port),
            OSIMOS_POSTGRES_VOLUME=config.active_postgres_volume,
            OSIMOS_COMPOSE_PROJECT=config.compose_project,
            OSIMOS_VOLUME_EXTERNAL="true"
            if config.compose_project.startswith("nocturne")
            else "false",
        )
    content = "".join(f"{name}={json.dumps(value)}\n" for name, value in values.items())
    if attaching:
        kept = [
            line
            for line in config.path.read_text().splitlines()
            if line.partition("=")[0].strip() not in values
        ]
        content = "\n".join([*kept, content])
    _atomic_write_config(config.path, content)


def _atomic_write_config(path: Path, content: str) -> None:
    """Replace one private config durably without exposing a partial write."""

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    descriptor, temporary_name = tempfile.mkstemp(prefix=".env.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if temporary.exists():
            temporary.unlink()


def _upgrade_v1_config(path: Path) -> None:
    """Apply the sole enacted config transition while retaining all secret lines."""

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    version_lines = [
        index for index, line in enumerate(lines) if line.startswith("OSIMOS_CONFIG_VERSION=")
    ]
    if len(version_lines) != 1:
        raise OnboardingError("Osimos config has an invalid version field.")
    lines[version_lines[0]] = 'OSIMOS_CONFIG_VERSION="2"\n'
    lines.append(f"OSIMOS_BACKUP_GENERATIONS={json.dumps(str(_DEFAULT_BACKUP_GENERATIONS))}\n")
    _atomic_write_config(path, "".join(lines))


def _upgrade_v2_config(path: Path, home: Path) -> None:
    """Add the preserving active-volume pointer required for side-by-side restore."""

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    version_lines = [
        index for index, line in enumerate(lines) if line.startswith("OSIMOS_CONFIG_VERSION=")
    ]
    if len(version_lines) != 1:
        raise OnboardingError("Osimos config has an invalid version field.")
    if any(line.startswith("OSIMOS_POSTGRES_VOLUME=") for line in lines):
        raise OnboardingError("Osimos version 2 config has an unexpected volume field.")
    lines[version_lines[0]] = 'OSIMOS_CONFIG_VERSION="3"\n'
    lines.append(f"OSIMOS_POSTGRES_VOLUME={json.dumps(_default_postgres_volume(home))}\n")
    _atomic_write_config(path, "".join(lines))


def _upgrade_v3_config(path: Path) -> None:
    """Make the formerly implicit local Palace mode explicit without changing secrets."""

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    version_lines = [
        index for index, line in enumerate(lines) if line.startswith("OSIMOS_CONFIG_VERSION=")
    ]
    if len(version_lines) != 1:
        raise OnboardingError("Osimos config has an invalid version field.")
    if any(line.startswith(("OSIMOS_PALACE_MODE=", "SPINE_URL=")) for line in lines):
        raise OnboardingError("Osimos version 3 config has unexpected Palace fields.")
    lines[version_lines[0]] = 'OSIMOS_CONFIG_VERSION="4"\n'
    lines.append('OSIMOS_PALACE_MODE="local"\n')
    lines.append(f"SPINE_URL={json.dumps(SPINE_URL)}\n")
    _atomic_write_config(path, "".join(lines))


def _upgrade_v4_config(path: Path) -> None:
    """Add the owner-controlled transcript backup choice, preserving opt-in."""

    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    version_lines = [
        index for index, line in enumerate(lines) if line.startswith("OSIMOS_CONFIG_VERSION=")
    ]
    if len(version_lines) != 1:
        raise OnboardingError("Osimos config has an invalid version field.")
    if any(line.startswith("OSIMOS_TRANSCRIPT_BACKUP=") for line in lines):
        raise OnboardingError("Osimos version 4 config has an unexpected transcript field.")
    lines[version_lines[0]] = 'OSIMOS_CONFIG_VERSION="5"\n'
    lines.append('OSIMOS_TRANSCRIPT_BACKUP="false"\n')
    _atomic_write_config(path, "".join(lines))


def set_transcript_backup(config: OsimosConfig, enabled: bool) -> OsimosConfig:
    """Atomically persist the settings-gear transcript choice."""

    lines = config.path.read_text(encoding="utf-8").splitlines(keepends=True)
    matches = [
        index for index, line in enumerate(lines) if line.startswith("OSIMOS_TRANSCRIPT_BACKUP=")
    ]
    if len(matches) != 1:
        raise OnboardingError("Osimos config has an invalid transcript backup field.")
    lines[matches[0]] = f"OSIMOS_TRANSCRIPT_BACKUP={json.dumps('true' if enabled else 'false')}\n"
    _atomic_write_config(config.path, "".join(lines))
    return load_config(home=config.home)


def _set_active_postgres_volume(config: OsimosConfig, volume: str) -> OsimosConfig:
    _parse_postgres_volume(volume, config.compose_project)
    lines = config.path.read_text(encoding="utf-8").splitlines(keepends=True)
    matches = [
        index for index, line in enumerate(lines) if line.startswith("OSIMOS_POSTGRES_VOLUME=")
    ]
    if len(matches) != 1:
        raise OnboardingError("Osimos config has an invalid database volume field.")
    lines[matches[0]] = f"OSIMOS_POSTGRES_VOLUME={json.dumps(volume)}\n"
    _atomic_write_config(config.path, "".join(lines))
    return load_config(home=config.home)


def _parse_config(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not raw or raw.startswith("#"):
            continue
        name, separator, encoded = raw.partition("=")
        if not separator or not name.isidentifier() or name in values:
            raise OnboardingError(f"Invalid config line {line_number}.")
        try:
            value = json.loads(encoded)
        except json.JSONDecodeError as exc:
            raise OnboardingError(f"Invalid config value on line {line_number}.") from exc
        if not isinstance(value, str):
            raise OnboardingError(f"Config value on line {line_number} must be a string.")
        values[name] = value
    return values


def _parse_bool(value: str, name: str) -> bool:
    if value == "true":
        return True
    if value == "false":
        return False
    raise OnboardingError(f"{name} must be true or false.")


def _gcloud_json(arguments: list[str], environ: Mapping[str, str]) -> object:
    try:
        completed = subprocess.run(
            ["gcloud", *arguments, "--format=json"],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
            env=dict(environ),
        )
        return json.loads(completed.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise OnboardingError(
            "Google Cloud discovery could not safely read your account. Run `gcloud auth list` "
            "and `gcloud config get project`, fix the reported problem, then retry."
        ) from exc


def _discover_cloud_palace(
    environ: Mapping[str, str], remote: str | None = None
) -> tuple[str, str, str] | None:
    """Return one unambiguous owner Palace using read-only ambient gcloud state."""

    if shutil.which("gcloud") is None:
        return None
    if any(
        environ.get(name, "").strip()
        for name in (
            "GOOGLE_APPLICATION_CREDENTIALS",
            "CLOUDSDK_AUTH_ACCESS_TOKEN",
            "CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE",
        )
    ):
        raise OnboardingError(
            "Palace discovery refuses credential overrides. Clear the Google credential "
            "override and use one signed-in gcloud owner account."
        )
    accounts = _gcloud_json(["auth", "list", "--filter=status:ACTIVE"], environ)
    if accounts == []:
        return None
    if not isinstance(accounts, list) or len(accounts) != 1:
        raise OnboardingError(
            "Palace discovery needs exactly one active gcloud owner account. Run `gcloud auth "
            "list` and select one account, then retry."
        )
    account = accounts[0]
    if not isinstance(account, dict) or not isinstance(account.get("account"), str):
        raise OnboardingError("Palace discovery received an unreadable gcloud account response.")
    if account["account"].endswith(".gserviceaccount.com"):
        raise OnboardingError(
            "Palace discovery requires a signed-in human owner, not a service account. "
            "Run `gcloud auth login`, select that account, then retry."
        )
    # M3EX-24: a Cloud Run URL names the project number that serves it; search that
    # project, not whatever project gcloud happens to have active.
    wanted = _parse_remote_url(remote) if remote else None
    served_by = re.fullmatch(r"https://[a-z0-9-]+-(\d+)\.[a-z0-9-]+\.run\.app", wanted or "")
    if served_by:
        try:
            described = _gcloud_json(["projects", "describe", served_by.group(1)], environ)
        except OnboardingError:
            return None
        project_result = described.get("projectId") if isinstance(described, dict) else None
    else:
        project_result = _gcloud_json(["config", "get", "project"], environ)
    project = project_result if isinstance(project_result, str) else None
    if project is None or not project.strip():
        raise OnboardingError(
            "Palace discovery needs one active gcloud project. Run `gcloud config set project "
            "PROJECT_ID`, then retry."
        )
    try:
        services = _gcloud_json(
            ["run", "services", "list", "--project", project, "--platform=managed"], environ
        )
    except OnboardingError:
        return None
    if not isinstance(services, list):
        raise OnboardingError("Palace discovery received an unreadable Cloud Run response.")
    matches: list[tuple[str, str]] = []
    for service in services:
        if not isinstance(service, dict):
            continue
        metadata = service.get("metadata")
        status_value = service.get("status")
        if not isinstance(metadata, dict) or not isinstance(status_value, dict):
            continue
        name = metadata.get("name")
        if not isinstance(name, str) or not name.endswith("-spine"):
            continue
        labels = metadata.get("labels")
        url = status_value.get("url")
        region = labels.get("cloud.googleapis.com/location") if isinstance(labels, dict) else None
        if not isinstance(url, str) or not isinstance(region, str) or not region.strip():
            raise OnboardingError("Palace discovery found a malformed Cloud Run service.")
        if wanted is not None:
            annotations = metadata.get("annotations")
            try:
                aliases = json.loads(annotations.get("run.googleapis.com/urls", "[]"))
            except (AttributeError, TypeError, ValueError):
                aliases = []
            if wanted not in {url.rstrip("/"), *(aliases if isinstance(aliases, list) else [])}:
                continue
            url = wanted
        try:
            matches.append((region, _parse_remote_url(url)))
        except OnboardingError as exc:
            raise OnboardingError("Palace discovery found a malformed Cloud Run service.") from exc
    if not matches:
        return None
    if len(matches) != 1:
        return None
    return project, matches[0][0], matches[0][1]


def _read_discovered_palace_token(project: str, environ: Mapping[str, str]) -> str:
    try:
        completed = subprocess.run(
            [
                "gcloud",
                "secrets",
                "versions",
                "access",
                "latest",
                "--secret=spine-token",
                "--project",
                project,
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
            env=dict(environ),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OnboardingError(
            "Your Palace was selected, but its access token could not be read. Confirm Secret "
            "Manager access with gcloud, then retry."
        ) from exc
    token = completed.stdout.strip()
    if not token:
        raise OnboardingError("Your Palace access token secret is empty.")
    return token


def _palace_json(
    config: OsimosConfig,
    path: str,
    *,
    stdout: TextIO = sys.stdout,
) -> object:
    request = urllib.request.Request(
        f"{config.spine_url.rstrip('/')}/{path.lstrip('/')}",
        headers={"Authorization": f"Bearer {config.spine_token}"},
    )
    return _read_palace_json(
        request,
        stdout=stdout,
        failure_message=(
            "Conversation backup could not reach the Palace transcript service. Update the "
            "Palace if offered, then run `osimos doctor` and try again."
        ),
    )


def _restore_transcripts_from_palace(
    config: OsimosConfig,
    *,
    stdout: TextIO = sys.stdout,
) -> int:
    if not config.transcript_backup:
        return 0
    journal = TranscriptJournal(config.home / "transcripts")
    if journal.has_local_history():
        return 0
    payload = _palace_json(
        config,
        f"/v1/transcripts?principal_id={quote(config.principal_id, safe='')}",
        stdout=stdout,
    )
    if not isinstance(payload, dict) or not isinstance(payload.get("records"), list):
        raise OnboardingError("The Palace returned an unreadable transcript backup.")
    records: list[JournalCloudRecord] = []
    outside_threads: set[str] = set()
    try:
        for raw in payload["records"]:
            if not isinstance(raw, dict):
                raise ValueError
            line = json.loads(raw["journal_line"])
            if not isinstance(line, dict):
                raise ValueError
            host = line.get("host")
            thread_id = str(uuid.UUID(raw["thread_id"]))
            if host and host != "harness":
                outside_threads.add(thread_id)
            records.append(
                JournalCloudRecord(
                    thread_id=thread_id,
                    sequence=int(raw["sequence"]),
                    journal_line=raw["journal_line"],
                    sha256=raw["sha256"],
                )
            )
    except (KeyError, TypeError, ValueError) as exc:
        raise OnboardingError("The Palace returned an unreadable transcript backup.") from exc
    try:
        records = [row for row in records if row.thread_id not in outside_threads]
        restored_rows = journal.restore_cloud_records(tuple(records))
    except OSError as exc:
        raise OnboardingError(
            "Conversation restore could not finish. The Palace keeps your backup. "
            "Run `osimos up` again to retry."
        ) from exc
    except TranscriptJournalUnavailable as exc:
        raise OnboardingError(str(exc)) from exc
    if restored_rows:
        count = len({record.thread_id for record in records})
        noun = "conversation" if count == 1 else "conversations"
        try:
            latest = max(
                datetime.fromisoformat(json.loads(record.journal_line)["captured_at"]).astimezone(
                    UTC
                )
                for record in records
            ).astimezone()
            date = f"{latest:%b} {latest.day}, {latest.year}"
            clock = latest.strftime("%I:%M %p").lstrip("0")
            coverage = (
                f"The latest save was {date} at {clock}. "
                "Anything written later on your other machine was not backed up."
            )
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            coverage = "The backup does not say when the latest save was."
        print(f"Restored {count} {noun} from your Palace. {coverage}", file=stdout, flush=True)
    return restored_rows


def _print_transcript_backup_status(config: OsimosConfig, *, stdout: TextIO) -> None:
    try:
        payload = _palace_json(
            config,
            f"/v1/transcripts/status?principal_id={quote(config.principal_id, safe='')}",
            stdout=stdout,
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("record_count"), int):
            raise OnboardingError("The Palace returned an unreadable transcript status.")
        print(f"Palace transcript records: {payload['record_count']}", file=stdout)
    except OnboardingError:
        print(
            "Palace transcript records: waiting — check Palace reachability and run "
            "`osimos doctor` again.",
            file=stdout,
        )


def _require_command(command: str) -> None:
    if shutil.which(command) is None:
        if command == "docker":
            remedy = "Install Docker Desktop or Colima first"
        elif command == "gcloud":
            remedy = "Install the Google Cloud CLI and sign in first"
        else:
            remedy = f"Install {command} first"
        raise OnboardingError(f"{command} is required. {remedy}, then run the command again.")


def _daemon_preflight(config: OsimosConfig) -> DaemonPreflight:
    """Inspect every local daemon startup dependency without mutating it."""

    if _existing_osimos(config.local_url):
        try:
            with urllib.request.urlopen(f"{config.local_url}/v1/identity", timeout=0.5) as response:
                identity = json.loads(response.read())
            matches = identity.get("principal_id") == config.principal_id and identity.get(
                "home"
            ) == str(config.home.resolve())
        except (OSError, ValueError, AttributeError):
            matches = False
        if not matches:
            return DaemonPreflight(
                existing=False,
                web_assets="served by another Osimos daemon",
                port=f"{config.daemon_port} belongs to a different or unidentified home",
                toolchain="already running",
                failures=(
                    f"Another Osimos identity is running on port {config.daemon_port}. "
                    "Use that daemon's home or a separate port for verification.",
                ),
            )
        pid = identity.get("pid")
        return DaemonPreflight(
            existing=True,
            web_assets=f"served by {config.principal_id} at {config.home}",
            port=f"{config.daemon_port} is owned by the running Osimos daemon",
            toolchain="already running",
            failures=(),
            memory_bytes=current_rss_bytes(pid) if isinstance(pid, int) else None,
        )

    from harness.packaged import inspect_runtime_web_assets

    assets = inspect_runtime_web_assets()
    failures: list[str] = []
    if assets.ready:
        web_assets = f"ready at {assets.path}"
    elif assets.buildable:
        web_assets = "buildable with npm at startup"
    else:
        web_assets = "not ready"
        failures.append(
            assets.refusal
            or "Osimos's web app is unavailable; reinstall Osimos, then run `osimos up`."
        )

    if _port_available(config.daemon_port):
        port = f"{config.daemon_port} is available"
    else:
        port = f"{config.daemon_port} is occupied by another process"
        failures.append(
            f"Port {config.daemon_port} is occupied by another process; "
            "stop that process, then run `osimos up` again."
        )

    if config.palace_mode == "local":
        if shutil.which("docker") is None:
            toolchain = "Docker is unavailable"
            failures.append(
                "docker is required. Install Docker Desktop or Colima first, then run "
                "`osimos up` again."
            )
        else:
            toolchain = "Docker is available"
    else:
        toolchain = "no local Palace toolchain is required"

    return DaemonPreflight(
        existing=False,
        web_assets=web_assets,
        port=port,
        toolchain=toolchain,
        failures=tuple(failures),
    )


def require_writable_working_folder() -> None:
    folder = Path.cwd()
    try:
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as exc:
        raise OnboardingError(
            f"Working folder is not writable: {folder}. Start Osimos in a writable folder."
        ) from exc


def _require_writable_journal(home: Path) -> None:
    """Prove the mandatory journal before starting either Palace rung."""

    try:
        TranscriptJournal(home / "transcripts")
    except TranscriptJournalUnavailable as exc:
        raise OnboardingError(str(exc)) from exc


def _print_daemon_preflight(preflight: DaemonPreflight, *, stdout: TextIO) -> None:
    print(f"Web app: {preflight.web_assets}", file=stdout)
    print(f"Port: {preflight.port}", file=stdout)
    print(f"Startup toolchain: {preflight.toolchain}", file=stdout)
    used = "not running" if preflight.memory_bytes is None else _human_bytes(preflight.memory_bytes)
    print(f"Osimos memory: {used}; {_memory_threshold_text()}", file=stdout)
    if preflight.memory_bytes is not None and preflight.memory_bytes > memory_threshold_bytes():
        print(f"Warning: {_MEMORY_WARNING}", file=stdout)
    for failure in preflight.failures:
        print(f"Problem: {failure}", file=stdout)


_MEMORY_WARNING = (
    "Osimos is using more memory than its threshold. Stop it with Ctrl-C and run "
    "`osimos up` again to release it."
)


def _memory_threshold_text() -> str:
    return (
        f"warning above {_human_bytes(memory_threshold_bytes())} "
        f"({MEMORY_THRESHOLD_SHARE:.0%} of this machine's {_human_bytes(system_memory_bytes())})"
    )


def _port_available(port: int) -> bool:
    try:
        with socket.socket() as reservation:
            reservation.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            reservation.bind(("127.0.0.1", port))
    except OSError:
        return False
    return True


def _existing_osimos(url: str = LOCAL_URL) -> bool:
    request = urllib.request.Request(f"{url}/openapi.json")
    try:
        with urllib.request.urlopen(request, timeout=0.5) as response:
            payload = json.loads(response.read())
    except (OSError, ValueError, urllib.error.HTTPError, urllib.error.URLError):
        return False
    info = payload.get("info") if isinstance(payload, Mapping) else None
    return isinstance(info, Mapping) and info.get("title") in {"OSIMOS", "NOCTURNE"}


def _parse_port(value: str, name: str = "OSIMOS_POSTGRES_PORT") -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise OnboardingError(f"{name} must be an integer.") from exc
    if not 1 <= port <= 65535:
        raise OnboardingError(f"{name} must be between 1 and 65535.")
    return port


def _parse_backup_generations(value: str) -> int:
    try:
        generations = int(value)
    except ValueError as exc:
        raise OnboardingError("OSIMOS_BACKUP_GENERATIONS must be an integer.") from exc
    if not 1 <= generations <= 50:
        raise OnboardingError("OSIMOS_BACKUP_GENERATIONS must be between 1 and 50.")
    return generations


def _parse_palace_mode(value: str) -> str:
    if value not in {"local", "remote", "standalone"}:
        raise OnboardingError("OSIMOS_PALACE_MODE must be local, remote or standalone.")
    return value


def _parse_remote_url(value: str | None) -> str:
    candidate = "" if value is None else value.strip().rstrip("/")
    parsed = urlsplit(candidate)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise OnboardingError("Remote Palace URL must be an http(s) service origin.")
    return candidate


def _require_local_palace(config: OsimosConfig, *, operation: str) -> None:
    if config.palace_mode != "local":
        raise OnboardingError(f"{operation} is available only for a local Palace.")


def _default_postgres_volume(home: Path) -> str:
    return f"{_compose_project(home)}_osimos_postgres"


def _parse_postgres_volume(value: str, project: str) -> str:
    default = f"{project}_{project.split('-')[0]}_postgres"
    restore_prefix = f"{project}_restore_"
    suffix = value[len(restore_prefix) :] if value.startswith(restore_prefix) else ""
    if value != default and _LOWER_ULID_PATTERN.fullmatch(suffix) is None:
        raise OnboardingError("OSIMOS_POSTGRES_VOLUME is not managed by this Osimos home.")
    return value


def _service_reachable(url: str, *, token: str | None = None) -> bool:
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    try:
        urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=0.5).close()
    except urllib.error.HTTPError:
        return True
    except (OSError, urllib.error.URLError):
        return False
    return True


def _compose_project(home: Path, brand: str = "osimos") -> str:
    if home.resolve() == (Path.home() / f".{brand}").resolve():
        return brand
    suffix = hashlib.sha256(str(home.resolve()).encode()).hexdigest()[:8]
    return f"{brand}-{suffix}"


def _upgrade_database(database_url: str) -> None:
    from spine.db.migrate import upgrade_head

    upgrade_head(database_url)


def _run(command: list[str]) -> None:
    try:
        subprocess.run(command, check=True, env=compose_environment(command))
    except subprocess.CalledProcessError as exc:
        raise OnboardingError(f"Command failed: {' '.join(command[:3])}") from exc


def _start_service(
    factory: str,
    *,
    port: int,
    environment: Mapping[str, str],
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            factory,
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=dict(environment),
        text=True,
    )


def _wait_for_url(
    url: str,
    *,
    token: str | None = None,
    process: subprocess.Popen[str] | None = None,
    timeout: float = 30.0,
    stop_on_refusal: bool = False,
) -> None:
    deadline = time.monotonic() + timeout
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise OnboardingError(f"Service exited before becoming ready: {url}")
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=1.0
            ) as response:
                if response.status == 200:
                    return
        except urllib.error.HTTPError as exc:
            if stop_on_refusal and exc.code == 503:
                body = exc.read(4096).decode("utf-8", errors="replace")
                message = " ".join(body.split())
                if message:
                    raise OnboardingError(message) from exc
                raise OnboardingError(
                    "Osimos could not start its web app. Run `osimos doctor`, then try "
                    "`osimos up` again."
                ) from exc
        except (urllib.error.URLError, TimeoutError):
            pass
        time.sleep(0.2)
    raise OnboardingError(f"Timed out waiting for {url}")


def _open_browser(url: str, *, stdout: TextIO) -> None:
    if not webbrowser.open(url, new=2):
        print(f"Open {url} in a browser.", file=stdout)


def _interrupt(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


def _supervise(processes: tuple[subprocess.Popen[str], ...]) -> None:
    # F135 (M3EX-13): a SIGTERM stops Osimos the way Ctrl-C does, children included.
    signal.signal(signal.SIGTERM, _interrupt)
    checked, warned = time.monotonic(), False
    try:
        while True:
            for process in processes:
                return_code = process.poll()
                if return_code is not None:
                    raise OnboardingError(f"Osimos service exited with status {return_code}.")
            if time.monotonic() - checked >= 60:
                # FL-166 (M3HW): say once when the daemon (always last) passes its threshold.
                checked = time.monotonic()
                used = current_rss_bytes(processes[-1].pid)
                over = used is not None and used > memory_threshold_bytes()
                if over and not warned:
                    print(
                        f"Warning: Osimos is using {_human_bytes(used)}; "
                        f"{_memory_threshold_text()}. {_MEMORY_WARNING}",
                        file=sys.stdout,
                    )
                warned = over
            time.sleep(0.25)
    except KeyboardInterrupt:
        return


def _stop_processes(processes: tuple[subprocess.Popen[str], ...]) -> None:
    # F135 (M3EX-13): a second Ctrl-C must not abandon the stop half-way.
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            if process.poll() is not None:
                continue
            try:
                process.wait(timeout=15)  # longer than the Symphony stop bound
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    finally:
        signal.signal(signal.SIGINT, previous)
