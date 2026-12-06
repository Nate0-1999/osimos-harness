from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from harness import memory_installed
from harness.agent import (
    ChatResult,
    HarnessAgent,
    ModelConfigurationError,
    RememberResult,
    resolve_model,
)
from harness.config import HarnessSettings
from harness.spine_client import (
    CreatedMemoryResponse,
    CreateMemoryRequest,
    CreateMemorySplitResponse,
    ListMemoriesParams,
    MemoryKind,
    MemorySplitRequest,
    MemoryStatus,
    MemoryUnit,
    PagedMemoryListResponse,
    PatchMemoryRequest,
    PatchMemoryResponse,
    SimilarMemoriesResponse,
    SpineClientError,
)
from harness.tools_memory import MemoryToolContext
from harness.toolset import ToolExecutionResult, ToolName

if memory_installed():
    from spine.extraction.facts import (
        EXTRACTION_INSTRUCTION,
        TOO_LONG,
        ExtractionDraft,
        fact_problems,
    )

MEMORY_ID = UUID("12345678-1234-5678-1234-567812345678")
THREAD_ID = UUID("22345678-1234-5678-1234-567812345678")


@dataclass
class FakeSpine:
    outcome: CreatedMemoryResponse | SimilarMemoriesResponse | SpineClientError
    split_outcome: CreateMemorySplitResponse | SpineClientError | None = None
    create_requests: list[CreateMemoryRequest] = field(default_factory=list)
    split_requests: list[MemorySplitRequest] = field(default_factory=list)
    memories: list[MemoryUnit] = field(default_factory=list)
    patch_outcome: PatchMemoryResponse | SpineClientError | None = None
    list_requests: list[ListMemoriesParams] = field(default_factory=list)
    patch_requests: list[tuple[UUID, PatchMemoryRequest]] = field(default_factory=list)

    async def create_memory(
        self, request: CreateMemoryRequest
    ) -> CreatedMemoryResponse | SimilarMemoriesResponse:
        self.create_requests.append(request)
        if isinstance(self.outcome, SpineClientError):
            raise self.outcome
        return self.outcome

    async def create_memory_split(self, request: MemorySplitRequest) -> CreateMemorySplitResponse:
        self.split_requests.append(request)
        if self.split_outcome is None:
            raise AssertionError("unexpected split call")
        if isinstance(self.split_outcome, SpineClientError):
            raise self.split_outcome
        return self.split_outcome

    async def list_memories(self, params: ListMemoriesParams) -> PagedMemoryListResponse:
        self.list_requests.append(params)
        return PagedMemoryListResponse(
            items=self.memories[params.offset : params.offset + params.limit],
            total=len(self.memories),
            limit=params.limit,
            offset=params.offset,
        )

    async def search(self, request):
        from harness.spine_client import SearchResponse, SimilarityMemoryCard

        return SearchResponse(
            results=[
                SimilarityMemoryCard(
                    memory_id=item.memory_id,
                    label=item.label,
                    body=item.body,
                    kind=item.kind,
                    pin=item.pin,
                    score=1.0,
                    features=None,
                    rank=None,
                )
                for item in self.memories
                if item.body == request.query
            ]
        )

    async def patch_memory(
        self,
        memory_id: UUID,
        request: PatchMemoryRequest,
    ) -> PatchMemoryResponse:
        self.patch_requests.append((memory_id, request))
        if self.patch_outcome is None:
            raise AssertionError("unexpected patch call")
        if isinstance(self.patch_outcome, SpineClientError):
            raise self.patch_outcome
        return self.patch_outcome


def settings(**overrides: Any) -> HarnessSettings:
    values = {
        "spine_token": None,
        "anthropic_api_key": None,
        "openai_api_key": None,
        "openrouter_api_key": None,
        "chat_model": "openrouter:fixture/chat",
        "model_context_tokens": 32_000,
        "run_request_limit": 40,
        "run_total_tokens_limit": 500_000,
        "label_max": 64,
        **overrides,
    }
    return HarnessSettings(_env_file=None, **values)


