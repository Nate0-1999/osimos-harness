from __future__ import annotations

import hashlib
import io
import json
import stat
import time
import urllib.error
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

import pytest

from harness import onboarding
from harness.deploy import DeployError
from harness.transcript import TranscriptJournal


@pytest.fixture(autouse=True)
def _ready_browser_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit onboarding tests do not download Playwright's browser payload."""

    monkeypatch.setattr(onboarding, "browser_runtime_is_ready", lambda _home: True)
    monkeypatch.setattr(onboarding, "ensure_browser_runtime", lambda home: home / "tools")
    which = onboarding.shutil.which
    monkeypatch.setattr(
        onboarding.shutil, "which", lambda name: None if name == "gcloud" else which(name)
    )
    monkeypatch.setenv("SPINE_TOKEN", "remote-bearer")


class _HealthResponse:
    def __enter__(self) -> _HealthResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return b"health"


class _PrivateVersionTripwire(dict[str, object]):
    def _guard(self, key: object) -> None:
        if key in {"schema_version", "version"}:
            pytest.fail(f"client compatibility read private {key}")

    def __contains__(self, key: object) -> bool:
        self._guard(key)
        return super().__contains__(key)

    def __getitem__(self, key: str) -> object:
        self._guard(key)
        return super().__getitem__(key)

    def get(self, key: str, default: object = None) -> object:
        self._guard(key)
        return super().get(key, default)


def _stub_remote_health(monkeypatch: pytest.MonkeyPatch, payload: dict[str, object]) -> None:
    monkeypatch.setattr(onboarding.json, "loads", lambda raw: payload)
    monkeypatch.setattr(
        onboarding.urllib.request,
        "urlopen",
        lambda request, timeout: (
            pytest.fail(f"unexpected health timeout {timeout}")
            if timeout != onboarding.PALACE_PROBE_TIMEOUT_SECONDS
            else _HealthResponse()
        ),
    )


