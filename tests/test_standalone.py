import importlib.util
import io

import pytest

from harness import __version__
from harness.cli import main
from harness.config import HarnessSettings
from harness.daemon import create_dev_app
from harness.onboarding import OnboardingError


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_missing_memory_refuses_configured_home_before_profile_upgrade(tmp_path, monkeypatch, mode):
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
    remedy = f"pipx inject osimos-harness 'osimos-memory=={__version__}'"
    error = io.StringIO()
    assert main(["up", "--no-open"], stderr=error) == 2
    assert len(error.getvalue().splitlines()) == 1 and remedy in error.getvalue()
    with pytest.raises(OnboardingError) as refused:
        create_dev_app(settings=HarnessSettings(osimos_home=tmp_path))
    assert remedy in str(refused.value)
    assert list(tmp_path.iterdir()) == [profile] and profile.read_text() == original


def test_tokenless_daemon_starts_without_palace_workers(tmp_path, monkeypatch):
    """SD-178 / P4.1 keeps a missing Memory installation from blocking the chat loop."""
    from fastapi.testclient import TestClient

    monkeypatch.delenv("SPINE_TOKEN", raising=False)
    with TestClient(create_dev_app(settings=HarnessSettings(osimos_home=tmp_path))) as client:
        assert client.get("/v1/capabilities").json()["memory"] is False
        assert "curator" not in client.get("/v1/model-policies").json()["policies"]
    assert not (tmp_path / "local-copy.sqlite3").exists()


@pytest.mark.asyncio
async def test_standalone_compaction_summarizes_with_chat_model_and_keeps_tail(tmp_path):
    """SD-178 / SPEC D.2 153 keeps summary and recent history when Memory is absent."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import RunUsage

    from harness.pydantic_harness_adapter import MemoryCompaction
    from harness.transcript import TranscriptJournal
    from tests.test_agent_runtime import RecordingEmitter, context

    prompts = []

    def summarize(messages, info):
        prompts.append(str(messages))
        return ModelResponse([TextPart("The old notebook is checked.")])

    journal = TranscriptJournal(tmp_path / "transcripts")
    compactor = MemoryCompaction(None, RecordingEmitter(), window=1024, journal=journal)
    history = [
        ModelRequest([UserPromptPart("Old notebook. " * 150)]),
        ModelResponse([TextPart("Checked. " * 100)]),
        ModelRequest([UserPromptPart("Keep this recent question.")]),
    ]
    shortened = await compactor.manual(
        history, model=FunctionModel(summarize), deps=context(), usage=RunUsage()
    )
    assert len(prompts) == 1 and "Old notebook" in prompts[0]
    assert "The old notebook is checked." in str(shortened) and history[-1] in shortened
    assert compactor.completed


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