def memory_unit(
    *,
    memory_id: UUID = MEMORY_ID,
    label: str = "Editor preference",
    body: str = "Use tabs.",
    status: MemoryStatus = MemoryStatus.ACTIVE,
    revision: int = 1,
    reinforcements: int | None = None,
) -> MemoryUnit:
    now = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)
    return MemoryUnit(
        memory_id=memory_id,
        principal_id="principal-1",
        label=label,
        body=body,
        kind=MemoryKind.FACT,
        keywords=[],
        project_key=None,
        thread_origin=str(THREAD_ID),
        origin_thread_id=THREAD_ID,
        origin_path="/workspace/notes.md",
        pin=False,
        status=status,
        revision=revision,
        stats={} if reinforcements is None else {"reinforcements": reinforcements},
        bias=0,
        embedding_model="text-embedding-3-small",
        created_at=now,
        updated_at=now,
    )


def similar_response() -> SimilarMemoriesResponse:
    return SimilarMemoriesResponse(
        created=None,
        similar=[
            {
                "memory_id": MEMORY_ID,
                "label": "Existing preference",
                "body": "Use tabs.",
                "kind": "preference",
                "pin": False,
                "score": 0.86,
                "features": None,
                "rank": None,
            }
        ],
    )


def context(spine: FakeSpine) -> MemoryToolContext:
    return MemoryToolContext(
        spine=spine,
        principal_id="principal-1",
        machine_id="machine-1",
        agent_id="agent-1",
        thread_id=THREAD_ID,
        project_key="project-that-remember-must-ignore",
        origin_path="/workspace/notes.md",
    )


@dataclass
class FakeWorkspaceToolset:
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)

    async def execute(
        self, tool_name: ToolName, arguments: dict[str, object]
    ) -> ToolExecutionResult:
        self.calls.append((tool_name, arguments))
        return ToolExecutionResult(tool_name=tool_name, content="Wrote note.txt", success=True)


def conflict_response() -> httpx.Response:
    return httpx.Response(
        409,
        request=httpx.Request("POST", "http://spine.test/v1/memories"),
    )


def response_model(text: str, calls: list[tuple[list[ModelMessage], AgentInfo]]) -> FunctionModel:
    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append((list(messages), info))
        return ModelResponse(parts=[TextPart(text)])

    return FunctionModel(respond, model_name=f"local:{text[:12]}")


@pytest.mark.parametrize(
    ("model_name", "key_field", "environment_name", "provider_name"),
    [
        ("openrouter:minimax/minimax-m3", "openrouter_api_key", "OPENROUTER_API_KEY", "openrouter"),
        ("anthropic:claude-sonnet-4-6", "anthropic_api_key", "ANTHROPIC_API_KEY", "anthropic"),
        ("openai:gpt-4o-mini", "openai_api_key", "OPENAI_API_KEY", "openai"),
        ("openai-chat:gpt-4o-mini", "openai_api_key", "OPENAI_API_KEY", "openai"),
        ("openai-responses:gpt-4o-mini", "openai_api_key", "OPENAI_API_KEY", "openai"),
    ],
)
def test_resolve_model_uses_settings_key_not_ambient_environment(
    monkeypatch,
    model_name: str,
    key_field: str,
    environment_name: str,
    provider_name: str,
) -> None:
    """ADR-013 is defended by verifying that resolve model uses settings key not ambient
    environment; this prevents drift in the agent composition and explicit model boundary.
    """
    monkeypatch.setenv(environment_name, "ambient-key-must-not-win")
    resolved = resolve_model(model_name, settings(**{key_field: "settings-owned-key"}))

    assert resolved.provider is not None
    assert resolved.provider.name == provider_name
    assert resolved.provider.client.api_key == "settings-owned-key"


