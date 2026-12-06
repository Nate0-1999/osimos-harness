import json
from pathlib import Path

import pytest

from harness.agent_prompts import PROMPTS, HomePrompts


@pytest.mark.usefixtures("memory_package")
def test_saved_divider_survives_default_updates_and_runs_hold_their_words(tmp_path):
    """P2 / SD-178: an upgrade must never erase the owner's reviewed divider wording."""
    store = HomePrompts(tmp_path)
    divider = PROMPTS["remember.divide"]
    before = store.read()
    store.save(divider, "Keep the schedule together.", divider.digest)
    during = store.read()
    assert divider.render(before) == divider.template
    assert "Keep the schedule together." in divider.render(during)
    store.save(divider, None, divider.digest)
    assert "Keep the schedule together." in divider.render(during)
    assert divider.render(store.read()) == divider.template


@pytest.mark.usefixtures("memory_package")
def test_every_shipped_prompt_matches_its_pre_editor_literal():
    """P2 / SD-178: every shipped prompt must survive the move into Settings byte for byte."""
    frozen = Path(__file__).with_name("prompt_defaults.json").read_text(encoding="utf-8")
    assert {p.id: p.render({}) for p in PROMPTS.values()} == json.loads(frozen)
    for prompt in PROMPTS.values():
        assert prompt.describe({})["template"] == prompt.render({})


@pytest.mark.usefixtures("memory_package")
def test_running_turn_keeps_the_divider_when_settings_change(tmp_path):
    """P2 / SD-177 / P2: a divider retry must use the same instructions as its first request."""
    from harness.prompt_run import prompt_snapshot, wording

    store = HomePrompts(tmp_path)
    prompt = PROMPTS["remember.divide"]
    with prompt_snapshot(tmp_path):
        store.save(prompt, "Keep the dates together.", prompt.digest)
        with prompt_snapshot(tmp_path):
            assert wording(prompt.id) == prompt.template
    with prompt_snapshot(tmp_path):
        assert "Keep the dates together." in wording(prompt.id)


def test_upgrading_preserves_manual_compaction_and_retires_the_old_shipped_copy(monkeypatch):
    """P2 / SD-178 / P2: old journals copied the default even for untouched thread instructions."""
    from harness import pydantic_harness_adapter as adapter

    old_default = adapter.COMPACTION_SUMMARY_PROMPT
    monkeypatch.setattr(adapter, "COMPACTION_SUMMARY_PROMPT", "Today's summary: {messages}")
    assert not adapter.CompactionPolicy(instructions=old_default).manual_instructions
    assert adapter.CompactionPolicy(instructions="Keep all dates: {messages}").manual_instructions
    assert adapter.CompactionPolicy(
        instructions=old_default, manual_instructions=True
    ).manual_instructions


@pytest.mark.parametrize("text", ["Finish.", " Finish.", "Finish. ", "  Finish.  ", "\nFinish.\t"])
def test_saved_workflow_exit_keeps_the_leading_separation(text):
    """P2 / SD-177: an edited exit instruction must not fuse with the saved workflow before it."""
    prompt = PROMPTS["workflow.exit"]
    assert prompt.render({prompt.id: {"text": text}}) == "\n\nFinish.\n"