def test_palace_cold_health_retries_once_with_warming_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC D.2 112 requires the PALACE-COLD lifecycle row to recover from one
    slow first health response while telling the owner why startup is still working.
    """

    timeouts: list[float] = []

    def urlopen(request: object, timeout: float) -> _HealthResponse:
        timeouts.append(timeout)
        if len(timeouts) == 1:
            raise TimeoutError("scale-to-zero cold start")
        return _HealthResponse()

    monkeypatch.setattr(onboarding.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(onboarding.json, "loads", lambda raw: {"api_contract_version": "0.1.7"})
    output = io.StringIO()

    assert (
        onboarding._remote_api_contract_version(
            "https://spine.example.test",
            "token",
            stdout=output,
        )
        == "0.1.7"
    )
    assert timeouts == [
        onboarding.PALACE_PROBE_TIMEOUT_SECONDS,
        onboarding.PALACE_COLD_PROBE_TIMEOUT_SECONDS,
    ]
    assert output.getvalue() == f"{onboarding.PALACE_WARMING_LINE}\n"


def test_palace_cold_transcript_read_uses_the_same_single_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC D.2 112 requires every Palace probe call site to share the bounded
    PALACE-COLD retry instead of leaving transcript resurrection single-shot.
    """

    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="key",
        spine_token="token",
        database_password="password",
        machine_id="machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )
    timeouts: list[float] = []

    def urlopen(request: object, timeout: float) -> _HealthResponse:
        timeouts.append(timeout)
        if len(timeouts) == 1:
            raise ConnectionError("cold connection")
        return _HealthResponse()

    monkeypatch.setattr(onboarding.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(onboarding.json, "loads", lambda raw: {"record_count": 3})
    output = io.StringIO()

    assert onboarding._palace_json(config, "/v1/transcripts/status", stdout=output) == {
        "record_count": 3
    }
    assert timeouts == [
        onboarding.PALACE_PROBE_TIMEOUT_SECONDS,
        onboarding.PALACE_COLD_PROBE_TIMEOUT_SECONDS,
    ]
    assert output.getvalue() == f"{onboarding.PALACE_WARMING_LINE}\n"


def test_dead_palace_refuses_after_exactly_one_cold_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC D.2 112 keeps a truly dead Palace bounded: one warm-up retry, then
    the existing plain health remedy rather than an unbounded startup wait.
    """

    timeouts: list[float] = []

    def urlopen(request: object, timeout: float) -> _HealthResponse:
        timeouts.append(timeout)
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(onboarding.urllib.request, "urlopen", urlopen)
    output = io.StringIO()

    with pytest.raises(onboarding.OnboardingError) as caught:
        onboarding._remote_api_contract_version(
            "https://spine.example.test",
            "token",
            stdout=output,
        )

    assert str(caught.value) == (
        "The remote Palace API contract could not be read; check its health and try again."
    )
    assert timeouts == [
        onboarding.PALACE_PROBE_TIMEOUT_SECONDS,
        onboarding.PALACE_COLD_PROBE_TIMEOUT_SECONDS,
    ]
    assert output.getvalue() == f"{onboarding.PALACE_WARMING_LINE}\n"


def _ready_preflight() -> onboarding.DaemonPreflight:
    return onboarding.DaemonPreflight(
        existing=False,
        web_assets="ready",
        port="available",
        toolchain="not required",
        failures=(),
    )


def _initialized(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> onboarding.OsimosConfig:
    monkeypatch.setenv("OPENROUTER_API_KEY", "private-openrouter-key")
    onboarding.init_osimos(home=tmp_path, prompt=lambda _: "n", stdout=io.StringIO())
    return onboarding.load_config(home=tmp_path)


@pytest.mark.usefixtures("memory_package")
def test_remote_memory_viewer_opens_without_model_credentials(tmp_path, monkeypatch):
    """ADR-019 / M8MS4: connecting a viewer to an existing Palace needs no model account."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    onboarding.init_osimos(home=tmp_path, remote="http://127.0.0.1:18104", prompt=lambda _: "")
    config = onboarding.load_config(home=tmp_path)
    assert config.palace_mode == "remote" and not config.openrouter_api_key


@pytest.mark.usefixtures("memory_package")
def test_init_prompts_once_and_generates_private_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019 and A-057 are defended by verifying that init asks the backup choice and
    generates private config;
    this prevents drift in the private local owner onboarding contract.
    """
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    prompts: list[str] = []
    output = io.StringIO()

    path = onboarding.init_osimos(
        home=tmp_path,
        prompt=lambda message: (
            prompts.append(message)
            or ("one-owner-secret" if message == "OpenRouter API key: " else "n")
        ),
        stdout=output,
    )
    config = onboarding.load_config(home=tmp_path)

    assert prompts == [
        "OpenRouter API key: ",
        "Back up conversation transcripts to cloud? [y/N] ",
    ]
    assert config.openrouter_api_key == "one-owner-secret"
    assert config.spine_token != config.database_password
    assert config.machine_id.startswith("osimos-")
    assert config.process_environment()["AGENT_ID"] == "osimos"
    assert config.transcript_backup is False
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "one-owner-secret" not in output.getvalue()
    assert config.spine_token not in output.getvalue()
    assert config.database_password not in output.getvalue()


@pytest.mark.usefixtures("memory_package")
def test_init_persists_the_a057_transcript_backup_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A-057 makes transcript backup an explicit, default-off owner choice."""

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    monkeypatch.setattr(onboarding.shutil, "which", lambda _: None)

    onboarding.init_osimos(
        home=tmp_path,
        prompt=lambda message: "yes" if "Back up conversation" in message else "",
        stdout=io.StringIO(),
    )

    config = onboarding.load_config(home=tmp_path)
    assert config.transcript_backup is True
    assert config.process_environment({})["OSIMOS_TRANSCRIPT_BACKUP"] == "true"


def test_a057_discovery_accepts_only_one_spine_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-057 finds one owner Palace without remembering or mutating cloud state."""

    monkeypatch.setattr(onboarding.shutil, "which", lambda _: "/usr/bin/gcloud")

    def result(arguments: list[str], environ) -> object:
        del environ
        if arguments[:2] == ["auth", "list"]:
            return [{"account": "owner@example.test"}]
        if arguments[:3] == ["config", "get", "project"]:
            return "owner-project"
        return [
            {
                "metadata": {
                    "name": "nocturne-spine",
                    "labels": {"cloud.googleapis.com/location": "us-central1"},
                },
                "status": {"url": "https://spine.example.test"},
            }
        ]

    monkeypatch.setattr(onboarding, "_gcloud_json", result)
    assert onboarding._discover_cloud_palace({}) == (
        "owner-project",
        "us-central1",
        "https://spine.example.test",
    )


def test_remote_url_is_found_in_the_project_that_serves_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M3EX-24 / P4: `init --remote` searches the URL's own project, not gcloud's active one."""

    monkeypatch.setattr(onboarding.shutil, "which", lambda _: "/usr/bin/gcloud")
    remote = "https://owner-spine-123456789.us-central1.run.app"
    searched: list[str] = []

    def result(arguments: list[str], environ) -> object:
        del environ
        if arguments[:2] == ["auth", "list"]:
            return [{"account": "owner@example.test"}]
        if arguments[:3] == ["config", "get", "project"]:
            return "another-project"
        if arguments[:2] == ["projects", "describe"]:
            return {"projectId": "owner-project", "projectNumber": arguments[2]}
        searched.append(arguments[arguments.index("--project") + 1])
        return [
            {
                "metadata": {
                    "name": name,
                    "labels": {"cloud.googleapis.com/location": "us-central1"},
                    "annotations": {"run.googleapis.com/urls": json.dumps(urls)},
                },
                "status": {"url": urls[-1]},
            }
            for name, urls in (
                ("owner-spine", [remote, "https://owner-spine-hash-uc.a.run.app"]),
                ("other-spine", ["https://other-spine-hash-uc.a.run.app"]),
            )
        ]

    monkeypatch.setattr(onboarding, "_gcloud_json", result)
    assert onboarding._discover_cloud_palace({}, remote) == ("owner-project", "us-central1", remote)
    assert searched == ["owner-project"]


def test_yes_no_questions_are_visible_and_no_terminal_answers_no(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M3EX-24 / P4: y/N is typed in the open; a missing terminal is a no, never an EOFError."""

    asked: list[str] = []
    monkeypatch.setattr("builtins.input", lambda question: asked.append(question) or "y")
    monkeypatch.setattr(onboarding.getpass, "getpass", lambda question: pytest.fail(question))
    assert onboarding._terminal_prompt("Back up conversation transcripts? [y/N] ") == "y"
    assert asked == ["Back up conversation transcripts? [y/N] "]

    def closed(question: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    monkeypatch.setattr(onboarding.getpass, "getpass", closed)
    assert onboarding._terminal_prompt("Back up conversation transcripts? [y/N] ") == ""
    assert onboarding._terminal_prompt("OpenRouter API key: ") == ""


def test_a057_discovery_without_an_active_gcloud_session_stays_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-057 leaves ordinary init local when no owner gcloud session is available."""

    monkeypatch.setattr(onboarding.shutil, "which", lambda _: "/usr/bin/gcloud")
    monkeypatch.setattr(onboarding, "_gcloud_json", lambda arguments, environ: [])

    assert onboarding._discover_cloud_palace({}) is None


@pytest.fixture
def chicago_time(monkeypatch: pytest.MonkeyPatch):
    try:
        with monkeypatch.context() as patch:
            patch.setenv("TZ", "America/Chicago")
            time.tzset()
            yield
    finally:
        time.tzset()


@pytest.mark.parametrize(
    ("count", "older_at", "newest_at"),
    [
        (0, "2026-12-02T04:05:00+02:00", "2026-12-01T21:42:00-06:00"),
        (1, "2026-12-02T04:05:00+02:00", "2026-12-01T21:42:00-06:00"),
        (2, "2026-12-02T04:05:00+02:00", "2026-12-01T21:42:00-06:00"),
        pytest.param(1, "2026-12-02T16:05:00+14:00", "2026-12-02T17:42:00+14:00", id="utc+14"),
    ],
)
def test_a057_fresh_home_restores_palace_transcripts_before_daemon(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    chicago_time,
    count: int,
    older_at: str,
    newest_at: str,
) -> None:
    """A-057: the restore notice must describe only what survived background backup."""

    newest = datetime.fromisoformat(newest_at)
    older = datetime.fromisoformat(older_at)
    times = iter([older, newest, older, older])
    source = TranscriptJournal(tmp_path / "source", clock=lambda: next(times))
    for i in range(count):
        thread_id = f"00000000-0000-4000-8000-{i:012d}"
        source.append_message(
            thread_id,
            {"message_id": "root", "role": "user", "content": "resurrect", "state": "complete"},
            parent_id=None,
        )
        source.append_archive(thread_id)
    records = source.cloud_records()
    # SD-177: this backed-up hook session belongs to the viewer, even with no local chat.
    outside = "abcdef00-0000-4000-9000-000000000051"
    line = json.dumps({"thread_id": outside, "captured_at": newest_at, "host": "codex"})
    hook_record = {
        "thread_id": outside.upper().replace("-", "") if count else outside.upper(),
        "sequence": 1,
        "journal_line": line,
        "sha256": hashlib.sha256(line.encode()).hexdigest(),
    }
    config = onboarding.OsimosConfig(
        home=tmp_path / "fresh",
        openrouter_api_key="key",
        spine_token="token",
        database_password="password",
        machine_id="machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
        transcript_backup=True,
    )
    monkeypatch.setattr(
        onboarding,
        "_palace_json",
        lambda candidate, path, **kwargs: {
            "principal_id": "local",
            "records": [hook_record]
            + [
                {
                    **asdict(record),
                    "received_at": "2026-08-14T12:00:00Z",
                }
                for record in records
            ],
        },
    )

    output = io.StringIO()
    destination = TranscriptJournal(config.home / "transcripts")
    destination.path_for_thread("fragment").with_suffix(".jsonl.incomplete-old").write_bytes(b"{")
    assert onboarding._restore_transcripts_from_palace(config, stdout=output) == len(records)
    restored = TranscriptJournal(config.home / "transcripts")
    assert restored.cloud_records() == records
    if not count:
        assert output.getvalue() == ""
        return
    noun = "conversation" if count == 1 else "conversations"
    assert output.getvalue() == (
        f"Restored {count} {noun} from your Palace. The latest save was Dec 1, 2026 at 9:42 PM. "
        "Anything written later on your other machine was not backed up.\n"
    )

    monkeypatch.setattr(
        onboarding,
        "_palace_json",
        lambda candidate, path, **kwargs: pytest.fail("existing journal must never be overwritten"),
    )
    output = io.StringIO()
    assert onboarding._restore_transcripts_from_palace(config, stdout=output) == 0
    assert output.getvalue() == ""


@pytest.mark.usefixtures("memory_package")
def test_init_uses_environment_secret_and_existing_config_is_inert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019 is defended by verifying that init uses environment secret and existing config
    is inert; this prevents drift in the private local owner onboarding contract.
    """
    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")

    prompts: list[str] = []

    def backup_prompt(message: str) -> str:
        prompts.append(message)
        return "n"

    first = onboarding.init_osimos(
        home=tmp_path,
        prompt=backup_prompt,
        stdout=io.StringIO(),
    )
    original = first.read_bytes()
    second = onboarding.init_osimos(
        home=tmp_path,
        prompt=lambda _: pytest.fail("existing config must not prompt"),
        stdout=io.StringIO(),
    )

    assert second == first
    assert prompts == ["Back up conversation transcripts to cloud? [y/N] "]
    assert first.read_bytes() == original


@pytest.mark.usefixtures("memory_package")
def test_remote_init_uses_supplied_access_without_a_third_secret_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019 / FL-162 never asks the user for a Palace token."""

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    prompts: list[str] = []

    onboarding.init_osimos(
        home=tmp_path,
        remote="https://spine.example.test/",
        prompt=lambda message: (
            prompts.append(message)
            or ("remote-bearer" if message == "Your Palace access token: " else "n")
        ),
        stdout=io.StringIO(),
    )
    config = onboarding.load_config(home=tmp_path)

    assert prompts == [
        "Back up conversation transcripts to cloud? [y/N] ",
    ]
    assert config.palace_mode == "remote"
    assert config.spine_url == "https://spine.example.test"
    assert config.spine_token == "remote-bearer"
    environment = config.process_environment({})
    assert environment["SPINE_URL"] == config.spine_url
    assert "SPINE_DATABASE_URL" not in environment
    assert "OSIMOS_POSTGRES_VOLUME" not in environment


@pytest.mark.parametrize(
    "remote",
    ["", "spine.example.test", "https://user:secret@spine.example.test", "https://x/y"],
)
@pytest.mark.usefixtures("memory_package")
def test_remote_init_rejects_values_that_are_not_service_origins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: str
) -> None:
    """ADR-019 keeps remote setup bounded to one explicit Palace service origin."""

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    with pytest.raises(onboarding.OnboardingError, match="service origin"):
        onboarding.init_osimos(home=tmp_path, remote=remote, stdout=io.StringIO())


def test_load_rejects_group_or_world_readable_secret_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019 is defended by verifying that load rejects group or world readable secret file;
    this prevents drift in the private local owner onboarding contract.
    """
    config = _initialized(tmp_path, monkeypatch)
    config.path.chmod(0o640)

    with pytest.raises(onboarding.OnboardingError, match="insecure config permissions"):
        onboarding.load_config(home=tmp_path)


def test_process_environment_keeps_services_on_the_initialized_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019 is defended by verifying that process environment keeps services on the
    initialized home; this prevents drift in the private local owner onboarding contract.
    """
    config = _initialized(tmp_path, monkeypatch)

    environment = config.process_environment({})

    assert environment["OSIMOS_HOME"] == str(tmp_path)


@pytest.mark.usefixtures("memory_package")
def test_up_orders_container_migration_services_and_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A-042 places a verified receipt before migration while ADR-019 preserves startup order."""
    config = _initialized(tmp_path, monkeypatch)
    events: list[object] = []
    monkeypatch.setattr(onboarding, "_daemon_preflight", lambda candidate: _ready_preflight())

    class Process:
        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            events.append("terminate")

        def wait(self, timeout: int) -> int:
            del timeout
            return 0

    monkeypatch.setattr(onboarding, "_require_command", lambda command: events.append(command))
    monkeypatch.setattr(onboarding, "_run", lambda command: events.append(tuple(command)))
    monkeypatch.setattr(
        onboarding,
        "_upgrade_database",
        lambda database_url: events.append(("migrate", database_url)),
    )
    monkeypatch.setattr(
        onboarding,
        "create_local_backup",
        lambda config, *, reason, stdout: events.append(("backup", reason, config.home)),
    )
    monkeypatch.setattr(
        onboarding,
        "_start_service",
        lambda factory, *, port, environment: (
            events.append(("start", factory, port, environment["SPINE_TOKEN"])),
            Process(),
        )[1],
    )
    monkeypatch.setattr(
        onboarding,
        "_wait_for_url",
        lambda url, **kwargs: events.append(("wait", url, kwargs.get("token"))),
    )
    monkeypatch.setattr(onboarding, "_supervise", lambda processes: events.append("supervise"))
    monkeypatch.setattr(
        onboarding,
        "_stop_processes",
        lambda processes: events.append(("stop", len(processes))),
    )
    monkeypatch.setattr(
        onboarding,
        "_open_browser",
        lambda url, *, stdout: events.append(("browser", url)),
    )

    assert onboarding.up_osimos(home=tmp_path, stdout=io.StringIO()) == 0

    docker_commands = [
        event for event in events if isinstance(event, tuple) and event[0] == "docker"
    ]
    assert any("pull" in command and "postgres" in command for command in docker_commands)
    assert any("up" in command and "--wait" in command for command in docker_commands)
    assert all("npm" not in command for command in docker_commands)
    migrate_index = next(index for index, event in enumerate(events) if event[0] == "migrate")
    backup_index = events.index(("backup", "pre_migration", config.home))
    spine_index = events.index(("start", "spine.main:create_app", 8000, config.spine_token))
    harness_index = events.index(("start", "harness.packaged:create_app", 8765, config.spine_token))
    assert backup_index < migrate_index < spine_index < harness_index
    assert ("browser", onboarding.LOCAL_URL) in events
    assert events[-1] == ("stop", 2)


@pytest.mark.usefixtures("memory_package")
def test_remote_up_starts_only_the_daemon_and_opens_the_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019, A-056, M2Z9, and SPEC B.6 rule 12 keep a same-minor Palace
    prompt-free while remote mode starts only the Rack.
    """

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    events: list[object] = []
    monkeypatch.setattr(onboarding, "browser_runtime_is_ready", lambda _: False)
    monkeypatch.setattr(
        onboarding, "ensure_browser_runtime", lambda home: events.append(("tools", home))
    )
    onboarding.init_osimos(
        home=tmp_path,
        remote="https://spine.example.test",
        prompt=lambda _: "remote-bearer",
        stdout=io.StringIO(),
    )
    assert events == []
    path = tmp_path / "env"
    path.write_text(
        path.read_text().replace('OPENROUTER_API_KEY=""', 'OPENROUTER_API_KEY="fixture-key"')
    )
    monkeypatch.setattr(
        onboarding,
        "_remote_api_contract_version",
        lambda service_url, token, **kwargs: onboarding.API_CONTRACT_VERSION,
    )
    monkeypatch.setattr(onboarding, "_daemon_preflight", lambda config: _ready_preflight())

    class Process:
        def poll(self) -> None:
            return None

    monkeypatch.setattr(
        onboarding,
        "_require_command",
        lambda command: pytest.fail(f"remote startup required {command}"),
    )
    monkeypatch.setattr(
        onboarding,
        "_run",
        lambda command: pytest.fail(f"remote startup ran {command}"),
    )
    monkeypatch.setattr(
        onboarding,
        "_start_service",
        lambda factory, *, port, environment: (
            events.append(("start", factory, port, environment["SPINE_URL"])),
            Process(),
        )[1],
    )
    monkeypatch.setattr(
        onboarding,
        "_wait_for_url",
        lambda url, **kwargs: events.append(("wait", url, kwargs.get("token"))),
    )
    monkeypatch.setattr(
        onboarding, "_supervise", lambda processes: events.append(("supervise", len(processes)))
    )
    monkeypatch.setattr(
        onboarding, "_stop_processes", lambda processes: events.append(("stop", len(processes)))
    )
    monkeypatch.setattr(
        onboarding, "_open_browser", lambda url, *, stdout: events.append(("browser", url))
    )

    output = io.StringIO()
    assert (
        onboarding.up_osimos(
            home=tmp_path,
            prompt=lambda message: pytest.fail(f"compatible contract prompted: {message}"),
            stdout=output,
        )
        == 0
    )
    assert events == [
        ("tools", tmp_path),
        ("start", "harness.packaged:create_app", 8765, "https://spine.example.test"),
        ("wait", onboarding.LOCAL_URL, None),
        ("browser", onboarding.LOCAL_URL),
        ("supervise", 1),
        ("stop", 1),
    ]
    assert output.getvalue().splitlines()[0] == onboarding.PALACE_CHECKING_LINE


@pytest.mark.usefixtures("memory_package")
def test_remote_doctor_checks_spine_journal_and_disk_without_local_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-019, A-056, M2Z9, and SPEC B.6 rule 12 require remote doctor to report its
    skipped local checks and the same API-contract range used by up.
    """

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    onboarding.init_osimos(
        home=tmp_path,
        remote="https://spine.example.test",
        prompt=lambda _: "remote-bearer",
        stdout=io.StringIO(),
    )
    checks: list[tuple[str, str]] = []
    monkeypatch.setattr(
        onboarding,
        "_remote_api_contract_version",
        lambda service_url, token, **kwargs: (
            checks.append((service_url, token)),
            onboarding.API_CONTRACT_VERSION,
        )[1],
    )
    monkeypatch.setattr(onboarding, "_daemon_preflight", lambda config: _ready_preflight())
    output = io.StringIO()

    assert onboarding.doctor_osimos(home=tmp_path, stdout=output) == 0
    assert checks == [("https://spine.example.test", "remote-bearer")]
    rendered = output.getvalue()
    assert "Remote Palace: healthy" in rendered
    assert "Conversation journal:" in rendered
    assert "Disk:" in rendered
    assert (
        f"Palace API contract: {onboarding.API_CONTRACT_VERSION} (app supports >=0.1.0,<0.2.0)"
        in rendered
    )
    assert "Local database and backup checks are skipped for a remote Palace." in rendered


@pytest.mark.parametrize("available", [True, False])
def test_doctor_reports_observed_breaker_or_unverified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    available: bool,
) -> None:
    """SPEC D.2 / FL-149 must never claim a configured amount proves an armed breaker."""
    from harness.deploy import BreakerState, DeployTarget, GcloudDeployBackend

    target = DeployTarget(
        "ABCDEF-123456-789ABC", "billingAccounts/ABCDEF-123456-789ABC/budgets/test"
    )
    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="fixture",
        spine_token="fixture",
        database_password="fixture",
        machine_id="fixture",
        palace_mode="remote",
        spine_url="https://n8-memory-palace-spine-example.run.app",
    )
    monkeypatch.setattr(GcloudDeployBackend, "discover_target", lambda self: target)

    def observe(self: GcloudDeployBackend, observed_target: DeployTarget) -> BreakerState:
        assert observed_target == target
        if not available:
            raise DeployError("fixture cannot read breaker")
        return BreakerState.PARTIAL_OR_DRIFTED

    monkeypatch.setattr(GcloudDeployBackend, "observe_billing_breaker", observe)
    output = io.StringIO()
    onboarding._print_cloud_breaker(config, stdout=output)
    assert "GCP project: n8-memory-palace" in output.getvalue()
    assert ("USD 100/month" in output.getvalue()) is available
    assert ("not verified" in output.getvalue()) is not available
    if available:
        assert BreakerState.PARTIAL_OR_DRIFTED.value in output.getvalue()
    named = io.StringIO()
    onboarding._print_cloud_breaker(
        replace(config, spine_url="https://nocturne-palace-test-a-7wq3wmgcoq-uc.a.run.app"),
        stdout=named,
    )
    assert "GCP project: n8-memory-palace" in named.getvalue()
    unrelated = io.StringIO()
    onboarding._print_cloud_breaker(
        replace(config, spine_url="https://other.example"), stdout=unrelated
    )
    assert unrelated.getvalue() == ""


@pytest.mark.parametrize(("contract", "relation"), [("0.0.9", "older"), ("0.1.113", "compatible")])
@pytest.mark.usefixtures("memory_package")
def test_remote_up_automatically_updates_a_behind_palace_without_prompting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, contract, relation
) -> None:
    """SPEC B.6 / M3FR makes the guarded, backup-first Palace update automatic."""

    monkeypatch.setattr(onboarding, "API_CONTRACT_VERSION", "0.1.115")
    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )

    class Process:
        def poll(self) -> None:
            return None

    output = io.StringIO()
    probes: list[str] = []

    def palace_status(
        candidate: onboarding.OsimosConfig,
        *,
        stdout: io.StringIO,
    ) -> tuple[str, str]:
        assert output.getvalue() == f"{onboarding.PALACE_CHECKING_LINE}\n"
        probes.append("health")
        return contract, relation

    def release_guard(**kwargs: object) -> object:
        assert output.getvalue() == f"{onboarding.PALACE_CHECKING_LINE}\n"
        probes.append("guard")
        return type("Preflight", (), {"blocked": False})()

    monkeypatch.setattr(onboarding, "_wait_for_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(onboarding, "_remote_palace_status", palace_status)
    monkeypatch.setattr("harness.deploy.preflight_release_guard", release_guard)
    monkeypatch.setattr("harness.deploy.run_cloud_deploy", lambda **kwargs: probes.append("deploy"))
    monkeypatch.setattr(onboarding, "_start_service", lambda *args, **kwargs: Process())
    monkeypatch.setattr(onboarding, "_supervise", lambda processes: None)
    monkeypatch.setattr(onboarding, "_stop_processes", lambda processes: None)
    prompts: list[str] = []

    assert (
        onboarding._up_remote(
            config,
            open_browser=False,
            prompt=lambda message: prompts.append(message) or "no",
            stdout=output,
        )
        == 0
    )
    assert "Updating your Palace" in output.getvalue()
    assert "Osimos is running" in output.getvalue()
    assert output.getvalue().splitlines()[0] == onboarding.PALACE_CHECKING_LINE
    assert prompts == []
    assert probes == ["health", "guard", "deploy"]


def test_remote_up_acceptance_runs_full_deploy_with_the_same_consent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A-056, M2Z9, SPEC D.2 093, and SPEC B.6 rule 12 make an older-contract update
    one plain `osimos up` consent path.
    """

    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )

    class Process:
        def poll(self) -> None:
            return None

    deploy_calls: list[dict[str, object]] = []
    monkeypatch.setattr(onboarding, "_wait_for_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        onboarding,
        "_remote_palace_status",
        lambda config, **kwargs: ("0.0.9", "older"),
    )
    monkeypatch.setattr(
        "harness.deploy.preflight_release_guard",
        lambda **kwargs: type("Preflight", (), {"blocked": False})(),
    )
    monkeypatch.setattr(onboarding, "_start_service", lambda *args, **kwargs: Process())
    monkeypatch.setattr(onboarding, "_supervise", lambda processes: None)
    monkeypatch.setattr(onboarding, "_stop_processes", lambda processes: None)
    monkeypatch.setattr(
        "harness.deploy.run_cloud_deploy", lambda **kwargs: deploy_calls.append(kwargs)
    )

    assert (
        onboarding._up_remote(
            config,
            open_browser=False,
            prompt=lambda message: "yes",
            stdout=io.StringIO(),
        )
        == 0
    )
    assert deploy_calls == [
        {
            "dry_run": False,
            "openrouter_key": config.openrouter_api_key,
            "home": config.home,
        }
    ]