@pytest.mark.parametrize(
    ("model_name", "environment_name"),
    [
        ("openrouter:minimax/minimax-m3", "OPENROUTER_API_KEY"),
        ("anthropic:claude-sonnet-4-6", "ANTHROPIC_API_KEY"),
        ("openai:gpt-4o-mini", "OPENAI_API_KEY"),
        ("openai-chat:gpt-4o-mini", "OPENAI_API_KEY"),
        ("openai-responses:gpt-4o-mini", "OPENAI_API_KEY"),
    ],
)
def test_resolve_model_rejects_missing_settings_key_even_if_ambient_key_exists(
    monkeypatch, model_name: str, environment_name: str
) -> None:
    """ADR-013 is defended by verifying that resolve model rejects missing settings key even if
    ambient key exists; this prevents drift in the agent composition and explicit model
    boundary.
    """
    monkeypatch.setenv(environment_name, "ambient-key-must-not-win")

    with pytest.raises(ModelConfigurationError, match=f"{environment_name} is required"):
        resolve_model(model_name, settings())


def test_resolve_model_uses_pydantic_provider_registry_for_other_model_strings(
    monkeypatch,
) -> None:
    """ADR-013 is defended by verifying that resolve model uses pydantic provider registry for
    other model strings; this prevents drift in the agent composition and explicit model
    boundary.
    """
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")

    resolved = resolve_model("ollama:llama3.2", settings())

    assert resolved.provider is not None
    assert resolved.provider.name == "ollama"


def test_model_helper_without_an_explicit_selection_refuses_to_spend():
    """SPEC C.5: a synchronous model helper must never guess where to send data."""
    agent = HarnessAgent(settings(chat_model=None))
    with pytest.raises(
        ValueError, match="No model has been selected. Connect to the model catalog."
    ):
        agent.model_for()


def test_resolve_model_rejects_a_string_unknown_to_pydantic_ai() -> None:
    """ADR-013 is defended by verifying that resolve model rejects a string unknown to pydantic
    ai; this prevents drift in the agent composition and explicit model boundary.
    """
    with pytest.raises(ModelConfigurationError, match="Unknown provider"):
        resolve_model("not-a-provider:model", settings())


def test_resolve_model_normalizes_a_missing_optional_provider_dependency(
    monkeypatch,
) -> None:
    """ADR-013 is defended by verifying that resolve model normalizes a missing optional
    provider dependency; this prevents drift in the agent composition and explicit model
    boundary.
    """

    def missing_provider_dependency(name: str) -> None:
        raise ImportError(f"missing optional dependency for {name}")

    monkeypatch.setattr("harness.model_router.infer_provider", missing_provider_dependency)

    with pytest.raises(
        ModelConfigurationError,
        match="provider dependency is unavailable.*bedrock",
    ):
        resolve_model("bedrock:anthropic.claude-v2", settings())


def test_agent_lazily_resolves_only_the_selected_model() -> None:
    """ADR-013 is defended by verifying that agent lazily resolves only the selected model;
    this prevents drift in the agent composition and explicit model boundary.
    """
    agent = HarnessAgent(
        settings(
            chat_model="anthropic:claude-sonnet-4-6",
            anthropic_api_key=None,
            openrouter_api_key="test-openrouter-key",
        )
    )

    selected = agent.model_for("openrouter:minimax/minimax-m3")

    assert selected is agent.model_for("openrouter:minimax/minimax-m3")


