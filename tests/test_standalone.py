import importlib.util
import io
import json
import sys

import pytest

from harness import __version__
from harness.cli import main
from harness.config import HarnessSettings
from harness.daemon import create_dev_app
from harness.onboarding import OnboardingError


@pytest.mark.parametrize("legacy", [None, "elbow", "floor:25", "slope:1", "budget:1"])
def test_judge_choice_survives_chat_edits_and_refused_saves(tmp_path, legacy):
    """A-021 / SD-139: signing a Symphony must reach its judges on fresh and upgraded homes."""
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    path = tmp_path / "model-policies.json"
    if legacy:
        path.write_text(json.dumps({"judge": legacy}))
    settings = HarnessSettings(osimos_home=tmp_path, openai_api_key=SecretStr("test"))
    with TestClient(create_dev_app(settings=settings)) as client:
        url = "/v1/model-policies"
        loaded = client.get(url).json()
        assert loaded["policies"]["judge"] == "max"
        assert bool(loaded["policy_errors"].get("judge")) == bool(legacy)
        assert client.put(f"{url}/chat", json={"policy": "floor:30"}).is_success
        saved = path.read_bytes()
        assert json.loads(saved).get("judge") == legacy
        for refused in ("elbow", "floor:30", "slope:1", "budget:1"):
            assert client.put(f"{url}/judge", json={"policy": refused}).status_code == 422
            assert path.read_bytes() == saved
        assert client.get(url).json()["policies"] == {
            "chat": "floor:30",
            "subagent": "floor:30",
            "judge": "max",
        }
        for accepted in ("max", "pinned:openai:gpt-4o-mini"):
            assert client.put(f"{url}/judge", json={"policy": accepted}).is_success
            assert client.get(url).json()["policy_errors"] == {}
            assert json.loads(path.read_bytes())["judge"] == accepted
    with TestClient(
        create_dev_app(
            settings=HarnessSettings(osimos_home=tmp_path, openai_api_key=SecretStr("test"))
        )
    ) as restarted:
        pin = "pinned:openai:gpt-4o-mini"
        for banned, expected in ((False, pin), (True, "max"), (False, pin)):
            assert restarted.put(
                "/v1/model-bans", json={"target": "model:openai:gpt-4o-mini", "banned": banned}
            ).is_success
            assert restarted.get(url).json()["policies"]["judge"] == expected
            assert json.loads(path.read_bytes())["judge"] == pin


@pytest.mark.parametrize("source", ["environment", "file"])
@pytest.mark.parametrize(
    "policy", ["not-a-policy", "pinned:", "", "pinned:subscription:codex", "pinned:openai:gpt-4o"]
)
def test_unusable_judge_uses_max_without_overwriting_its_source(
    tmp_path, monkeypatch, source, policy
):
    """A-021 / SD-139: an unusable judge setting must not stop Settings or a signed Symphony."""
    from fastapi.testclient import TestClient

    path = tmp_path / "model-policies.json"
    if source == "file":
        path.write_text(json.dumps({"judge": policy}))
    else:
        monkeypatch.setenv("MODEL_POLICY_JUDGE", policy)
    saved = path.read_bytes() if path.exists() else None
    settings = HarnessSettings(osimos_home=tmp_path, openai_api_key=None)
    with TestClient(create_dev_app(settings=settings)) as client:
        response = client.get("/v1/model-policies")
        assert response.is_success
        assert (
            response.json()["policies"]["judge"] == settings.effective_model_policy_judge == "max"
        )
        assert response.json()["policy_errors"] == {
            "judge": "Your judge policy cannot be used for a Symphony. Using Max."
        }
        assert client.put("/v1/model-policies/judge", json={"policy": policy}).status_code == 422
        assert (path.read_bytes() if path.exists() else None) == saved


@pytest.mark.parametrize("mode", ["local", "remote"])
@pytest.mark.parametrize("uv_tool", [False, True])
def test_missing_memory_refuses_configured_home_before_profile_upgrade(
    tmp_path, monkeypatch, mode, uv_tool
):
    """SD-178 / P4.1 protects an existing Palace profile across a bare Harness upgrade."""
    profile = tmp_path / "env"
    original = f'OSIMOS_CONFIG_VERSION="5"\nOSIMOS_PALACE_MODE="{mode}"\n'
    profile.write_text(original)
    profile.chmod(0o600)
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    real_find = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name: None if name == "spine" else real_find(name)
    )
    prefix = tmp_path / "venv"
    prefix.mkdir()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    if uv_tool:
        (prefix / "uv-receipt.toml").touch()
    remedy = (
        f"uv tool install 'osimos-harness[memory]=={__version__}'"
        if uv_tool
        else f"pipx inject osimos-harness 'osimos-memory=={__version__}'"
    )
    error = io.StringIO()
    assert main(["up", "--no-open"], stderr=error) == 2
    assert len(error.getvalue().splitlines()) == 1 and remedy in error.getvalue()
    doctor_error, output = io.StringIO(), io.StringIO()
    assert main(["doctor"], stderr=doctor_error, stdout=output) == 2
    assert doctor_error.getvalue() == error.getvalue() and not output.getvalue()
    with pytest.raises(OnboardingError) as refused:
        create_dev_app(settings=HarnessSettings(osimos_home=tmp_path))
    assert remedy in str(refused.value)
    assert set(tmp_path.iterdir()) == {profile, prefix} and profile.read_text() == original