def test_remote_up_refuses_when_the_narrow_release_guard_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M2LC2, SPEC D.2 112, and B.6 rule 12 fail closed with the full dry-run
    remedy when the one startup guard fact cannot be observed.
    """

    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )
    monkeypatch.setattr(
        onboarding,
        "_remote_palace_status",
        lambda candidate, **kwargs: ("0.0.9", "older"),
    )
    monkeypatch.setattr(
        "harness.deploy.preflight_release_guard",
        lambda **kwargs: (_ for _ in ()).throw(DeployError("offline")),
    )
    monkeypatch.setattr(
        onboarding,
        "_start_service",
        lambda *args, **kwargs: pytest.fail("blocked deploy started the daemon"),
    )

    with pytest.raises(onboarding.OnboardingError) as error:
        onboarding._up_remote(
            config,
            open_browser=False,
            prompt=lambda message: pytest.fail(f"blocked deploy prompted: {message}"),
            stdout=io.StringIO(),
        )

    assert "update guard could not be checked" in str(error.value)
    assert "`osimos deploy --dry-run`" in str(error.value)
    assert "`osimos up` again" in str(error.value)


def test_remote_up_refuses_newer_contract_without_offering_a_downgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A-056, M2Z9, SPEC D.2 099, and SPEC B.6 rule 12 make newer-contract skew name
    the stale app plainly and refuse a Palace downgrade.
    """

    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )
    monkeypatch.setattr(
        onboarding,
        "_remote_palace_status",
        lambda config, **kwargs: ("0.2.0", "newer"),
    )

    with pytest.raises(onboarding.OnboardingError) as error:
        onboarding._up_remote(
            config,
            open_browser=False,
            prompt=lambda message: pytest.fail("reverse skew offered a deployment"),
            stdout=io.StringIO(),
        )

    assert str(error.value) == (
        "This Osimos app is older than your Palace. Upgrade Osimos, then run osimos up again."
    )
    assert "schema" not in str(error.value).lower()
    assert ">=" not in str(error.value)