@pytest.mark.asyncio
async def test_chat_returns_output_and_reusable_full_history_with_exact_limits() -> None:
    """ADR-013 is defended by verifying that chat returns output and reusable full history with
    exact limits; this prevents drift in the agent composition and explicit model boundary.
    """
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append((list(messages), info))
        return ModelResponse(parts=[TextPart(f"turn-{len(calls)}")])

    spine = FakeSpine(CreatedMemoryResponse(created=memory_unit()))
    agent = HarnessAgent(settings(), model=FunctionModel(respond))

    first = await agent.chat("hello", context=context(spine))
    second = await agent.chat(
        "again",
        context=context(spine),
        message_history=first.message_history,
    )

    assert first.output == "turn-1"
    assert second.output == "turn-2"
    assert second.message_history[: len(first.message_history)] == first.message_history
    assert len(second.message_history) > len(first.message_history)
    assert agent.usage_limits.request_limit == 40
    assert agent.usage_limits.total_tokens_limit == 500_000
    assert all(
        [tool.name for tool in info.function_tools]
        == [
            "search_memory",
            "edit_memory",
            "read",
            "edit",
            "write",
            "grep",
            "find",
            "ls",
            "bash",
            "start_shell",
            "read_shell",
            "stop_shell",
            "move",
            "navigate",
            "click",
            "type",
            "read_page",
            "screenshot",
        ]
        for _, info in calls
    )
    assert spine.create_requests == []


@pytest.mark.asyncio
async def test_disabled_toolset_removes_workspace_and_skills_from_model_request(
    tmp_path: Path,
) -> None:
    """ADR-013 / PLAN M3TH removes the adopted tool unit at the provider boundary."""
    skill = tmp_path / "verification"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: verification\ndescription: A verification skill.\n---\nRead marker.txt.\n"
    )
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []
    agent = HarnessAgent(settings(), model=response_model("No workspace tools.", calls))
    owner_context = replace(
        context(FakeSpine(CreatedMemoryResponse(created=memory_unit()))),
        toolset_enabled=False,
        skill_directories=(tmp_path,),
    )

    result = await agent.chat("List the tools you can use.", context=owner_context)

    assert result.output == "No workspace tools."
    assert [tool.name for tool in calls[0][1].function_tools] == [
        "search_memory",
        "edit_memory",
    ]


@pytest.mark.asyncio
async def test_chat_executes_adopted_workspace_tool_inside_the_existing_owner_loop() -> None:
    """ADR-015 keeps adopted file acts inside the existing owner-loop authority."""

    async def respond(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        has_result = any(
            isinstance(message, ModelRequest)
            and any(isinstance(part, ToolReturnPart) for part in message.parts)
            for message in messages
        )
        if has_result:
            return ModelResponse(parts=[TextPart("The file is ready.")])
        return ModelResponse(
            parts=[
                ToolCallPart(
                    "write",
                    {"path": "note.txt", "content": "owner text\n"},
                    "workspace-call-1",
                )
            ]
        )

    spine = FakeSpine(CreatedMemoryResponse(created=memory_unit()))
    toolset = FakeWorkspaceToolset()
    owner_context = context(spine)
    owner_context = MemoryToolContext(
        spine=owner_context.spine,
        principal_id=owner_context.principal_id,
        machine_id=owner_context.machine_id,
        agent_id=owner_context.agent_id,
        thread_id=owner_context.thread_id,
        project_key=owner_context.project_key,
        origin_path=owner_context.origin_path,
        toolset=toolset,  # type: ignore[arg-type]
    )
    agent = HarnessAgent(settings(), model=FunctionModel(respond))

    result = await agent.chat("Write my note.", context=owner_context)

    assert result.output == "The file is ready."
    assert toolset.calls == [("write", {"path": "note.txt", "content": "owner text\n"})]


@pytest.mark.asyncio
@pytest.mark.parametrize("command", ["/remember", "/remember ", "/remember\n\t"])
async def test_empty_remember_command_is_visible_and_does_not_call_model_or_spine(
    command: str,
) -> None:
    """ADR-013 is defended by verifying that empty remember command is visible and does not
    call model or spine; this prevents drift in the agent composition and explicit model
    boundary.
    """
    model = TestModel(call_tools=[], custom_output_text="must not run")
    spine = FakeSpine(CreatedMemoryResponse(created=memory_unit()))
    agent = HarnessAgent(settings(), model=model)

    result = await agent.dispatch(command, context=context(spine))

    assert result == RememberResult(
        ok=False,
        message="Nothing to remember; add text after /remember.",
    )
    assert model.last_model_request_parameters is None
    assert spine.create_requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ordinary_text",
    ["/remembered", "/remembering this", "/remember: this", " /remember this", "/Remember this"],
)
async def test_near_miss_remember_commands_are_ordinary_chat(ordinary_text: str) -> None:
    """ADR-013 is defended by verifying that near miss remember commands are ordinary chat;
    this prevents drift in the agent composition and explicit model boundary.
    """
    calls: list[tuple[list[ModelMessage], AgentInfo]] = []
    spine = FakeSpine(CreatedMemoryResponse(created=memory_unit()))
    agent = HarnessAgent(settings(), model=response_model("ordinary chat", calls))

    result = await agent.dispatch(ordinary_text, context=context(spine))

    assert isinstance(result, ChatResult)
    assert result.output == "ordinary chat"
    assert result.message_history
    assert len(calls) == 1
    assert [tool.name for tool in calls[0][1].function_tools] == [
        "search_memory",
        "edit_memory",
        "read",
        "edit",
        "write",
        "grep",
        "find",
        "ls",
        "bash",
        "start_shell",
        "read_shell",
        "stop_shell",
        "move",
        "navigate",
        "click",
        "type",
        "read_page",
        "screenshot",
    ]
    assert spine.create_requests == []