def test_tokenless_daemon_starts_without_palace_workers(tmp_path, monkeypatch):
    """SD-178 / P4.1 keeps a missing Memory installation from blocking the chat loop."""
    from fastapi.testclient import TestClient

    monkeypatch.delenv("SPINE_TOKEN", raising=False)
    with TestClient(create_dev_app(settings=HarnessSettings(osimos_home=tmp_path))) as client:
        assert client.get("/v1/capabilities").json()["memory"] is False
        policies = client.get("/v1/model-policies").json()
        assert set(policies["policies"]) == {"chat", "subagent", "judge"}
        assert "curator" not in str(policies) and "extractor" not in str(policies)
        for role in ("curator", "extractor"):
            assert (
                client.put(f"/v1/model-policies/{role}", json={"policy": "elbow"}).status_code
                == 404
            )
    assert not (tmp_path / "local-copy.sqlite3").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "instructions", ["", "Keep {messages}, {budget} and unmatched } verbatim."]
)
async def test_standalone_compaction_summarizes_with_chat_model_and_keeps_tail(
    tmp_path, instructions
):
    """SD-178 / SPEC D.2 153 keeps summary and recent history when Memory is absent."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import RunUsage

    from harness.pydantic_harness_adapter import CompactionPolicy, MemoryCompaction
    from harness.transcript import TranscriptJournal
    from tests.test_agent_runtime import RecordingEmitter, context

    prompts = []

    def summarize(messages, info):
        prompts.append(str(messages))
        return ModelResponse([TextPart("The old notebook is checked.")])

    journal = TranscriptJournal(tmp_path / "transcripts")
    policy = (
        CompactionPolicy(instructions=instructions, manual_instructions=True)
        if instructions
        else None
    )
    compactor = MemoryCompaction(
        None, RecordingEmitter(), window=1024, journal=journal, policy=policy
    )
    history = [
        ModelRequest([UserPromptPart("Old notebook. " * 150)]),
        ModelResponse([TextPart("Checked. " * 100)]),
        ModelRequest([UserPromptPart("Keep this recent question.")]),
    ]
    shortened = await compactor.manual(
        history, model=FunctionModel(summarize), deps=context(), usage=RunUsage()
    )
    assert len(prompts) == 1 and "Old notebook" in prompts[0]
    assert instructions in prompts[0] and "Key decisions" in prompts[0]
    assert "The old notebook is checked." in str(shortened) and history[-1] in shortened
    assert compactor.completed


@pytest.mark.asyncio
async def test_standalone_turn_and_remember_use_only_the_chat_model():
    """SD-178 / P4.1 keeps ordinary chat usable and refuses memory commands locally."""
    from pydantic_ai.models.function import FunctionModel

    from harness.agent import HarnessAgent
    from harness.agent_runtime import PydanticAITurnRunner
    from harness.memory_gate import MemoryGateTurnRunner
    from tests.test_agent_runtime import RecordingEmitter, context, settings

    requests = []

    async def respond(messages, info):
        requests.append(messages)
        yield "Recorded standalone reply."

    def factory(_):
        return context()

    agent = HarnessAgent(
        settings(osimos_palace_mode="standalone"), model=FunctionModel(stream_function=respond)
    )
    runner = MemoryGateTurnRunner(
        PydanticAITurnRunner(agent, factory), None, factory, model_context_tokens=32768
    )
    for prompt, expected in (
        ("Hello", "Recorded standalone reply."),
        ("/remember this", "Connect Memory to use /remember."),
    ):
        emit = RecordingEmitter()
        await runner.run(
            thread_id=str(context().thread_id), prompt=prompt, message_history=(), emit=emit
        )
        assert "".join(emit.texts) == expected
    assert len(requests) == 1 and "<memory_system>" not in str(requests)


@pytest.mark.usefixtures("memory_package")
@pytest.mark.parametrize("offline", [True, False])
def test_attach_remote_to_existing_standalone_home(tmp_path, monkeypatch, offline):
    """SD-178 / P4.1 keeps home identity and refuses offline remote attachment."""
    from harness import onboarding

    monkeypatch.setattr(onboarding, "_ensure_tool_runtimes", lambda *a, **kw: None)
    env = {"OPENROUTER_API_KEY": "fixture", "SPINE_TOKEN": "fixture-palace"}
    path = onboarding.init_osimos(home=tmp_path, environ=env, no_memory=True, offline=offline)
    before = onboarding.load_config(home=tmp_path)
    original = path.read_bytes()
    options = dict(
        home=tmp_path, remote="http://127.0.0.1:12481", environ=env, prompt=lambda _: "n"
    )
    if offline:
        with pytest.raises(OnboardingError, match="Offline mode needs a local Palace"):
            onboarding.init_osimos(**options)
        assert path.read_bytes() == original
    else:
        onboarding.init_osimos(**options)
        after = onboarding.load_config(home=tmp_path)
        assert after.palace_mode == "remote" and after.spine_url == options["remote"]
        assert (after.machine_id, after.principal_id, after.openrouter_api_key) == (
            before.machine_id,
            before.principal_id,
            before.openrouter_api_key,
        )


@pytest.mark.usefixtures("memory_package")
def test_local_attachment_saves_the_requested_provider_key(tmp_path, monkeypatch):
    """SD-178 / P4.1 keeps the provider key accepted during local Palace attachment."""
    from harness import onboarding

    monkeypatch.setattr(onboarding, "_ensure_tool_runtimes", lambda *a, **kw: None)
    profile = onboarding.init_osimos(
        home=tmp_path, environ={"OPENROUTER_API_KEY": "original"}, no_memory=True
    )
    profile.write_text(profile.read_text().replace('"original"', '""'))
    onboarding.init_osimos(
        home=tmp_path,
        with_memory=True,
        environ={},
        prompt=lambda question: "new-key" if question.startswith("OpenRouter") else "n",
    )
    assert onboarding.load_config(home=tmp_path).openrouter_api_key == "new-key"


def test_whitespace_memory_token_is_absent_and_real_token_is_trimmed():
    """SD-178 / P4.1 gives the daemon and workers the same decision for blank credentials."""
    assert HarnessSettings(spine_token="  \t").spine_token is None
    assert HarnessSettings(spine_token="  token ").spine_token.get_secret_value() == "token"


@pytest.mark.asyncio
async def test_standalone_saved_daily_limit_pauses_before_provider_call(tmp_path):
    """SD-178 / SPEC B.6 keeps an existing daily spend limit enforceable without the Palace."""
    import asyncio
    from decimal import Decimal

    from harness.spend_walls import SpendLimits, SpendWalls
    from tests.test_agent_runtime import RecordingEmitter

    path = tmp_path / "spend-walls.json"
    path.write_text(SpendLimits(day_usd=Decimal("1")).model_dump_json())
    walls = SpendWalls(path, None, None)
    emitter = RecordingEmitter()
    with walls.bind(emitter.run_id, emitter):
        task = asyncio.create_task(walls.check_current())
        await asyncio.sleep(0)
        assert not task.done() and "Connect Memory" in emitter.events[0]["reason"]
        await walls.configure(SpendLimits())
        await asyncio.wait_for(task, 1)


@pytest.mark.usefixtures("memory_package")
def test_with_memory_attaches_local_even_with_an_ambient_remote(tmp_path, monkeypatch):
    """SD-178 / P4.1 lets the owner attach local Memory to the same standalone home."""
    from harness import onboarding

    monkeypatch.setattr(onboarding, "_ensure_tool_runtimes", lambda *a, **kw: None)
    values = {"OPENROUTER_API_KEY": "fixture-only", "SPINE_URL": "http://remote.invalid"}
    onboarding.init_osimos(home=tmp_path, environ=values, no_memory=True)
    profile = tmp_path / "env"
    with profile.open("a") as handle:
        handle.write('CHAT_MODEL="openai:fixture-saved"\n')
    before = onboarding.load_config(home=tmp_path)
    onboarding.init_osimos(home=tmp_path, environ=values, with_memory=True, prompt=lambda _: "n")
    after = onboarding.load_config(home=tmp_path)
    assert 'CHAT_MODEL="openai:fixture-saved"' in profile.read_text()
    assert after.palace_mode == "local" and after.spine_url == onboarding.SPINE_URL
    assert (after.machine_id, after.principal_id, after.openrouter_api_key) == (
        before.machine_id,
        before.principal_id,
        before.openrouter_api_key,
    )