@pytest.mark.parametrize(
    ("remote_contract", "relation"),
    [
        (None, "older"),
        ("0.0.9", "older"),
        ("0.1.0", "compatible"),
        ("0.1.9", "compatible"),
        ("0.2.0", "newer"),
        ("1.0.0", "newer"),
    ],
)
def test_api_contract_range_is_pre_one_same_minor_only(
    remote_contract: str | None, relation: str
) -> None:
    """M2Z9, A-055, and SPEC B.6 rule 12 bridge only absence, allow 0.1 patches, and
    explicitly withhold every minor-skew window, including at 1.0.
    """

    assert onboarding._api_contract_relation(remote_contract) == relation


def test_remote_contract_probe_never_reads_private_versions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M2Z9, A-055, and SPEC B.6 rule 12 make product and schema-only changes
    behaviorally invisible to the contract-aware client.
    """

    payload = _PrivateVersionTripwire(
        api_contract_version="0.1.8",
        schema_version="9999_fixture",
        version="9.9.9",
    )
    _stub_remote_health(monkeypatch, payload)

    remote = onboarding._remote_api_contract_version("https://spine.example.test", "token")

    assert remote == "0.1.8"
    assert onboarding._api_contract_relation(remote) == "compatible"


def test_remote_palace_status_is_exactly_one_health_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M2LC2, SPEC D.2 112, and B.6 rule 12 make Palace compatibility one
    authenticated health probe rather than a readiness request followed by the same read.
    """

    calls: list[tuple[str, str]] = []
    config = onboarding.OsimosConfig(
        home=Path("/tmp/osimos-m2lc2"),
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )
    monkeypatch.setattr(
        onboarding,
        "_remote_api_contract_version",
        lambda service_url, token, **kwargs: (
            calls.append((service_url, token)),
            "0.1.7",
        )[1],
    )
    monkeypatch.setattr(
        onboarding,
        "_wait_for_url",
        lambda *args, **kwargs: pytest.fail("status performed a second health request"),
    )

    assert onboarding._remote_palace_status(config) == ("0.1.7", "compatible")
    assert calls == [("https://spine.example.test", "palace-token")]