@pytest.mark.usefixtures("memory_package")
def test_the_code_check_names_each_rule_a_fact_breaks() -> None:
    """SPEC C.6 / v2.133: fits the cap, names its own subject, one claim — checked in code."""
    assert fact_problems("The release color is amber.", 128) == []
    assert fact_problems("This repository uses uv.", 128) == []
    assert fact_problems("amber " * 200, 128) == [TOO_LONG]
    assert fact_problems("It runs on port 8000.", 128) == [
        "this memory does not name its own subject; begin it with the thing it is about"
    ]
    assert fact_problems("The rules:\n- tabs\n- no semicolons", 128) == [
        "this memory lists several claims; give each claim its own memory"
    ]


@pytest.mark.usefixtures("memory_package")
def test_compaction_prompt_has_the_owners_shape_and_no_count_cap() -> None:
    """SPEC C.6 / v2.133 / SD-083: a normal agentic compaction prompt; the five-fact cap and
    'prefer zero candidates' are gone."""
    assert "an agent continuing this problem in the future would want" in EXTRACTION_INSTRUCTION
    assert "self-contained fact sentence" in EXTRACTION_INSTRUCTION
    assert "Shorten a single fact" in EXTRACTION_INSTRUCTION
    assert "Keep what the user stated, decided or corrected" in EXTRACTION_INSTRUCTION
    assert "Keep useful agent-found facts" in EXTRACTION_INSTRUCTION
    assert "Unverified:" not in EXTRACTION_INSTRUCTION
    assert "not even to say that one was shared" in EXTRACTION_INSTRUCTION
    assert "at most five" not in EXTRACTION_INSTRUCTION
    assert "Prefer zero" not in EXTRACTION_INSTRUCTION
    fact = {"label": "Fact", "body": "The fact holds.", "kind": "fact", "keywords": ["a", "b"]}
    draft = ExtractionDraft(working_summary="", open_loops=[], candidates=[fact] * 9)
    assert len(draft.candidates) == 9


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_remember_sends_source_and_origin_without_a_harness_model():
    """A-079 / SD-177: a chat-model-free host must be able to submit an owner's fact."""
    from unittest.mock import AsyncMock

    spine = AsyncMock()
    spine.remember.return_value = {
        "ok": True,
        "message": "Remembered.",
        "memory_id": str(MEMORY_ID),
    }
    agent = HarnessAgent(settings())
    result = await agent.remember("The drawbridge closes on Monday.", context=context(spine))
    assert result.ok and result.memory_id == MEMORY_ID
    body = spine.remember.await_args.args[0]
    assert body["text"] == "The drawbridge closes on Monday."
    assert body["thread_id"] == str(THREAD_ID)
    assert "model" not in body


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_unreached_remember_replays_the_source_once_even_if_reply_is_lost(tmp_path):
    """A-079 / F165: only provable non-delivery can automatically retry a reinforcement."""
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from harness.envelope import EnvelopeFactory
    from harness.memory_outbox import MemoryOutbox
    from harness.spine_client import SpineTransportError

    outbox = MemoryOutbox(tmp_path, ids=EnvelopeFactory(machine_id="laptop"))
    spine = AsyncMock()

    def lost(cause):
        error = SpineTransportError()
        error.__cause__ = cause
        return error

    spine.remember.side_effect = [
        lost(httpx.ConnectError("offline")),
        lost(httpx.ReadTimeout("reply lost")),
    ]
    body = "The bridge closes at sunset."
    held = replace(context(spine), outbox=outbox)
    result = await HarnessAgent(settings()).remember(body, context=held, force=True)
    assert result.ok and result.message.startswith("Saved on this machine")
    [item] = outbox.waiting()
    assert item.payload["request"]["text"] == body and item.payload["request"]["force"]

    async def push(item):
        return await HarnessAgent.replay_remember(held, item.payload)

    assert await outbox.flush(push) == 1
    assert await outbox.flush(push) == 0
    assert spine.remember.await_count == 2
    assert "may already have saved" in outbox.returned()[0].reason


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["save", "refusal", "error", "unreachable", "ambiguous"])
async def test_dispatch_remember_respects_origin_and_delivery(tmp_path, monkeypatch, mode):
    """ADR-013 / A-079: dispatch preserves provenance and queues only a proven failed send."""
    import builtins
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from harness.envelope import EnvelopeFactory
    from harness.memory_outbox import MemoryOutbox
    from harness.spine_client import SpineTransportError

    spine = AsyncMock()
    outbox = MemoryOutbox(tmp_path / "queue", ids=EnvelopeFactory(machine_id="machine-1"))
    folder = tmp_path / "pier"
    folder.mkdir()
    tools = Mock()
    tools.location.return_value = SimpleNamespace(workspace_root=tmp_path, cwd=folder)
    ctx = replace(context(spine), outbox=None if mode == "error" else outbox, toolset=tools)
    source = "Save the code sk-examplecredential at the dock."
    if mode in ("save", "refusal"):
        spine.remember.return_value = {"ok": mode == "save", "message": mode}
    else:
        error = SpineTransportError()
        error.__cause__ = (
            httpx.ReadTimeout("lost") if mode == "ambiguous" else httpx.ConnectError("down")
        )
        spine.remember.side_effect = error
    agent = HarnessAgent(settings())
    original = builtins.__import__

    def isolated(name, *args, **kwargs):
        if name.startswith("spine.extraction"):
            raise AssertionError("A queued Harness write imported Memory extraction")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", isolated)
    result = await agent.dispatch("/remember --save-anyway " + source, context=ctx)
    expected = {
        "principal_id": "principal-1",
        "machine_id": "machine-1",
        "thread_id": str(THREAD_ID),
        "project_key": ctx.project_key,
        "origin_path": "pier",
        "origin_location": str(folder.resolve()),
        "force": True,
    }
    sent = spine.remember.await_args.args[0]
    assert {k: sent[k] for k in expected} == expected
    assert result.ok == (mode in ("save", "unreachable"))
    if mode in ("save", "refusal"):
        assert result.message == mode
    if mode == "unreachable":
        [queued] = outbox.waiting()
        assert queued.payload["request"]["text"] == source.replace(
            "sk-examplecredential", "[secret left out]"
        )
    else:
        assert not outbox.waiting()