def test_packaged_prompts_load_under_an_ascii_locale():
    """P2 / SD-176: Settings must read the packaged UTF-8 briefs regardless of system locale."""
    import os
    import subprocess
    import sys

    program = """
from pathlib import Path
read = Path.read_text
def checked(path, *args, **kwargs):
    if path.name in {"WORKER_BRIEF.md", "swarm-planning.md"}:
        assert kwargs.get("encoding") == "utf-8", path
    return read(path, *args, **kwargs)
Path.read_text = checked
from harness.agent_prompts import PROMPTS
"""
    subprocess.run(
        [sys.executable, "-c", program],
        env={
            **os.environ,
            "LC_ALL": "C",
            "LANG": "C",
            "PYTHONUTF8": "0",
            "PYTHONCOERCECLOCALE": "0",
        },
        check=True,
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_home_routes_keep_valid_edits_on_rejection_and_restore_the_shipped_default(tmp_path):
    """P2 / SD-178: an invalid draft must leave the previous prompt in the next-run store."""
    import httpx

    from harness.daemon import create_dev_app
    from tests.test_agent_runtime import settings

    app = create_dev_app(settings=settings(osimos_home=tmp_path, spine_token="fixture"))
    root = "/v1/agent-prompts/harness"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://local"
    ) as client:
        rows = (await client.get(root)).json()
        p = next(row for row in rows if row["id"] == "compaction.summary")
        url = root + "/compaction.summary"
        edit = {"base_hash": "0" * 64, "text": "Dates: {messages}"}
        saved = await client.put(url, json=edit)
        assert saved.status_code == 200 and saved.json()["newer_default"]
        for value, rule in [("", "blank"), ("x" * 16385, "16,384"), ("Dates", "{messages}")]:
            bad = await client.put(url, json={**edit, "text": value})
            assert bad.status_code == 422 and p["name"] in bad.text and rule in bad.text
        assert (await client.put(root + "/chat.grants", json=edit)).status_code == 422
        assert (await client.put(root + "/unknown", json=edit)).status_code == 404
        assert (
            next(r for r in (await client.get(root)).json() if r["id"] == p["id"])["text"]
            == edit["text"]
        )
        restored = (await client.put(url, json={**edit, "text": None})).json()
        assert not restored["edited"] and restored["text"] == p["default"]