def test_absent_contract_member_is_the_only_legacy_update_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-055, M2Z9, and SPEC B.6 rule 12 map an absent contract member to older without
    consulting the health body's product or schema versions.
    """

    payload = _PrivateVersionTripwire(schema_version="0012", version="0.1.2")
    _stub_remote_health(monkeypatch, payload)

    remote = onboarding._remote_api_contract_version("https://spine.example.test", "token")

    assert remote is None
    assert onboarding._api_contract_relation(remote) == "older"


@pytest.mark.parametrize("declared_contract", [None, "", " 0.1.0", "0.1", 101])
def test_present_invalid_api_contract_refuses_before_prompt_or_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    declared_contract: object,
) -> None:
    """A-055, M2Z9, SPEC D.2 095, and SPEC B.6 rule 12 refuse every present malformed
    contract without offering deploy and name the Palace-update plus doctor remedy.
    """

    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )
    _stub_remote_health(monkeypatch, {"api_contract_version": declared_contract})
    monkeypatch.setattr(onboarding, "_wait_for_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        onboarding,
        "_start_service",
        lambda *args, **kwargs: pytest.fail("invalid contract started the daemon"),
    )

    with pytest.raises(onboarding.OnboardingError) as error:
        onboarding._up_remote(
            config,
            open_browser=False,
            prompt=lambda message: pytest.fail(f"invalid contract prompted: {message}"),
            stdout=io.StringIO(),
        )

    assert "invalid API contract version" in str(error.value)
    assert "Update the Palace software" in str(error.value)
    assert "`osimos doctor` again" in str(error.value)


@pytest.mark.parametrize(
    ("remote_contract", "relation", "exit_code", "message"),
    [
        ("0.0.9", "older", 1, "complete the automatic update"),
        ("0.2.0", "newer", 2, "This Osimos app is older than your Palace"),
    ],
)
@pytest.mark.usefixtures("memory_package")
def test_remote_doctor_matches_up_contract_skew_decisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    remote_contract: str,
    relation: str,
    exit_code: int,
    message: str,
) -> None:
    """A-056, M2Z9, SPEC D.2 099, and SPEC B.6 rule 12 require doctor and up to share
    the contract-only update or refusal decision.
    """

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    onboarding.init_osimos(
        home=tmp_path,
        remote="https://spine.example.test",
        prompt=lambda _: "remote-bearer",
        stdout=io.StringIO(),
    )
    monkeypatch.setattr(
        onboarding,
        "_daemon_preflight",
        lambda config: _ready_preflight(),
    )
    monkeypatch.setattr(
        onboarding,
        "_remote_palace_status",
        lambda config, **kwargs: (remote_contract, relation),
    )
    output = io.StringIO()

    assert onboarding.doctor_osimos(home=tmp_path, stdout=output) == exit_code
    assert message in output.getvalue()


def test_remote_doctor_reports_malformed_contract_without_calling_palace_unreachable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-055, M2Z9, and SPEC B.6 rule 12 keep a reachable malformed-contract Palace
    reachable while doctor reports the exact fail-closed update remedy.
    """

    config = onboarding.OsimosConfig(
        home=tmp_path,
        openrouter_api_key="openrouter-fixture",
        spine_token="palace-token",
        database_password="unused-local-password",
        machine_id="fixture-machine",
        palace_mode="remote",
        spine_url="https://spine.example.test",
    )
    monkeypatch.setattr(onboarding, "_wait_for_url", lambda *args, **kwargs: None)
    _stub_remote_health(monkeypatch, {"api_contract_version": None})
    output = io.StringIO()

    assert onboarding._doctor_remote(config, preflight=_ready_preflight(), stdout=output) == 2
    rendered = output.getvalue()
    assert "Remote Palace: healthy" in rendered
    assert "Palace API contract: invalid" in rendered
    assert "Update the Palace software" in rendered
    assert "`osimos doctor` again" in rendered
    assert "Remote Palace is unreachable" not in rendered


def test_up_adopts_an_existing_osimos_without_starting_a_second_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC D.2 099 makes an occupied Osimos port an ordinary adopt-existing path."""

    _initialized(tmp_path, monkeypatch)
    preflight = onboarding.DaemonPreflight(
        existing=True,
        web_assets="served",
        port="owned by Osimos",
        toolchain="already running",
        failures=(),
    )
    monkeypatch.setattr(onboarding, "_daemon_preflight", lambda config: preflight)
    monkeypatch.setattr(
        onboarding,
        "_start_service",
        lambda *args, **kwargs: pytest.fail("adoption started another daemon"),
    )
    opened: list[str] = []
    monkeypatch.setattr(onboarding, "_open_browser", lambda url, *, stdout: opened.append(url))
    output = io.StringIO()

    assert onboarding.up_osimos(home=tmp_path, stdout=output) == 0
    assert "already running" in output.getvalue()
    assert opened == [onboarding.LOCAL_URL]


@pytest.mark.usefixtures("memory_package")
def test_up_and_doctor_share_every_daemon_preflight_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC D.2 099 requires doctor's startup dependency checks to be an up superset."""

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    onboarding.init_osimos(
        home=tmp_path,
        remote="https://spine.example.test",
        prompt=lambda _: "remote-bearer",
        stdout=io.StringIO(),
    )
    refusal = (
        "Port 8765 is occupied by another process; stop that process, then run `osimos up` again."
    )
    preflight = onboarding.DaemonPreflight(
        existing=False,
        web_assets="ready",
        port="occupied",
        toolchain="ready",
        failures=(refusal,),
    )
    monkeypatch.setattr(onboarding, "_daemon_preflight", lambda config: preflight)
    monkeypatch.setattr(
        onboarding,
        "_remote_palace_status",
        lambda config, **kwargs: ("0.1.0", "compatible"),
    )

    with pytest.raises(onboarding.OnboardingError, match="Port 8765"):
        onboarding.up_osimos(home=tmp_path, stdout=io.StringIO())
    output = io.StringIO()
    assert onboarding.doctor_osimos(home=tmp_path, stdout=output) == 2
    assert f"Problem: {refusal}" in output.getvalue()