@pytest.mark.asyncio
async def test_proxy_preserves_memory_refusals_and_forwards_a_restore(tmp_path):
    """P2 / SD-177 / F076: the owner sees Memory's refusal and its actual rule through Harness."""
    import httpx

    from harness.daemon import create_dev_app
    from harness.spine_client import SpineClient
    from tests.test_agent_runtime import settings

    calls = []
    saved_row = {"id": "curator.review", "text": "Keep dates."}
    validation = [{"loc": ["body", "text"], "msg": "Required wording"}]

    def memory(request):
        calls.append((request.method, request.url.path, request.url.params["principal_id"]))
        if request.method == "GET":
            if len(calls) == 1:
                return httpx.Response(200, json=[saved_row])
            return httpx.Response(
                403,
                headers={"content-type": "application/problem+json"},
                json={
                    "type": "about:blank",
                    "status": 403,
                    "title": "Forbidden",
                    "detail": "Only the Palace owner can read agent prompts.",
                },
            )
        if request.url.path.endswith("/other-owner"):
            return httpx.Response(403, json={"detail": "Only the Palace owner can edit prompts."})
        if request.url.path.endswith("/invalid"):
            return httpx.Response(422, json={"detail": validation})
        if request.url.path.endswith("/missing"):
            return httpx.Response(404, json={"detail": "Unknown Memory prompt."})
        payload = json.loads(request.content)
        if payload["text"] == saved_row["text"]:
            return httpx.Response(200, json=saved_row)
        if payload["text"] is not None:
            return httpx.Response(422, json={"detail": "Review a finding cannot be blank."})
        return httpx.Response(200, json={"edited": False})

    async with SpineClient(
        "http://memory", "fixture", transport=httpx.MockTransport(memory)
    ) as palace:
        app = create_dev_app(settings=settings(osimos_home=tmp_path), spine=palace)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://local"
        ) as client:
            root = "/v1/agent-prompts/memory"
            base = {"text": " ", "base_hash": "a" * 64}
            listed = await client.get(root)
            assert listed.status_code == 200 and listed.json() == [saved_row]
            saved = await client.put(
                root + "/curator.review", json={**base, "text": saved_row["text"]}
            )
            assert saved.status_code == 200 and saved.json() == saved_row
            for response, status, msg in (
                (await client.get(root), 403, "Only the Palace owner can read agent prompts."),
                (
                    await client.put(root + "/other-owner", json=base),
                    403,
                    "Only the Palace owner can edit prompts.",
                ),
                (await client.put(root + "/invalid", json=base), 422, validation),
                (await client.put(root + "/missing", json=base), 404, "Unknown Memory prompt."),
                (
                    await client.put(root + "/curator.review", json=base),
                    422,
                    "Review a finding cannot be blank.",
                ),
            ):
                assert (response.status_code, response.json()["detail"]) == (status, msg)
            assert (
                await client.put(root + "/curator.review", json={**base, "text": None})
            ).json() == {"edited": False}
    assert [method for method, _, _ in calls] == [
        "GET",
        "PUT",
        "GET",
        "PUT",
        "PUT",
        "PUT",
        "PUT",
        "PUT",
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_remember_keeps_divider_edits_in_the_initial_and_retry_requests(tmp_path):
    """P2 / SD-176: the divider must keep its saved wording through a bad reply."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from harness.agent import HarnessAgent
    from tests.test_agent import FakeSpine, context, settings

    store = HomePrompts(tmp_path)
    divider = PROMPTS["remember.divide"]
    retry = PROMPTS["remember.retry"]
    calls = []

    def respond(messages, info):
        calls.append((info.instructions, messages[-1].parts[-1].content))
        store.save(divider, "Use the newly saved words.", divider.digest)
        return ModelResponse(parts=[TextPart('{"candidates":[]}')])

    agent = HarnessAgent(
        settings(osimos_home=tmp_path, memory_max_tokens=5), model=FunctionModel(respond)
    )
    store.save(divider, "Separate the two dates.", divider.digest)
    store.save(retry, "Read the dates again.", retry.digest)
    result = await agent.remember(
        "The team meets on Mondays and the council meets on Friday.",
        context=context(FakeSpine(outcome=None)),
    )
    assert len(calls) == 2 and all("Separate the two dates." in c[0] for c in calls)
    assert "Read the dates again." in calls[1][1]
    assert "Divide a memory" in result.message and "Retry the divider" in result.message


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_standalone_label_agent_sends_the_configured_home_prompt(tmp_path):
    """P2 / SD-177: the standalone label agent must use its owner's home on its next request."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from harness.agent import HarnessAgent
    from tests.test_agent import settings

    requests = []

    def reply(messages, info):
        requests.append(info.instructions)
        return ModelResponse(parts=[TextPart('{"label":"date","keywords":["date"]}')])

    agent = HarnessAgent(settings(osimos_home=tmp_path), model=FunctionModel(reply))
    prompt = PROMPTS["remember.draft"]
    for saved in ("Use the earliest date.", "Emphasize the weekday."):
        HomePrompts(tmp_path).save(prompt, saved, prompt.digest)
        await agent.label_agent.run("The next review is on Monday.")
        assert saved in requests[-1]


@pytest.mark.asyncio
async def test_standalone_swarm_sends_the_edited_check_description(tmp_path, monkeypatch):
    """P2 / SD-177: a standalone manager must send the saved tool description."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from harness.swarm import SwarmRequest
    from harness.transcript import TranscriptJournal

    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path / "ambient"))
    prompt = PROMPTS["swarm.check"]
    HomePrompts(tmp_path).save(prompt, "Check the dates against the journal.", prompt.digest)
    descriptions = []

    def reply(messages, info):
        descriptions.extend(t.description for t in info.function_tools if t.name == "check_piece")
        return ModelResponse(parts=[TextPart("Done")])

    manager = SwarmRequest(
        {"thread_id": "t", "run_id": "r", "request": {"sender": "local"}},
        TranscriptJournal(tmp_path),
        home=tmp_path,
    )
    with pytest.raises(ValueError, match="did not accept both"):
        await manager.manage("Review dates", None, model=FunctionModel(reply))
    from harness.prompt_run import prompt_snapshot

    with prompt_snapshot(tmp_path):
        HomePrompts(tmp_path).save(prompt, "Changed during the run.", prompt.digest)
        with pytest.raises(ValueError, match="did not accept both"):
            await manager.manage("Review again", None, model=FunctionModel(reply))
    assert descriptions == ["Check the dates against the journal."] * 2


@pytest.mark.parametrize(
    "prompt_id",
    [
        "chat.memory",
        "compaction.ask",
        "permission.write",
        "seed.split",
        "seed.verdict",
        "worker.task",
    ],
)
@pytest.mark.asyncio
async def test_model_entry_point_uses_the_configured_prompt(tmp_path, prompt_id):
    """P2 / SD-177: each model entry point sends the owner's guidance on its first request."""
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import RunUsage

    if prompt_id.startswith("seed."):
        ExtractionCandidateDraft = pytest.importorskip(
            "spine.extraction.facts"
        ).ExtractionCandidateDraft

    from harness.agent import HarnessAgent
    from tests.test_agent import FakeSpine, context, settings

    observed = []
    output = {
        "compaction.ask": '{"questions":["When?"]}',
        "permission.write": '{"written_paths":[],"reason":"Read only"}',
        "seed.split": '{"candidates":[]}',
        "seed.verdict": '{"verdict":"new","target_ids":[]}',
    }

    def respond(messages, info):
        observed.append(info.instructions)
        return ModelResponse(parts=[TextPart(output.get(prompt_id, "Reviewed"))])

    model = FunctionModel(respond)
    agent = HarnessAgent(settings(osimos_home=tmp_path), model=model)
    prompt = PROMPTS[prompt_id]
    HomePrompts(tmp_path).save(prompt, "Review the supplied dates.", prompt.digest)
    options = dict(model=model, usage=RunUsage(), model_settings=None)
    deps = context(FakeSpine(outcome=None))
    if prompt_id == "chat.memory":
        await agent.chat("Review", context=deps)
    elif prompt_id == "permission.write":
        await agent.judge_boundary("Review", **options)
    elif prompt_id == "compaction.ask":
        await agent.compaction_questions("Review", on_result=None, **options)
    elif prompt_id == "seed.split":
        await agent.split_seed("dates.md", "Monday")
    elif prompt_id == "seed.verdict":
        fact = ExtractionCandidateDraft(
            label="Day", body="Monday", kind="fact", keywords=["review", "date"]
        )
        await agent.propose_extraction_verdict(fact, [])
    else:
        await agent.worker_agent.run("Review", deps=deps)
    assert len(observed) == 1 and "Review the supplied dates." in observed[0]


@pytest.mark.parametrize("entry", ["turn runner", "standalone"])
@pytest.mark.asyncio
async def test_dynamic_words_and_tool_descriptions_share_the_model_run(tmp_path, entry):
    """P2 / SD-177: each request sees the same home for instructions and tool descriptions."""
    from dataclasses import replace

    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from harness.agent import HarnessAgent
    from harness.agent_runtime import PydanticAITurnRunner
    from harness.memory_gate import _ProgressiveInstructions
    from harness.memory_panel import ThreadMemoryContextRegistry
    from harness.pydantic_ai_adapter import WorkspaceCapability
    from harness.toolset_runtime import LazyStandardToolset
    from tests.test_agent_runtime import RecordingEmitter, context, settings

    tools = LazyStandardToolset(cwd=tmp_path, workspace_root=tmp_path, agent_id="a", machine_id="m")
    deps = context(toolset=tools)
    received = []

    def capture(info):
        received.append(
            (
                info.instructions,
                next(t.description for t in info.function_tools if t.name == "search_memory"),
            )
        )

    def reply(messages, info):
        capture(info)
        return ModelResponse(parts=[TextPart("Complete.")])

    async def stream(messages, info):
        capture(info)
        yield "Complete."

    agent = HarnessAgent(
        settings(osimos_home=tmp_path), model=FunctionModel(reply, stream_function=stream)
    )
    standalone = agent.chat_agent
    workspace = WorkspaceCapability()
    runner = PydanticAITurnRunner(agent, lambda _: deps)
    try:
        for revision in ("Monday", "Tuesday"):
            deps = replace(deps, toolset_enabled=revision == "Monday")
            emitter = RecordingEmitter()
            live = _ProgressiveInstructions(
                thread_id=str(deps.thread_id),
                prompt="Review.",
                context=deps,
                spine=deps.spine,
                contexts=ThreadMemoryContextRegistry(),
                model_context_tokens=2000,
                emit=emitter,
                on_context_changed=None,
            )
            for key in (
                "chat.memory",
                "chat.workspace",
                "chat.location",
                "chat.disabled",
                "chat.search",
            ):
                prompt = PROMPTS[key]
                HomePrompts(tmp_path).save(prompt, f"{revision} {key}", prompt.digest)
            if entry == "turn runner":
                outcome = await runner.run(
                    thread_id=str(deps.thread_id),
                    prompt="Review.",
                    message_history=(),
                    emit=emitter,
                    dynamic_instructions=live,
                )
                assert outcome.assistant_text == "Complete."
            else:
                await standalone.run(
                    "Review.",
                    deps=deps,
                    capabilities=[workspace] if deps.toolset_enabled else [],
                    instructions=live.render,
                )
            instructions, description = received[-1]
            workspace_key = "chat.workspace" if deps.toolset_enabled else "chat.disabled"
            for key in ("chat.memory", "chat.location", workspace_key):
                assert f"{revision} {key}" in instructions
            assert description == f"{revision} chat.search"
    finally:
        await tools.close()