def test_up_refuses_a_read_only_journal_before_starting_services(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F030, ADR-016, and B.6 rule 12 require the owner command to state the journal remedy
    before any service starts; this prevents a generic child-process failure after startup.
    """
    _initialized(tmp_path, monkeypatch)
    transcript_root = tmp_path / "transcripts"
    transcript_root.mkdir(mode=0o500)
    monkeypatch.setattr(
        onboarding,
        "_daemon_preflight",
        lambda config: onboarding.DaemonPreflight(
            existing=False,
            web_assets="ready",
            port="available",
            toolchain="ready",
            failures=(),
        ),
    )
    monkeypatch.setattr(
        onboarding,
        "_start_service",
        lambda *args, **kwargs: pytest.fail("journal refusal started a service"),
    )

    try:
        with pytest.raises(onboarding.OnboardingError) as raised:
            onboarding.up_osimos(home=tmp_path, stdout=io.StringIO())
    finally:
        transcript_root.chmod(0o700)

    assert "Conversation journal is not writable" in str(raised.value)
    assert "Fix that directory's permissions" in str(raised.value)
    assert "`osimos up`" in str(raised.value)


@pytest.mark.usefixtures("memory_package")
def test_remote_backup_uses_the_verified_owner_cloud_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC D.2 099 makes Rung 2 backup a verified on-demand Cloud SQL backup."""

    monkeypatch.setenv("OPENROUTER_API_KEY", "environment-secret")
    onboarding.init_osimos(
        home=tmp_path,
        remote="https://spine.example.test",
        prompt=lambda _: "remote-bearer",
        stdout=io.StringIO(),
    )
    receipt = tmp_path / "cloud-backups" / "manual.json"
    commands: list[str] = []
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(onboarding, "_require_command", commands.append)
    monkeypatch.setattr(
        "harness.deploy.create_owner_cloud_backup",
        lambda **kwargs: calls.append(kwargs) or receipt,
    )
    output = io.StringIO()

    assert onboarding.backup_osimos(home=tmp_path, stdout=output) == receipt
    assert commands == ["gcloud"]
    assert calls == [{"openrouter_key": "environment-secret", "home": tmp_path}]
    assert "Cloud SQL backup verified" in output.getvalue()


def test_start_refuses_read_only_working_folder(tmp_path, monkeypatch) -> None:
    """P2.4 / FL-166: a writable home does not make a read-only working folder usable."""
    folder = tmp_path / "project"
    folder.mkdir()
    folder.chmod(0o500)
    monkeypatch.chdir(folder)
    try:
        with pytest.raises(onboarding.OnboardingError, match="Working folder is not writable"):
            onboarding.require_writable_working_folder()
    finally:
        folder.chmod(0o700)


def test_open_requires_reachability_before_launching_browser(tmp_path, monkeypatch) -> None:
    """SPEC D.2 099 opens only a daemon identified as Osimos."""
    events: list[str] = []
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("OSIMOS_PORT", "8837")
    onboarding.init_osimos(home=tmp_path, prompt=lambda _: "n", stdout=io.StringIO())
    config = onboarding.load_config(home=tmp_path)
    checked = []
    monkeypatch.setattr(onboarding, "_existing_osimos", lambda url: checked.append(url) or True)
    monkeypatch.setattr(
        onboarding.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(
            json.dumps({"principal_id": config.principal_id, "home": str(tmp_path)}).encode()
        ),
    )
    monkeypatch.setattr(
        onboarding,
        "_open_browser",
        lambda url, *, stdout: events.append(f"open:{url}"),
    )

    assert onboarding.open_osimos(home=tmp_path, stdout=io.StringIO()) == 0
    assert checked == ["http://127.0.0.1:8837"]
    assert events == ["open:http://127.0.0.1:8837"]


def test_open_on_a_down_daemon_names_the_one_startup_remedy(tmp_path, monkeypatch) -> None:
    """SPEC D.2 099 and 095 require the down-daemon refusal to name its next action."""

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    onboarding.init_osimos(home=tmp_path, prompt=lambda _: "n", stdout=io.StringIO())
    monkeypatch.setattr(onboarding, "_existing_osimos", lambda _url: False)
    with pytest.raises(onboarding.OnboardingError) as error:
        onboarding.open_osimos(home=tmp_path, stdout=io.StringIO())

    assert str(error.value) == "Osimos isn't running — run `osimos up`."


def test_readiness_stops_on_the_first_plain_web_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """SPEC D.2 095 prevents a permanent 503 from becoming a wall of readiness polling."""

    calls = 0

    def refuse(request, timeout):
        nonlocal calls
        del timeout
        calls += 1
        raise urllib.error.HTTPError(
            request.full_url,
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b"Osimos's web app is missing. Install Node.js, then run the web build."),
        )

    monkeypatch.setattr(onboarding.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(
        onboarding.time,
        "sleep",
        lambda _: pytest.fail("a permanent refusal must not be polled again"),
    )

    with pytest.raises(onboarding.OnboardingError) as error:
        onboarding._wait_for_url(onboarding.LOCAL_URL, stop_on_refusal=True)

    assert calls == 1
    assert str(error.value) == (
        "Osimos's web app is missing. Install Node.js, then run the web build."
    )


@pytest.mark.parametrize("fault", ["kill", "full"])
def test_interrupted_restore_reopens_with_every_conversation(tmp_path, monkeypatch, fault):
    """A-057: a process death or a failed disk write must never publish partial history."""
    import multiprocessing
    import os

    source = TranscriptJournal(tmp_path / "source")
    for thread in range(3):
        source.append_message(
            f"00000000-0000-4000-8000-{thread:012d}",
            {"message_id": "one", "role": "user", "content": "hello", "state": "complete"},
            parent_id=None,
        )
    records = source.cloud_records()
    config = onboarding.OsimosConfig(
        home=tmp_path / "home",
        openrouter_api_key="fixture",
        spine_token="fixture",
        database_password="fixture",
        machine_id="fixture",
        transcript_backup=True,
    )
    monkeypatch.setattr(
        onboarding,
        "_palace_json",
        lambda *a, **kw: {
            "records": [asdict(row) for row in records],
        },
    )
    original = Path.open
    opened = 0

    def interrupt(path, mode="r", *args, **kwargs):
        nonlocal opened
        stream = original(path, mode, *args, **kwargs)
        if mode == "xb" and path.suffix == ".jsonl":
            opened += 1
            if opened == 2:
                stream.write(b"{")
                stream.close()
                if fault == "kill":
                    os._exit(137)
                raise OSError(28, "disk full")
        return stream

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", interrupt)
        if fault == "kill":
            child = multiprocessing.get_context("fork").Process(
                target=onboarding._restore_transcripts_from_palace,
                args=(config,),
            )
            child.start()
            child.join(10)
            assert child.exitcode == 137
        else:
            with pytest.raises(onboarding.OnboardingError, match="(?i)restore|restor"):
                onboarding._restore_transcripts_from_palace(config)
    journal = TranscriptJournal(config.home / "transcripts")
    assert journal.cloud_records() == ()
    assert onboarding._restore_transcripts_from_palace(config) == len(records)
    assert journal.cloud_records() == records
