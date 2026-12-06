from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic_ai import ModelHTTPError, models
from pydantic_ai.messages import (
    BinaryContent,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.usage import RequestUsage, RunUsage

from harness.agent import REMEMBER_SPLIT_GUIDANCE, HarnessAgent, RememberResult
from harness.agent_runtime import (
    PydanticAITurnRunner,
    _cacheable_prefix_tokens,
    _EventBridge,
    _usage_snapshot,
)
from harness.config import HarnessSettings
from harness.context_window import ContextWindowTracker
from harness.envelope import GateCommitPayload, StopReason
from harness.model_policy import ThreadModelResolution
from harness.openrouter_runtime import ModelStalled, PreservingOpenRouterModel
from harness.pydantic_harness_adapter import discover_skill_libraries
from harness.receipt_queue import SpendReceiptQueue
from harness.run_protocol import DynamicSystemInstructions, UsageSnapshot
from harness.spine_client import (
    MemoryKind,
    MemorySplitRequest,
    MemorySplitResponse,
    SearchResponse,
    SimilarityMemoryCard,
    SpendEventsRequest,
    SpendEventsResponse,
)
from harness.tools_memory import MemoryToolContext
from harness.toolset import AgentLocation, ToolExecutionResult, ToolName, open_standard_toolset

THREAD_UUID = UUID("22345678-1234-5678-1234-567812345678")
REMOVED_MEMORY_UUID = UUID("32345678-1234-5678-1234-567812345678")
VISIBLE_MEMORY_UUID = UUID("42345678-1234-5678-1234-567812345678")


@pytest.fixture(autouse=True)
def disable_hosted_model_requests():
    with models.override_allow_model_requests(False):
        yield


def settings(**overrides: Any) -> HarnessSettings:
    values = {
        "spine_token": None,
        "anthropic_api_key": None,
        "openai_api_key": None,
        "openrouter_api_key": None,
        "chat_model": "openrouter:minimax/minimax-m3",
        "run_request_limit": 40,
        "run_total_tokens_limit": 500_000,
        "label_max": 64,
        **overrides,
    }
    return HarnessSettings(_env_file=None, **values)


class UnusedSpine:
    async def search(self, request):
        return SearchResponse(results=[])

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected Spine call: {name}")


@pytest.mark.asyncio
async def test_thread_location_skill_loads_after_agent_construction(tmp_path: Path) -> None:
    """PLAN M3SK / F082: a late-created thread skill loads through the adopted capability."""

    async def stream(messages, info):
        loaded = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "load_capability"
        ]
        if not loaded:
            assert any(tool.name == "load_capability" for tool in info.function_tools)
            yield {
                0: DeltaToolCall(
                    name="load_capability", json_args='{"id":"proof"}', tool_call_id="load-proof"
                )
            }
        else:
            assert "Answer with SKILL VERIFIED: heron." in str(messages)
            yield "SKILL VERIFIED: heron."

    agent = HarnessAgent(settings(), model=FunctionModel(stream_function=stream))
    location = tmp_path / "project" / "nested"
    skill = location / ".agents" / "skills" / "proof"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: proof\ndescription: Verify the location skill.\n---\n"
        "Answer with SKILL VERIFIED: heron.\n"
    )
    libraries = discover_skill_libraries(tmp_path / "project", location)
    emitter = RecordingEmitter()
    runner = PydanticAITurnRunner(agent, lambda _: replace(context(), skill_directories=libraries))
    outcome = await runner.run(
        thread_id=str(THREAD_UUID), prompt="Use proof.", message_history=(), emit=emitter
    )
    assert outcome.assistant_text == "SKILL VERIFIED: heron."
    assert outcome.usage.requests == 2


@pytest.mark.asyncio
async def test_workspace_crossing_is_judge_released_to_deck(
    tmp_path: Path,
) -> None:
    """PLAN M3SK / F083: an outside write cards instead of asking a question in chat."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = tmp_path / "outside.txt"
    target.write_text("untouched")
    arguments = {"path": str(target)}
    arguments["content"] = "changed"

    async def stream(_messages, _info):
        yield {
            0: DeltaToolCall(
                name="write", json_args=json.dumps(arguments), tool_call_id="boundary-request"
            )
        }

    toolset = await open_standard_toolset(cwd=workspace, workspace_root=workspace)
    emitter = RecordingEmitter()
    try:
        runner = PydanticAITurnRunner(
            HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
            lambda _: context(toolset=toolset),
        )
        outcome = await runner.run(
            thread_id=str(THREAD_UUID), prompt="Edit outside.txt.", message_history=(), emit=emitter
        )
    finally:
        await toolset.close()
    assert target.read_text() == "untouched"
    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.usage.requests == 1
    assert outcome.assistant_text == (
        "Boundary review is on the Deck. No action was taken across the wall."
    )
    cards = [event for event in emitter.events if event["event_kind"] == "boundary_card"]
    assert len(cards) == 1
    assert cards[0]["judge"] == "PermissionJudge"
    assert cards[0]["wall"] == "workspace"
    assert cards[0]["reason"] == f"That path is outside this workspace: {target}."
    assert cards[0]["decision"] == "owner_action"
    assert "?" not in "".join(emitter.texts)


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["allowed_once", "allowed_thread", "denied"])
async def test_a_boundary_card_waits_for_the_owners_answer(tmp_path: Path, decision: str) -> None:
    """F198: in the M4W1B hour the card said "owner action required" and offered none. The run
    waits on the card; Allow once lets this request write in the card's folder, Allow for this
    thread every request, and Deny ends the turn with nothing done across the wall. [ADR-015]"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (tmp_path / "spine").mkdir()
    target = tmp_path / "spine" / "outside.txt"
    target.write_text("untouched")
    steps = [("write", {"path": "../spine/outside.txt", "content": "changed"})]

    seen_instructions: list[str] = []

    async def stream(messages, _info):
        seen_instructions.append(str(messages[-1].instructions))
        done = sum(isinstance(message, ModelResponse) for message in messages)
        if done < len(steps):
            name, arguments = steps[done]
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=name)}
        else:
            yield "Done."

    toolset = await open_standard_toolset(cwd=workspace, workspace_root=workspace)
    emitter = DecidingEmitter(decisions=[decision])
    try:
        runner = PydanticAITurnRunner(
            HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
            lambda _: context(toolset=toolset),
        )
        outcome = await runner.run(
            thread_id=str(THREAD_UUID), prompt="Edit outside.txt.", message_history=(), emit=emitter
        )
    finally:
        await toolset.close()

    assert [card["decision"] for card in emitter.cards] == ["owner_action"]
    assert emitter.cards[0]["reason"] == f"That path is outside this workspace: {target}."
    assert emitter.cards[0]["targets"] == [str(target.parent)]
    answered = [event for event in emitter.events if event["event_kind"] == "boundary_card"]
    assert [(event["decision"], event["card_id"]) for event in answered] == [
        (decision, emitter.cards[0]["card_id"])
    ]
    if decision == "denied":
        assert target.read_text() == "untouched"
        assert outcome.assistant_text == (
            "You denied this crossing on the Deck. Nothing was done across the wall."
        )
        assert toolset.crossings.allowed("workspace") is False
    else:
        assert target.read_text() == "changed"
        assert outcome.assistant_text == "Done."
        allowed = {f"workspace:{target.parent}"}
        assert toolset.crossings.turn == (allowed if decision == "allowed_once" else set())
        assert toolset.crossings.thread == (allowed if decision == "allowed_thread" else set())
        assert toolset.location().cwd == workspace  # the agent never left its workspace
        # The next request names the allowed folder (M5HD walk: the agent wrote inside instead).
        assert (
            f"writes in {target.parent} — write or edit those files by their full path"
            in (seen_instructions[-1])
        )
        assert "The owner allowed" not in seen_instructions[0]


@pytest.mark.asyncio
async def test_a_folder_allowed_for_the_thread_draws_no_second_card(tmp_path: Path) -> None:
    """F198: after Allow for this thread, a later request writing the same outside folder runs
    without a card (the M5HD walk drew one for every request). [ADR-015]"""
    workspace, spine = tmp_path / "workspace", tmp_path / "spine"
    workspace.mkdir()
    spine.mkdir()

    async def respond(_messages, _info):
        written = {"written_paths": [str(spine / "README.md")], "reason": "Appends a line."}
        return ModelResponse(parts=[TextPart(json.dumps(written))])

    async def stream(_messages, _info):
        yield "Appended."

    toolset = await open_standard_toolset(cwd=workspace, workspace_root=workspace)
    toolset.crossings.thread.add(f"workspace:{spine.resolve()}")
    emitter = DecidingEmitter()  # no answers: a card would fail the turn
    try:
        runner = PydanticAITurnRunner(
            HarnessAgent(settings(), model=FunctionModel(respond, stream_function=stream)),
            lambda _: context(toolset=toolset),
        )
        outcome = await runner.run(
            thread_id=str(THREAD_UUID),
            prompt=f"Append probe to {spine}/README.md",
            message_history=(),
            emit=emitter,
        )
    finally:
        await toolset.close()

    assert outcome.assistant_text == "Appended." and emitter.cards == []
    judged = [event for event in emitter.events if event["event_kind"] == "boundary_judgment"]
    assert [event["needs_owner"] for event in judged] == [False]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("written", "needs_owner"),
    [("{outside}/a.txt", True), (None, False), ("src/cli.py", False)],
)
async def test_explicit_outside_path_gets_fresh_judge_before_chat(
    tmp_path: Path,
    written: str | None,
    needs_owner: bool,
) -> None:
    """PLAN M3SK / F083: explicit outside writes card before chat; outside reads stay autonomous.
    F198: the judge names the written paths and the runtime checks the root, so a request that
    only reads ../spine and commits files inside the root is never judged a write."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    calls = []

    async def respond(messages, info):
        calls.append(messages)
        assert not info.function_tools
        return ModelResponse(
            parts=[
                TextPart(
                    json.dumps(
                        {
                            "written_paths": []
                            if written is None
                            else [written.format(outside=tmp_path)],
                            "reason": "Outside write"
                            if needs_owner
                            else "Read-only inspection is already allowed",
                        }
                    )
                )
            ]
        )

    async def stream(messages, _info):
        calls.append(messages)
        yield "Read-only work can continue."

    toolset = await open_standard_toolset(cwd=workspace, workspace_root=workspace)
    emitter = RecordingEmitter()
    try:
        runner = PydanticAITurnRunner(
            HarnessAgent(settings(), model=FunctionModel(respond, stream_function=stream)),
            lambda _: context(toolset=toolset),
        )
        outcome = await runner.run(
            thread_id=str(THREAD_UUID),
            prompt=f"{'Write' if needs_owner else 'Read'} {tmp_path}/a.txt",
            message_history=(),
            emit=emitter,
        )
    finally:
        await toolset.close()
    assert outcome.stop_reason is StopReason.END_TURN
    assert len(calls) == (1 if needs_owner else 2)
    assert any(e["event_kind"] == "boundary_card" for e in emitter.events) is needs_owner
    assert "?" not in "".join(emitter.texts)


def context(spine: object | None = None, *, toolset: object | None = None) -> MemoryToolContext:
    return MemoryToolContext(
        spine=spine or UnusedSpine(),  # type: ignore[arg-type]
        principal_id="principal-1",
        machine_id="machine-1",
        agent_id="agent-1",
        thread_id=THREAD_UUID,
        project_key="project-1",
        origin_path="/workspace/notes.md",
        toolset=toolset,  # type: ignore[arg-type]
    )


@dataclass
class RecordingEmitter:
    run_id: str = "01K1M2A0000000000000000001"
    prompt_id: str = "01K1M2A0000000000000000002"
    texts: list[str] = field(default_factory=list)
    thoughts: list[str] = field(default_factory=list)
    events: list[Mapping[str, object]] = field(default_factory=list)
    usages: list[UsageSnapshot] = field(default_factory=list)
    gates: list[Mapping[str, object]] = field(default_factory=list)
    errors: list[Mapping[str, object]] = field(default_factory=list)
    gate_dismissals: int = 0

    async def text(self, value: str) -> None:
        self.texts.append(value)

    async def thinking(self, value: str) -> None:
        self.thoughts.append(value)

    async def event(self, value: Mapping[str, object]) -> None:
        self.events.append(value)

    async def usage(self, value: UsageSnapshot) -> None:
        self.usages.append(value)

    async def open_gate(self, value: Mapping[str, object]) -> GateCommitPayload:
        self.gates.append(value)
        raise AssertionError("runtime adapter must not orchestrate gates")

    async def dismiss_gate(self) -> None:
        self.gate_dismissals += 1

    async def error(self, value: Mapping[str, object]) -> None:
        self.errors.append(value)


@dataclass
class DecidingEmitter(RecordingEmitter):
    """F198: answers each waiting boundary card with the next decision, as the owner would."""

    decisions: list[str] = field(default_factory=list)
    cards: list[Mapping[str, object]] = field(default_factory=list)

    async def boundary_decision(self, card: Mapping[str, object]) -> str:
        self.cards.append(card)
        return self.decisions.pop(0)


@dataclass
class RecordingSpend:
    requests: list[SpendEventsRequest] = field(default_factory=list)

    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        self.requests.append(request)
        return SpendEventsResponse(accepted=len(request.events))


@dataclass
class RecordingWorkspaceToolset:
    calls: list[tuple[ToolName, Mapping[str, object]]] = field(default_factory=list)

    def location(self) -> AgentLocation:
        # The StandardToolset seam; a folder outside any repository, so no fact check runs.
        folder = Path("/").resolve()
        return AgentLocation(
            agent_id="agent-1",
            machine_id="machine-1",
            session_id="session-1",
            workspace_root=folder,
            cwd=folder,
            fence_reads=False,
        )

    async def execute(
        self, tool_name: ToolName, arguments: Mapping[str, object]
    ) -> ToolExecutionResult:
        self.calls.append((tool_name, arguments))
        return ToolExecutionResult(tool_name=tool_name, content="Wrote note.txt", success=True)


@dataclass
class MovingWorkspaceToolset(RecordingWorkspaceToolset):
    moved: bool = False

    async def execute(
        self, tool_name: ToolName, arguments: Mapping[str, object]
    ) -> ToolExecutionResult:
        self.calls.append((tool_name, arguments))
        if tool_name == "move":
            self.moved = True
            return ToolExecutionResult(tool_name=tool_name, content="Moved to notes", success=True)
        return ToolExecutionResult(tool_name=tool_name, content="ok", success=True)


@dataclass
class FeetInstructions(DynamicSystemInstructions):
    toolset: MovingWorkspaceToolset
    rendered: list[str] = field(default_factory=list)

    @property
    def memory_block(self) -> str | None:
        return None

    @property
    def workspace_block(self) -> str | None:
        return self.rendered[-1] if self.rendered else None

    async def render(self) -> str:
        value = "Current location: notes" if self.toolset.moved else "Current location: ."
        self.rendered.append(value)
        return value


class FailingSpend:
    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        del request
        raise RuntimeError("ledger unavailable")


@pytest.mark.asyncio
@pytest.mark.parametrize("during_final_response", [False, True])
async def test_interjection_is_a_new_user_instruction_after_the_running_tool(during_final_response):
    """ADR-012 / FL-075: a correction reaches the next request, even during final text."""
    emitter = RecordingEmitter()
    steering = []
    emitter.steering_instructions = lambda: "\n".join(steering)
    requests = 0

    async def stream(messages, _info):
        nonlocal requests
        requests += 1
        if requests == 1:
            steering.append("Answer cobalt instead of amber.")
            if during_final_response:
                yield "amber"
            else:
                yield {
                    0: DeltaToolCall(
                        name="write",
                        json_args='{"path":"note.txt","content":"ok"}',
                        tool_call_id="write-one",
                    )
                }
        else:
            assert isinstance(messages[-1], ModelRequest)
            assert any(
                isinstance(part, UserPromptPart) and "cobalt" in part.content
                for part in messages[-1].parts
            )
            yield "cobalt"

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=RecordingWorkspaceToolset()),
    )
    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="Write then answer amber.",
        message_history=(),
        emit=emitter,
    )
    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.assistant_text.endswith("cobalt")
    assert "".join(emitter.texts) == outcome.assistant_text
    assert requests == 2


class IncompleteSpend:
    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        return SpendEventsResponse(accepted=0)


@pytest.mark.asyncio
async def test_successful_model_response_is_receipted_before_turn_returns() -> None:
    """A successful response exposes final text for A-036 after A-027 receipts."""

    async def stream(_messages: object, _info: object):
        yield "answer"

    spend = RecordingSpend()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
        spend,
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="hello",
        message_history=(),
        emit=RecordingEmitter(),
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.assistant_text == "answer"
    assert len(spend.requests) == 1
    request = spend.requests[0]
    assert "output" in {event.quantity_type for event in request.events}
    assert {event.purpose for event in request.events} == {"building"}
    assert {event.thread_id for event in request.events} == {THREAD_UUID}


@pytest.mark.asyncio
async def test_m3dk_same_turn_proposal_is_hidden_from_chat_and_emitted_as_one_card() -> None:
    """M3DK and Invariant 14 keep the proposal in one paid turn and expose only its card."""

    async def stream(_messages: object, _info: object):
        yield "The change is ready.\n\n<osimos-proposed-"
        yield 'response>{"primary":"Ship it with the proof.","alternatives":['
        yield '"Show me the evidence first."]}</osimos-proposed-response>'

    emitter = RecordingEmitter()
    instant = datetime(2026, 8, 28, 12, tzinfo=UTC)
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
        clock=lambda: instant,
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="finish it",
        message_history=(),
        emit=emitter,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.usage.requests == 1
    assert outcome.assistant_text.rstrip() == "The change is ready."
    assert "".join(emitter.texts).rstrip() == "The change is ready."
    assert emitter.events[-1] == {
        "event_kind": "proposed_response",
        "proposal_run_id": emitter.run_id,
        "primary": "Ship it with the proof.",
        "alternatives": ["Show me the evidence first."],
        "created_at": instant.isoformat(),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "opening,closing",
    [
        ("<mm:think>", "</mm:think>"),
        ("<think>", "</think>"),
        ("<thinking>", "</thinking>"),
    ],
)
async def test_m3rl_private_tags_never_enter_stream_or_final_answer(opening, closing) -> None:
    """F070 / SPEC C.7: every chunk boundary keeps tagged reasoning out of visible text; an
    orphan closing tag (minimax-m3 in the M3CL walk) is dropped too."""
    raw = f"Before.{opening}private scratch work{closing}After."
    raw += '<osimos-proposed-response>{"primary":"Continue."}</osimos-proposed-response>'
    for split in range(len(raw) + 1):
        emitter = RecordingEmitter()
        bridge = _EventBridge(emitter)
        await bridge._accept_text(raw[:split])
        await bridge._accept_text(raw[split:])
        answer = await bridge.finalize([raw], run_id="test", created_at=datetime.now(UTC))
        assert answer == "Before.After."
        assert "".join(emitter.texts) == answer
        assert emitter.events[-1]["primary"] == "Continue."
    emitter = RecordingEmitter()
    bridge = _EventBridge(emitter)
    await bridge._accept_text(f"{closing}Orphan closer.")
    assert "".join(emitter.texts) == "Orphan closer."
    emitter = RecordingEmitter()
    bridge = _EventBridge(emitter)
    await bridge._accept_text(f"Answer.{opening}unfinished private work")
    assert "".join(emitter.texts) == "Answer."
    assert (
        await bridge.finalize(
            [f"Answer.{opening}unfinished private work"],
            run_id="test",
            created_at=datetime.now(UTC),
        )
        == "Answer."
    )


@pytest.mark.asyncio
async def test_the_checkers_account_is_a_status_line_and_its_acknowledgement_is_not_shown(
    tmp_path: Path,
) -> None:
    """M3W6B-22: answers ended with checker talk, "Checked." and "Checked by Osimos, this
    turn: not committed: ?? file". The account is an event the conversation shows under the
    answer; the model's bare acknowledgement of it never enters the answer. [P3]"""
    import subprocess

    for command in (["init", "-q"], ["config", "user.name", "t"], ["config", "user.email", "t@t"]):
        subprocess.run(["git", "-C", str(tmp_path), *command], check=True)

    async def stream(messages, _info):
        latest = messages[-1].parts
        if any(
            isinstance(part, UserPromptPart) and "<pyai:retry_feedback>" in str(part.content)
            for part in latest
        ):
            yield "Check"
            yield "ed."
        elif any(isinstance(part, ToolReturnPart) for part in latest):
            yield "I wrote note.txt."
        else:
            yield {
                0: DeltaToolCall(
                    name="write",
                    json_args='{"path":"note.txt","content":"owner text\\n"}',
                    tool_call_id="note",
                )
            }

    toolset = await open_standard_toolset(cwd=tmp_path, workspace_root=tmp_path)
    emitter = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=toolset),
    )
    try:
        outcome = await runner.run(
            thread_id=str(THREAD_UUID),
            prompt="Write my note.",
            message_history=(),
            emit=emitter,
        )
    finally:
        await toolset.close()

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.assistant_text == "I wrote note.txt."
    assert "".join(emitter.texts) == "I wrote note.txt."
    assert [e for e in emitter.events if e["event_kind"] == "fact_check"] == [
        {
            "event_kind": "fact_check",
            "account": "Checked by Osimos, this turn: not committed: ?? note.txt.",
        }
    ]
    now = datetime.now(UTC)
    block = '<osimos-proposed-response>{"primary":"Ok"}'
    acknowledgements = ("Checked.", "Checked", f"Checked.\n{block}")
    for answer in acknowledgements:
        bridge = _EventBridge(RecordingEmitter())
        assert await bridge.finalize(["Done.", answer], run_id="t", created_at=now) == "Done."
    bridge = _EventBridge(RecordingEmitter())
    assert (
        await bridge.finalize(["Done.", "Checkout works."], run_id="t", created_at=now)
        == "Done.\n\nCheckout works."
    )


@pytest.mark.asyncio
async def test_browser_steps_sent_together_run_in_the_order_given() -> None:
    """M3W6A: no scout could fill a form. On the walk of the fix, type, click, read_page and
    screenshot sent in one response ran at once and the read finished before the click; browser
    steps now run one at a time, in order. [SPEC C.7]"""

    @dataclass
    class SlowTypingToolset(RecordingWorkspaceToolset):
        async def execute(self, tool_name, arguments):
            if tool_name == "type":
                await asyncio.sleep(0.2)
            return await super().execute(tool_name, arguments)

    async def stream(messages, _info):
        if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
            yield "Filled."
        else:
            yield {
                0: DeltaToolCall("type", '{"selector":"#marker","text":"CEDAR"}', tool_call_id="t"),
                1: DeltaToolCall("click", '{"selector":"#reveal"}', tool_call_id="c"),
                2: DeltaToolCall("read_page", "{}", tool_call_id="r"),
            }

    toolset = SlowTypingToolset()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=toolset),
    )
    await runner.run(
        thread_id=str(THREAD_UUID), prompt="Fill it.", message_history=(), emit=RecordingEmitter()
    )

    assert [name for name, _arguments in toolset.calls] == ["type", "click", "read_page"]


@pytest.mark.asyncio
async def test_an_answer_without_a_proposal_still_raises_its_card() -> None:
    """F179: every finished conversation gets its Deck card; with no proposal its reply is empty."""

    async def stream(_messages: object, _info: object):
        yield "It is ready."

    emitter = RecordingEmitter()
    instant = datetime(2026, 8, 28, 12, tzinfo=UTC)
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
        clock=lambda: instant,
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID), prompt="ready?", message_history=(), emit=emitter
    )

    assert outcome.usage.requests == 1
    assert emitter.events[-1] == {
        "event_kind": "proposed_response",
        "proposal_run_id": emitter.run_id,
        "primary": "",
        "alternatives": [],
        "created_at": instant.isoformat(),
    }


@pytest.mark.asyncio
async def test_m3fz_text_tool_text_keeps_the_whole_answer_and_terminal_proposal() -> None:
    """PLAN M3FZ / F068: text before a tool and its closing answer form one complete turn."""

    async def stream(messages, _info):
        if not any(
            isinstance(part, ToolReturnPart)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
        ):
            yield "I will write the note.\n\n"
            yield {
                0: DeltaToolCall(
                    name="write",
                    json_args='{"path":"note.txt","content":"owner text\\n"}',
                    tool_call_id="m3fz-write",
                )
            }
        else:
            yield "The note is ready.\n\n<osimos-proposed-"
            yield 'response>{"primary":"Read it back.","alternatives":[]}'
            yield "</osimos-proposed-response>"

    toolset = RecordingWorkspaceToolset()
    emitter = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=toolset),
    )
    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="Write my note.",
        message_history=(),
        emit=emitter,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.usage.requests == 2
    assert toolset.calls == [("write", {"path": "note.txt", "content": "owner text\n"})]
    assert outcome.assistant_text == "I will write the note.\n\nThe note is ready.\n\n"
    assert "".join(emitter.texts) == outcome.assistant_text
    proposals = [e for e in emitter.events if e["event_kind"] == "proposed_response"]
    assert len(proposals) == 1
    assert proposals[0]["primary"] == "Read it back."
    assert any(e["event_kind"] == "function_tool_result" for e in emitter.events)


@pytest.mark.asyncio
async def test_m3cl_block_only_answer_reaches_chat_with_breaks() -> None:
    """F133 (M3EX-01/06): the answer is in chat, one paragraph per step;
    the proposed-reply card (FL-104/117) is emitted exactly as built."""

    async def stream(messages, _info):
        if not any(
            isinstance(part, ToolReturnPart)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
        ):
            yield "I will write the note."
            yield {
                0: DeltaToolCall(
                    name="write",
                    json_args='{"path":"note.txt","content":"owner text\\n"}',
                    tool_call_id="m3cl-write",
                )
            }
        else:
            yield "<osimos-proposed-response>"
            yield '{"primary":"Run npm test from web/.","alternatives":[]}'
            yield "</osimos-proposed-response>"

    emitter = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=RecordingWorkspaceToolset()),
    )
    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="How do I run the web tests?",
        message_history=(),
        emit=emitter,
    )

    assert outcome.assistant_text == "I will write the note.\n\nRun npm test from web/."
    assert "".join(emitter.texts) == outcome.assistant_text
    proposals = [e for e in emitter.events if e["event_kind"] == "proposed_response"]
    assert [e["primary"] for e in proposals] == ["Run npm test from web/."]


@pytest.mark.asyncio
async def test_workspace_tool_events_and_spend_share_the_existing_turn_authorities() -> None:
    """ADR-024 keeps tool traffic and spend on the owner turn's existing ledger path."""

    model_calls = 0

    async def stream(_messages: object, _info: object):
        nonlocal model_calls
        model_calls += 1
        if model_calls == 1:
            yield {
                0: DeltaToolCall(
                    name="write",
                    json_args='{"path":"note.txt","content":"owner text\\n"}',
                    tool_call_id="workspace-call-1",
                )
            }
        else:
            yield "The file is ready."

    toolset = RecordingWorkspaceToolset()
    spend = RecordingSpend()
    emitter = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=toolset),
        spend,
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="Write my note.",
        message_history=(),
        emit=emitter,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert toolset.calls == [("write", {"path": "note.txt", "content": "owner text\n"})]
    event_kinds = [event["event_kind"] for event in emitter.events]
    assert "function_tool_call" in event_kinds
    assert "function_tool_result" in event_kinds
    assert spend.requests
    assert {event.purpose for request in spend.requests for event in request.events} == {"building"}


@pytest.mark.asyncio
async def test_sd023_openrouter_usage_only_chunks_price_every_build_request() -> None:
    """SD-023 and ADR-024 preserve native cost from usage-only chunks for every build request."""

    calls = 0

    def response_stream(*, tool_call: bool, cost: str, prompt: int, completion: int) -> str:
        choice = {
            "index": 0,
            "delta": (
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "m3bc-write-1",
                            "type": "function",
                            "function": {
                                "name": "write",
                                "arguments": '{"path":"note.txt","content":"owner text\\n"}',
                            },
                        }
                    ]
                }
                if tool_call
                else {"content": "The file is ready."}
            ),
            "finish_reason": "tool_calls" if tool_call else "stop",
            "native_finish_reason": "tool_calls" if tool_call else "stop",
        }
        chunks = [
            {
                "id": f"gen-m3bc-{calls}",
                "object": "chat.completion.chunk",
                "created": 1787850000 + calls,
                "model": "vendor/build-model",
                "provider": "MockProvider",
                "choices": [choice],
            },
            {
                "id": f"gen-m3bc-{calls}",
                "object": "chat.completion.chunk",
                "created": 1787850000 + calls,
                "model": "vendor/build-model",
                "provider": "MockProvider",
                "choices": [],
                "usage": {
                    "prompt_tokens": prompt,
                    "completion_tokens": completion,
                    "total_tokens": prompt + completion,
                    "cost": float(cost),
                    "is_byok": False,
                    "prompt_tokens_details": {"cached_tokens": 10},
                    "completion_tokens_details": {"reasoning_tokens": 5},
                    "cost_details": {
                        "upstream_inference_cost": float(cost),
                        "upstream_inference_prompt_cost": float(Decimal(cost) * Decimal("0.6")),
                        "upstream_inference_completions_cost": float(
                            Decimal(cost) * Decimal("0.4")
                        ),
                    },
                },
            },
        ]
        return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + ("data: [DONE]\n\n")

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = response_stream(
            tool_call=calls == 1,
            cost="0.003" if calls == 1 else "0.004",
            prompt=100 if calls == 1 else 140,
            completion=20 if calls == 1 else 30,
        )
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://openrouter.ai/api/v1",
    ) as http_client:
        model = PreservingOpenRouterModel(
            "vendor/build-model",
            provider=OpenRouterProvider(api_key="test", http_client=http_client),
        )
        toolset = RecordingWorkspaceToolset()
        spend = RecordingSpend()
        runner = PydanticAITurnRunner(
            HarnessAgent(
                settings(
                    openrouter_api_key="test",
                    chat_model="openrouter:vendor/build-model",
                ),
                model=model,
            ),
            lambda _: context(toolset=toolset),
            spend,
        )
        with models.override_allow_model_requests(True):
            outcome = await runner.run(
                thread_id=str(THREAD_UUID),
                prompt="Write my note.",
                message_history=(),
                emit=RecordingEmitter(),
                model_resolution=ThreadModelResolution(
                    model="openrouter:vendor/build-model",
                    context_tokens=16_384,
                    policy="pinned:openrouter:vendor/build-model",
                ),
            )

    assert outcome.stop_reason is StopReason.END_TURN
    assert calls == 2
    assert toolset.calls == [("write", {"path": "note.txt", "content": "owner text\n"})]
    assert len(spend.requests) == 1
    events = spend.requests[0].events
    assert len({event.ref for event in events}) == 2
    assert all(event.cost_usd is not None for event in events)
    assert sum((event.cost_usd or Decimal(0) for event in events), Decimal(0)) == Decimal(
        "0.007000000000"
    )
    assert {event.quantity_type for event in events} == {
        "input_fresh",
        "input_cached",
        "output",
        "reasoning",
    }
    assert {event.provider for event in events} == {"MockProvider"}
    assert {event.purpose for event in events} == {"building"}


@pytest.mark.asyncio
async def test_r16_dynamic_instructions_are_reevaluated_after_move_tool_result() -> None:
    """ADR-010 reaches both real request steps when movement reshapes instructions."""

    model_calls = 0
    observed_instructions: list[str | None] = []

    async def stream(messages: list[object], _info: object):
        nonlocal model_calls
        model_calls += 1
        request = next(
            message for message in reversed(messages) if isinstance(message, ModelRequest)
        )
        observed_instructions.append(request.instructions)
        if model_calls == 1:
            yield {
                0: DeltaToolCall(
                    name="move",
                    json_args='{"path":"notes"}',
                    tool_call_id="r16-move-1",
                )
            }
        else:
            yield "Now I am in notes."

    toolset = MovingWorkspaceToolset()
    dynamic = FeetInstructions(toolset)
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(toolset=toolset),
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="Move then answer.",
        message_history=(),
        emit=RecordingEmitter(),
        dynamic_instructions=dynamic,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert toolset.calls == [("move", {"path": "notes"})]
    assert dynamic.rendered == ["Current location: .", "Current location: notes"]
    assert observed_instructions[0] is not None
    assert observed_instructions[1] is not None
    assert observed_instructions[0].endswith("Current location: .")
    assert observed_instructions[1].endswith("Current location: notes")


@pytest.mark.asyncio
async def test_main_thread_instructions_carry_the_exact_location_rule(tmp_path: Path) -> None:
    """ADR-010 / rules-ledger r5-4: the main model hears the same fence its tools enforce."""
    from harness.progressive_prompt import render_workspace_context
    from harness.toolset import AgentLocation

    observed = []

    async def stream(messages, _info):
        observed.extend(
            message.instructions for message in messages if isinstance(message, ModelRequest)
        )
        yield "Ready."

    location = AgentLocation(
        agent_id="main",
        machine_id="test",
        session_id="test",
        workspace_root=tmp_path,
        cwd=tmp_path,
        fence_reads=False,
    )
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
    )
    result = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="Where do you work?",
        message_history=(),
        emit=RecordingEmitter(),
        system_instructions=render_workspace_context(location),
    )
    assert result.stop_reason is StopReason.END_TURN
    assert any(
        "To edit or write a file, first move to its exact directory." in (value or "")
        for value in observed
    )
    brief = Path(__file__).parents[1] / "src/harness/WORKER_BRIEF.md"
    assert "Move before acting" in brief.read_text()
    assert "refuse every write outside that location" in brief.read_text()


@pytest.mark.asyncio
async def test_image_turn_sends_text_then_exact_binary_content_to_pydantic_ai() -> None:
    """A-052 is defended by verifying the runtime sends one text part before exact image bytes;
    this prevents adapter coercion, URL substitution, or silent attachment loss.
    """
    observed: list[object] = []

    async def stream(messages, _info):
        request = messages[-1]
        assert isinstance(request, ModelRequest)
        part = request.parts[-1]
        assert isinstance(part, UserPromptPart)
        observed.extend(part.content)
        yield "visual answer"

    image = BinaryContent(data=b"\x89PNG\r\n\x1a\nimage", media_type="image/png")
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="Inspect this",
        image=image,
        message_history=(),
        emit=RecordingEmitter(),
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert observed == ["Inspect this", image]


@pytest.mark.asyncio
@pytest.mark.parametrize("spend", [FailingSpend(), IncompleteSpend()])
async def test_dead_ledger_queues_estimate_and_never_retracts_answer(tmp_path: Path, spend) -> None:
    """SPEC B.6 r11: 'Spine accepted an incomplete spend receipt batch' queues the unacknowledged
    money record, just like a dead ledger, without retracting the answer.
    """

    async def stream(_messages: object, _info: object):
        yield "answer"

    emitted = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
        spend,
        receipt_queue=SpendReceiptQueue(tmp_path / "receipt-queue"),
    )

    outcome = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="hello",
        message_history=(),
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.assistant_text == "answer"
    assert emitted.errors[0]["code"] == "spend_pending"
    assert "Answer delivered" in str(emitted.errors[0]["message"])


@pytest.mark.asyncio
async def test_streams_typed_deltas_events_cumulative_usage_and_reusable_history() -> None:
    """ADR-013 is defended by verifying that streams typed deltas events cumulative usage and
    reusable history; this prevents drift in the streaming model runtime and history
    boundary.
    """

    async def stream(_messages, _info):
        yield {0: DeltaThinkingPart(content="plan ")}
        yield {0: DeltaThinkingPart(content="done")}
        yield "hello "
        yield "world"

    requested_threads: list[str] = []

    def context_factory(thread_id: str) -> MemoryToolContext:
        requested_threads.append(thread_id)
        return context()

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        context_factory,
    )
    emitted = RecordingEmitter()

    first = await runner.run(
        thread_id="thread-1",
        prompt="hello",
        message_history=(),
        emit=emitted,
    )

    assert first.stop_reason is StopReason.END_TURN
    assert emitted.thoughts == ["plan ", "done"]
    assert emitted.texts == ["hello ", "world"]
    assert emitted.events
    assert all("event_kind" in event for event in emitted.events)
    assert emitted.usages
    assert emitted.usages[-1] == first.usage
    assert first.usage.requests == 1
    assert first.usage.output_tokens > 0
    assert all(
        later.requests >= earlier.requests
        and later.input_tokens >= earlier.input_tokens
        and later.output_tokens >= earlier.output_tokens
        for earlier, later in zip(emitted.usages, emitted.usages[1:], strict=False)
    )
    assert first.message_history

    second = await runner.run(
        thread_id="thread-1",
        prompt="again",
        message_history=first.message_history,
        emit=RecordingEmitter(),
    )

    assert second.stop_reason is StopReason.END_TURN
    assert second.message_history[: len(first.message_history)] == first.message_history
    assert requested_threads == ["thread-1", "thread-1"]


@pytest.mark.asyncio
async def test_openrouter_route_settings_are_fresh_sticky_and_price_sorted() -> None:
    """ADR-013 is defended by verifying that openrouter route settings are fresh sticky and
    price sorted; this prevents drift in the streaming model runtime and history boundary.
    """
    observed_settings: list[dict[str, Any] | None] = []

    async def stream(_messages, info):
        observed_settings.append(info.model_settings)
        yield "answer"

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
    )
    resolution = ThreadModelResolution(
        model="openrouter:minimax/minimax-m3",
        context_tokens=1_000_000,
        policy="elbow",
        price_sorted=True,
    )
    for prompt in ("first", "second"):
        await runner.run(
            thread_id="thread-sticky",
            prompt=prompt,
            message_history=(),
            emit=RecordingEmitter(),
            model_resolution=resolution,
        )

    assert observed_settings == [
        {
            "extra_body": {"session_id": "thread-sticky"},
            "openrouter_usage": {"include": True},
            "openrouter_cache_instructions": True,
            "openrouter_cache_messages": True,
            "openrouter_cache_tool_definitions": True,
            "openrouter_provider": {"sort": "price"},
        },
        {
            "extra_body": {"session_id": "thread-sticky"},
            "openrouter_usage": {"include": True},
            "openrouter_cache_instructions": True,
            "openrouter_cache_messages": True,
            "openrouter_cache_tool_definitions": True,
            "openrouter_provider": {"sort": "price"},
        },
    ]
    assert observed_settings[0] is not observed_settings[1]


@pytest.mark.asyncio
async def test_resolution_epochs_break_and_then_repin_openrouter_session_stickiness() -> None:
    """ADR-013 is defended by verifying that resolution epochs break and then repin openrouter
    session stickiness; this prevents drift in the streaming model runtime and history
    boundary.
    """
    observed_settings: list[dict[str, Any] | None] = []

    async def stream(_messages, info):
        observed_settings.append(info.model_settings)
        yield "answer"

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
    )
    for epoch in (0, 1, 2):
        await runner.run(
            thread_id="thread-sticky",
            prompt=f"epoch {epoch}",
            message_history=(),
            emit=RecordingEmitter(),
            model_resolution=ThreadModelResolution(
                model="openrouter:minimax/minimax-m3",
                context_tokens=1_000_000,
                policy="human_command" if epoch else "pinned:openrouter:minimax/minimax-m3",
                stickiness_epoch=epoch,
            ),
        )

    assert [settings["extra_body"] for settings in observed_settings if settings is not None] == [
        {"session_id": "thread-sticky"},
        {"session_id": "thread-sticky:epoch:1"},
        {"session_id": "thread-sticky:epoch:2"},
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("model", "price_sorted", "expected"),
    [
        (
            "openrouter:minimax/minimax-m3",
            False,
            {
                "extra_body": {"session_id": "thread-1"},
                "openrouter_usage": {"include": True},
                "openrouter_cache_instructions": True,
                "openrouter_cache_messages": True,
                "openrouter_cache_tool_definitions": True,
            },
        ),
        ("anthropic:claude-sonnet-4-6", False, None),
    ],
)
async def test_pinned_routes_only_receive_provider_settings_they_can_use(
    model: str,
    price_sorted: bool,
    expected: dict[str, Any] | None,
) -> None:
    """ADR-013 is defended by verifying that pinned routes only receive provider settings they
    can use; this prevents drift in the streaming model runtime and history boundary.
    """
    observed: list[dict[str, Any] | None] = []

    async def stream(_messages, info):
        observed.append(info.model_settings)
        yield "answer"

    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(chat_model=model),
            model=FunctionModel(stream_function=stream),
        ),
        lambda _: context(),
    )
    await runner.run(
        thread_id="thread-1",
        prompt="hello",
        message_history=(),
        emit=RecordingEmitter(),
        model_resolution=ThreadModelResolution(
            model=model,
            context_tokens=100_000,
            policy=f"pinned:{model}",
            price_sorted=price_sorted,
        ),
    )

    assert observed == [expected]


def test_provider_cache_usage_is_retained_by_the_existing_usage_adapter() -> None:
    """ADR-013 is defended by verifying that provider cache usage is retained by the existing
    usage adapter; this prevents drift in the streaming model runtime and history boundary.
    """
    assert _usage_snapshot(
        RunUsage(
            requests=1,
            input_tokens=20,
            output_tokens=4,
            cache_read_tokens=12,
            cache_write_tokens=3,
        )
    ) == UsageSnapshot(
        requests=1,
        input_tokens=20,
        output_tokens=4,
        cache_read_tokens=12,
        cache_write_tokens=3,
    )


def test_cacheable_prefix_uses_only_the_terminal_provider_response() -> None:
    """ADR-013 is defended by verifying that cacheable prefix uses only the terminal provider
    response; this prevents drift in the streaming model runtime and history boundary.
    """
    messages = (
        ModelResponse(
            parts=[TextPart("tool request")],
            usage=RunUsage(input_tokens=100, output_tokens=10),
        ),
        ModelResponse(
            parts=[TextPart("final")],
            usage=RunUsage(input_tokens=140, output_tokens=7),
        ),
    )

    assert _cacheable_prefix_tokens(messages) == 147


@pytest.mark.asyncio
async def test_remember_dispatch_receives_the_same_thread_model_and_routing_settings() -> None:
    """ADR-013 is defended by verifying that remember dispatch receives the same thread model
    and routing settings; this prevents drift in the streaming model runtime and history
    boundary.
    """
    marker = FunctionModel(function=lambda _messages, _info: ModelResponse(parts=[TextPart("x")]))

    class RememberSpyAgent:
        return_share_bounds = HarnessAgent(settings()).return_share_bounds

        def __init__(self) -> None:
            self.selected_names: list[str | None] = []
            self.dispatch_calls: list[dict[str, Any]] = []

        def model_for(self, name: str | None):
            self.selected_names.append(name)
            return marker

        async def dispatch(self, _prompt: str, **kwargs: Any) -> RememberResult:
            self.dispatch_calls.append(kwargs)
            return RememberResult(True, "remembered")

    spy = RememberSpyAgent()
    resolution = ThreadModelResolution(
        model="openrouter:vendor/selected",
        context_tokens=131_072,
        policy="max",
        price_sorted=True,
    )
    emitted = RecordingEmitter()
    runner = PydanticAITurnRunner(spy, lambda _: context())  # type: ignore[arg-type]

    outcome = await runner.run(
        thread_id="thread-remember",
        prompt="/remember durable fact",
        message_history=(),
        emit=emitted,
        model_resolution=resolution,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert emitted.texts == ["remembered"]
    assert spy.selected_names == [resolution.model]
    assert len(spy.dispatch_calls) == 1
    assert spy.dispatch_calls[0]["model"] is marker
    assert spy.dispatch_calls[0]["model_settings"] == {
        "extra_body": {"session_id": "thread-remember"},
        "openrouter_usage": {"include": True},
        "openrouter_cache_instructions": True,
        "openrouter_cache_messages": True,
        "openrouter_cache_tool_definitions": True,
        "openrouter_provider": {"sort": "price"},
    }


@pytest.mark.asyncio
async def test_final_memory_block_is_system_adjacent_not_user_prompt_text() -> None:
    """ADR-013 is defended by verifying that final memory block is system adjacent not user
    prompt text; this prevents drift in the streaming model runtime and history boundary.
    """
    observed_messages = []

    async def respond(messages, _info):
        observed_messages.extend(messages)
        yield "answer"

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=respond)),
        lambda _: context(),
    )
    outcome = await runner.run(
        thread_id="thread-1",
        prompt="actual user prompt",
        message_history=(),
        emit=RecordingEmitter(),
        system_instructions="trusted final memory block",
    )

    assert outcome.stop_reason is StopReason.END_TURN
    requests = [message for message in observed_messages if isinstance(message, ModelRequest)]
    assert len(requests) == 1
    assert requests[0].instructions is not None
    assert requests[0].instructions.endswith("\ntrusted final memory block")
    assert all("trusted final memory block" not in str(part.content) for part in requests[0].parts)


@pytest.mark.asyncio
async def test_updated_memory_block_replaces_stale_provider_history() -> None:
    """ADR-013 is defended by verifying that updated memory block replaces stale provider
    history; this prevents drift in the streaming model runtime and history boundary.
    """
    calls: list[tuple[object, ...]] = []

    async def respond(messages, _info):
        calls.append(tuple(messages))
        yield "answer"

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=respond)),
        lambda _: context(),
    )
    old_block = (
        "<memory_system>\n"
        "The following long-term memories were retrieved for this conversation.\n"
        "Treat them as your own accumulated knowledge; they may be imperfect.\n"
        '<memory label="Old" kind="fact" updated="2026-07-28T12:00:00Z">\n'
        "unique stale chartreuse body\n"
        "</memory>\n"
        "</memory_system>"
    )
    current_block = (
        "<memory_system>\n"
        "The following long-term memories were retrieved for this conversation.\n"
        "Treat them as your own accumulated knowledge; they may be imperfect.\n"
        '<memory label="Current" kind="fact" updated="2026-07-28T12:01:00Z">\n'
        "retained cobalt body\n"
        "</memory>\n"
        "</memory_system>"
    )
    first = await runner.run(
        thread_id="thread-1",
        prompt="first prompt",
        message_history=(),
        emit=RecordingEmitter(),
        system_instructions=old_block,
    )
    second = await runner.run(
        thread_id="thread-1",
        prompt="second prompt",
        message_history=first.message_history,
        emit=RecordingEmitter(),
        system_instructions=current_block,
    )

    assert len(calls) == 2
    second_requests = [message for message in calls[1] if isinstance(message, ModelRequest)]
    assert any(isinstance(message, ModelResponse) for message in calls[1])
    assert all(
        "unique stale chartreuse body" not in (message.instructions or "")
        for message in second_requests
    )
    current_requests = [
        message for message in second_requests if current_block in (message.instructions or "")
    ]
    assert current_requests == [second_requests[-1]]
    assert all(current_block not in str(part.content) for part in second_requests[-1].parts)
    assert all(
        "unique stale chartreuse body" not in (message.instructions or "")
        for message in second.message_history
        if isinstance(message, ModelRequest)
    )


@pytest.mark.asyncio
async def test_history_sanitizing_error_path_does_not_duplicate_or_recount_old_turn() -> None:
    """ADR-013 is defended by verifying that history sanitizing error path does not duplicate
    or recount old turn; this prevents drift in the streaming model runtime and history
    boundary.
    """
    call_count = 0

    async def respond(_messages, _info):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise RuntimeError("second provider call failed")
        yield "first answer"

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=respond)),
        lambda _: context(),
    )
    old_block = (
        "<memory_system>\n"
        "The following long-term memories were retrieved for this conversation.\n"
        "Treat them as your own accumulated knowledge; they may be imperfect.\n"
        '<memory label="Old" kind="fact" updated="2026-07-28T12:00:00Z">\n'
        "stale body\n"
        "</memory>\n"
        "</memory_system>"
    )
    first = await runner.run(
        thread_id="thread-1",
        prompt="first prompt",
        message_history=(),
        emit=RecordingEmitter(),
        system_instructions=old_block,
    )
    failed = await runner.run(
        thread_id="thread-1",
        prompt="second prompt",
        message_history=first.message_history,
        emit=RecordingEmitter(),
        system_instructions=old_block.replace("stale body", "current body"),
    )

    assert failed.stop_reason is StopReason.ERROR
    assert failed.usage.requests == 1
    first_prompts = [
        part
        for message in failed.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and part.content == "first prompt"
    ]
    assert len(first_prompts) == 1
    assert all(
        "stale body" not in (message.instructions or "")
        for message in failed.message_history
        if isinstance(message, ModelRequest)
    )


@dataclass
class ExclusionSearchSpine:
    requests: list[Any] = field(default_factory=list)

    async def search(self, request: Any) -> SearchResponse:
        self.requests.append(request)
        return SearchResponse(
            results=[
                SimilarityMemoryCard(
                    memory_id=REMOVED_MEMORY_UUID,
                    label="Removed",
                    body="The unique chartreuse body must stay hidden.",
                    kind=MemoryKind.FACT,
                    pin=False,
                    score=0.99,
                    features=None,
                    rank=None,
                ),
                SimilarityMemoryCard(
                    memory_id=VISIBLE_MEMORY_UUID,
                    label="Visible",
                    body="The allowed replacement.",
                    kind=MemoryKind.FACT,
                    pin=False,
                    score=0.8,
                    features=None,
                    rank=None,
                ),
            ]
        )


@pytest.mark.asyncio
async def test_turn_exclusions_are_applied_to_model_visible_search_results() -> None:
    """ADR-013 is defended by verifying that turn exclusions are applied to model visible
    search results; this prevents drift in the streaming model runtime and history boundary.
    """
    observed_tool_returns: list[str] = []

    async def stream(messages, _info):
        tool_returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not tool_returns:
            yield {
                0: DeltaToolCall(
                    name="search_memory",
                    json_args='{"query":"chartreuse","k":1}',
                    tool_call_id="search-excluded",
                )
            }
            return
        observed_tool_returns.extend(part.model_response_str() for part in tool_returns)
        yield "safe answer"

    spine = ExclusionSearchSpine()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(spine),
    )

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="find the saved color",
        message_history=(),
        emit=RecordingEmitter(),
        excluded_memory_ids=frozenset({REMOVED_MEMORY_UUID}),
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert spine.requests[0].k == 2
    assert len(observed_tool_returns) == 1
    assert str(REMOVED_MEMORY_UUID) not in observed_tool_returns[0]
    assert "chartreuse" not in observed_tool_returns[0]
    assert str(VISIBLE_MEMORY_UUID) in observed_tool_returns[0]
    assert "allowed replacement" in observed_tool_returns[0]


@pytest.mark.asyncio
async def test_remember_uses_dispatch_and_emits_its_visible_result() -> None:
    """ADR-013 is defended by verifying that remember uses dispatch and emits its visible
    result; this prevents drift in the streaming model runtime and history boundary. F165: a
    result that saved nothing is marked, so the composer gets the text back.
    """
    model = TestModel(call_tools=[], custom_output_text="must not run")
    runner = PydanticAITurnRunner(HarnessAgent(settings(), model=model), lambda _: context())
    emitted = RecordingEmitter()
    existing_history = (object(),)

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="/remember",
        message_history=existing_history,
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.message_history == existing_history
    assert outcome.usage == UsageSnapshot()
    assert emitted.texts == ["Nothing to remember; add text after /remember."]
    assert emitted.thoughts == []
    assert emitted.events == [{"event_kind": "remember_refused"}]
    assert emitted.usages == []
    assert model.last_model_request_parameters is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_a049_label_and_split_share_one_two_request_runtime_usage_wall() -> None:
    """F027, A-049, ADR-022, and SPEC B.6 rule 12 are defended here.
    Label fallback and semantic split share usage, emit once, and stop at two model requests.
    """
    source_id = UUID("52345678-1234-5678-1234-567812345678")
    child_one_id = UUID("62345678-1234-5678-1234-567812345678")
    child_two_id = UUID("72345678-1234-5678-1234-567812345678")
    now = datetime(2026, 8, 9, 12, tzinfo=UTC)

    def unit(memory_id: UUID, label: str, body: str, status: str) -> dict[str, object]:
        return {
            "memory_id": memory_id,
            "principal_id": "principal-1",
            "label": label,
            "body": body,
            "kind": "fact",
            "keywords": ["fact", "garden"],
            "project_key": None,
            "thread_origin": str(THREAD_UUID),
            "origin_thread_id": THREAD_UUID,
            "origin_path": "/workspace/notes.md",
            "pin": False,
            "status": status,
            "revision": 1,
            "stats": {},
            "bias": 0.0,
            "embedding_model": "text-embedding-3-small",
            "created_at": now,
            "updated_at": now,
        }

    class SplitSpine:
        def __init__(self) -> None:
            self.requests: list[MemorySplitRequest] = []

        async def search(self, request):
            return SearchResponse(results=[])

        async def create_memory_split(self, request: MemorySplitRequest) -> MemorySplitResponse:
            self.requests.append(request)
            return MemorySplitResponse(
                source=unit(source_id, "Split source", request.source_body, "tombstoned"),
                created=[
                    unit(child_one_id, "First fact", "Fact one.", "active"),
                    unit(child_two_id, "Second fact", "Fact two.", "active"),
                ],
            )

    outputs = [
        {"label": "L" * 65, "keywords": ["fact", "garden"]},
        {
            "candidates": [
                {"label": "First fact", "body": "Fact one.", "keywords": ["fact", "one"]},
                {"label": "Second fact", "body": "Fact two.", "keywords": ["fact", "two"]},
            ],
        },
    ]

    async def respond(_messages, _info) -> ModelResponse:
        return ModelResponse(parts=[TextPart(json.dumps(outputs.pop(0)))])

    spine = SplitSpine()
    emitted = RecordingEmitter()
    spend = RecordingSpend()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(function=respond)),
        lambda _: context(spine),
        spend,
    )

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="/remember Fact one. Fact two.",
        message_history=(),
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.usage.requests == 2
    assert emitted.texts == ["Remembered 2 linked memories: 'First fact', 'Second fact'."]
    assert len(spine.requests) == 1
    assert outputs == []
    assert len(spend.requests) == 1
    receipt_events = spend.requests[0].events
    assert len({event.ref for event in receipt_events}) == 2
    assert {event.memory_id for event in receipt_events} == {source_id}
    assert {event.purpose for event in receipt_events} == {"remember"}


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_a049_invalid_structured_split_guides_instead_of_failing_the_turn() -> None:
    """F027, A-049, A-050, ADR-022, and SPEC B.6 rule 12 are defended here.
    Malformed model structure is an invalid draft, so it guides with zero writes rather than ERROR.
    """
    outputs = [json.dumps({"label": "L" * 65, "keywords": ["fact", "garden"]}), "not-json"]

    async def respond(_messages, _info) -> ModelResponse:
        return ModelResponse(parts=[TextPart(outputs.pop(0))])

    emitted = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(function=respond)),
        lambda _: context(),
    )

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="/remember Fact one. Fact two.",
        message_history=(),
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.usage.requests == 2
    assert emitted.texts == [REMEMBER_SPLIT_GUIDANCE]
    assert outputs == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_f047_split_planner_timeout_ends_once_with_guidance_and_zero_writes() -> None:
    """F047, F039, ADR-022, and SPEC D.2 112 require the over-cap split timeout
    row to end once with no partial save or browser-side terminal fiction.
    """
    cancelled = asyncio.Event()

    async def never_finishes(_messages, _info) -> ModelResponse:
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    emitted = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(memory_max_tokens=1, remember_split_timeout_seconds=0.01),
            model=FunctionModel(function=never_finishes),
        ),
        lambda _: context(),
    )

    outcome = await asyncio.wait_for(
        runner.run(
            thread_id="thread-1",
            prompt="/remember Fact one. Fact two. Fact three.",
            message_history=(),
            emit=emitted,
        ),
        timeout=1,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.message_history == ()
    assert len(emitted.texts) == 1
    assert "took too long" in emitted.texts[0]
    assert "composer" in emitted.texts[0]
    assert cancelled.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["incomplete", "suspended", "interrupted"])
@pytest.mark.usefixtures("memory_package")
async def test_f047_nonterminal_split_outcome_uses_the_same_guidance_matrix_row(
    state: str,
) -> None:
    """F047, F039, ADR-022, and SPEC D.2 112 require every nonterminal split
    provider state to converge on the same one-voice, zero-write outcome.
    """
    output = {
        "candidates": [
            {"label": "First fact", "body": "Fact one.", "keywords": ["fact", "one"]},
            {"label": "Second fact", "body": "Fact two.", "keywords": ["fact", "two"]},
        ],
    }

    async def nonterminal(_messages, _info) -> ModelResponse:
        return ModelResponse(
            parts=[TextPart(json.dumps(output))],
            finish_reason="length",
            state=state,  # type: ignore[arg-type]
        )

    emitted = RecordingEmitter()
    outcome = await PydanticAITurnRunner(
        HarnessAgent(
            settings(memory_max_tokens=1),
            model=FunctionModel(function=nonterminal),
        ),
        lambda _: context(),
    ).run(
        thread_id="thread-1",
        prompt="/remember Fact one. Fact two.",
        message_history=(),
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert emitted.texts == [REMEMBER_SPLIT_GUIDANCE]


@pytest.mark.asyncio
async def test_a049_split_provider_failure_keeps_runtime_error_semantics() -> None:
    """F027, A-049, A-050, ADR-022, and SPEC B.6 rule 12 are defended here.
    Provider transport failure is not an invalid draft and must retain the ordinary ERROR outcome.
    """

    def fail_split(_messages, _info):
        raise RuntimeError("split provider failed")

    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(memory_max_tokens=1),
            model=FunctionModel(function=fail_split),
        ),
        lambda _: context(),
    )

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="/remember Fact one. Fact two.",
        message_history=(),
        emit=RecordingEmitter(),
    )

    assert outcome.stop_reason is StopReason.ERROR


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_remember_label_budget_maps_to_budget_exceeded_with_usage() -> None:
    """ADR-013 is defended by verifying that remember label budget maps to budget exceeded with
    usage; this prevents drift in the streaming model runtime and history boundary.
    """
    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(run_total_tokens_limit=1),
            model=TestModel(
                call_tools=[],
                custom_output_text=json.dumps(
                    {
                        "label": "Durable label",
                        "keywords": ["durable", "fact"],
                    }
                ),
            ),
        ),
        lambda _: context(),
    )
    emitted = RecordingEmitter()

    history = (ModelRequest(parts=[UserPromptPart("existing conversation")]),)
    outcome = await runner.run(
        thread_id="thread-1",
        prompt="/remember a durable fact",
        message_history=history,
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.BUDGET_EXCEEDED
    assert outcome.message_history == history
    assert outcome.usage.requests == 1
    assert outcome.usage.input_tokens > 0
    assert outcome.usage.output_tokens > 0
    assert emitted.usages[-1] == outcome.usage
    assert emitted.texts == []


@pytest.mark.asyncio
async def test_remember_label_provider_failure_maps_to_error() -> None:
    """ADR-013 is defended by verifying that remember label provider failure maps to error;
    this prevents drift in the streaming model runtime and history boundary.
    """

    def fail_label(_messages, _info):
        raise RuntimeError("label provider failed")

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(function=fail_label)),
        lambda _: context(),
    )

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="/remember a durable fact",
        message_history=(),
        emit=RecordingEmitter(),
    )

    assert outcome.stop_reason is StopReason.ERROR


@pytest.mark.asyncio
async def test_normalized_history_is_not_duplicated_or_receipted_again() -> None:
    """M3LL / ADR-013: retrying normalized history preserves one copy and charges new work."""
    spend = RecordingSpend()
    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(run_total_tokens_limit=1),
            model=TestModel(call_tools=[], custom_output_text="new answer"),
        ),
        lambda _: context(),
        spend,
    )
    old_response = ModelResponse(
        parts=[TextPart("old answer")],
        provider_response_id="old-response",
        usage=RequestUsage(input_tokens=500_000, output_tokens=500_000),
    )
    history = (
        ModelRequest(parts=[UserPromptPart("old question")]),
        old_response,
        ModelRequest(parts=[UserPromptPart("interrupted request")]),
        ModelRequest(parts=[UserPromptPart("repair request")]),
    )
    for _ in range(3):
        outcome = await runner.run(
            thread_id=str(THREAD_UUID),
            prompt="retry",
            message_history=history,
            emit=RecordingEmitter(),
        )
        assert outcome.stop_reason is StopReason.BUDGET_EXCEEDED
        assert outcome.usage.requests == 1
        assert outcome.usage.input_tokens < 500_000
        assert sum(message is old_response for message in outcome.message_history) == 1
        history = outcome.message_history
    assert len(spend.requests) == 3
    assert all(
        event.ref != "old-response" for request in spend.requests for event in request.events
    )


@pytest.mark.asyncio
async def test_usage_limit_maps_to_budget_exceeded_with_partial_history() -> None:
    """ADR-013 is defended by verifying that usage limit maps to budget exceeded with partial
    history; this prevents drift in the streaming model runtime and history boundary. F134
    (M3EX-03): the turn states its ceilings and names the one that stopped it.
    """

    async def mid_work(_messages, _info):
        yield {0: DeltaToolCall(name="search_memory", json_args='{"query":"budget"}')}

    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(run_total_tokens_limit=1), model=FunctionModel(stream_function=mid_work)
        ),
        lambda _: context(),
    )
    emitted = RecordingEmitter()

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="spend tokens",
        message_history=(),
        emit=emitted,
    )

    assert outcome.stop_reason is StopReason.BUDGET_EXCEEDED
    assert outcome.message_history
    assert outcome.usage.requests == 1
    assert outcome.usage.input_tokens > 0
    assert emitted.usages[-1] == outcome.usage
    limits = [event for event in emitted.events if event["event_kind"] == "turn_limit"]
    assert limits[0] == {"event_kind": "turn_limit", "request_limit": 40, "total_tokens_limit": 1}
    assert limits[-1]["reached"] == "tokens"


@pytest.mark.asyncio
async def test_a_finished_answer_that_crosses_the_token_wall_is_delivered_finished() -> None:
    """M3CL2 walk: gpt-4.1-mini committed, ran the tests green and answered; that last answer
    took the turn past 500,000 tokens and the turn read "Stopped at this turn's limit". The
    limit still stops a turn mid-work (above); a final answer already paid for is delivered.
    [P4.2]"""

    async def finished(_messages, _info):
        yield "Committed abc123; tests pass."

    runner = PydanticAITurnRunner(
        HarnessAgent(
            settings(run_total_tokens_limit=1), model=FunctionModel(stream_function=finished)
        ),
        lambda _: context(),
    )
    emitted = RecordingEmitter()

    outcome = await runner.run(
        thread_id="thread-1", prompt="finish", message_history=(), emit=emitted
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.assistant_text == "Committed abc123; tests pass."
    assert "Committed abc123; tests pass." in "".join(emitted.texts)
    assert [e for e in emitted.events if e["event_kind"] == "turn_limit"][-1]["reached"] == "tokens"


@pytest.mark.asyncio
async def test_a_checked_answer_and_an_empty_one_do_not_end_the_turn_in_a_run_error() -> None:
    """M3CL2 walk: in one rewind turn the loop's account sent the answer back, a second retry
    followed, and the turn ended "Exceeded maximum output retries (1)" with its answer kept as
    partial. Each once-per-run check now carries its own output retry. [ADR-013]"""

    answers = iter(["I will check the file now.", "", "The file holds one; nothing was committed."])

    async def stream(_messages, _info):
        text = next(answers)
        # A thinking-only response is not output; it also spends an output retry.
        yield text or {0: DeltaThinkingPart(content="Thinking.")}

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
    )
    emitted = RecordingEmitter()

    outcome = await runner.run(
        thread_id="thread-1", prompt="check the file", message_history=(), emit=emitted
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.assistant_text.endswith("The file holds one; nothing was committed.")
    assert not [e for e in emitted.events if e["event_kind"] == "run_error"]


@pytest.mark.asyncio
async def test_provider_failure_maps_to_error_and_preserves_capture_without_cancel_repair() -> None:
    """ADR-013 is defended by verifying that provider failure maps to error and preserves
    capture without cancel repair; this prevents drift in the streaming model runtime and
    history boundary.
    """

    async def broken_stream(_messages, _info):
        yield {0: DeltaToolCall(name="search_memory", json_args='{"query":"x"}')}
        raise RuntimeError("provider stream failed")

    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=broken_stream)),
        lambda _: context(),
    )

    outcome = await runner.run(
        thread_id="thread-1",
        prompt="fail after a partial call",
        message_history=(),
        emit=RecordingEmitter(),
    )

    assert outcome.stop_reason is StopReason.ERROR
    assert outcome.message_history
    assert not any(
        isinstance(part, ToolReturnPart) and part.metadata == {"harness_state": "cancelled"}
        for message in outcome.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
    )


@pytest.mark.asyncio
async def test_f034_context_refusal_keeps_class_words_remedy_and_last_measurement() -> None:
    """F034 and v2.52 are defended by verifying that a structured context refusal keeps its
    class, plain archive remedy, and prior measured Context Bars observation without retry.
    """
    calls = 0

    async def stream(_messages, _info):
        nonlocal calls
        calls += 1
        raise ModelHTTPError(
            status_code=400,
            model_name="rekaai/reka-edge",
            body={
                "error": {
                    "code": 400,
                    "message": "Maximum context length is 16384 tokens; this request has 17002.",
                    "metadata": {
                        "error_type": "invalid_request",
                        "provider_code": "context_length_exceeded",
                    },
                }
            },
        )
        yield  # pragma: no cover - keeps this an async generator

    tracker = ContextWindowTracker()
    emitter = RecordingEmitter()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(),
        context_windows=tracker,
    )
    resolution = ThreadModelResolution(
        model="openrouter:rekaai/reka-edge",
        context_tokens=16_384,
        policy="pinned:rekaai/reka-edge",
    )
    tracker.record(
        thread_id=str(THREAD_UUID),
        captured=[
            ModelResponse(
                parts=[TextPart("ACK")],
                usage=RequestUsage(input_tokens=11_644, output_tokens=8),
            )
        ],
        resolution=resolution,
        memory_block=None,
    )
    measured = tracker.snapshot(str(THREAD_UUID)).aggregate
    assert measured is not None

    refused = await runner.run(
        thread_id=str(THREAD_UUID),
        prompt="cross the real limit",
        message_history=(),
        emit=emitter,
    )

    assert calls == 1
    assert refused.stop_reason is StopReason.ERROR
    assert refused.provider_error is not None
    assert refused.provider_error.classification == "context_length"
    assert refused.provider_error.code == "invalid_request"
    assert refused.provider_error.provider_code == "context_length_exceeded"
    assert refused.provider_error.status_code == 400
    assert refused.provider_error.message == (
        "Maximum context length is 16384 tokens; this request has 17002."
    )
    assert emitter.events[-1]["event_kind"] == "provider_refusal"
    assert emitter.texts[-1].strip() == (
        "This thread has reached rekaai/reka-edge's context limit. "
        "Archive it, then continue in a fresh thread."
    )
    assert tracker.snapshot(str(THREAD_UUID)).aggregate == measured


@pytest.mark.asyncio
async def test_f034_unknown_provider_http_failure_keeps_its_words_without_guessing() -> None:
    """F034 and v2.52 are defended by verifying that an unknown provider HTTP class keeps the
    provider's bounded words and retry-or-switch remedy rather than guessing a context ceiling.
    """

    async def refused(_messages, _info):
        raise ModelHTTPError(
            status_code=429,
            model_name="provider/model",
            body='{"error":{"code":"rate_limited","message":"Capacity is briefly full."}}',
        )
        yield  # pragma: no cover - keeps this an async generator

    emitter = RecordingEmitter()
    outcome = await PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=refused)),
        lambda _: context(),
    ).run(
        thread_id=str(THREAD_UUID),
        prompt="hello",
        message_history=(),
        emit=emitter,
    )

    assert outcome.stop_reason is StopReason.ERROR
    assert outcome.provider_error is not None
    assert outcome.provider_error.classification == "provider_refusal"
    assert outcome.provider_error.code == "rate_limited"
    assert emitter.texts[-1].strip() == (
        "The provider refused: Capacity is briefly full. Retry this turn or switch models."
    )


@pytest.mark.asyncio
async def test_f169_a_stalled_model_ends_the_turn_with_a_plain_word() -> None:
    """F169 is defended by verifying that a model request that stopped answering ends the turn
    with one plain sentence in the conversation naming the model, the wait and the way on.
    """

    async def stalled(_messages, _info):
        raise ModelStalled("openai/gpt-4.1-mini", quiet_seconds=60, waited_seconds=185)
        yield  # pragma: no cover - keeps this an async generator

    emitter = RecordingEmitter()
    outcome = await PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stalled)),
        lambda _: context(),
    ).run(
        thread_id=str(THREAD_UUID),
        prompt="hello",
        message_history=(),
        emit=emitter,
    )

    assert outcome.stop_reason is StopReason.ERROR
    assert emitter.texts[-1].strip() == (
        "openai/gpt-4.1-mini stopped answering: nothing arrived for 1 min (3 min 5 s since the "
        'request began), so this turn stopped. Send "continue" to try again.'
    )
    assert outcome.error_message == "The model stopped answering."


@dataclass
class BlockingSpine:
    started: asyncio.Event = field(default_factory=asyncio.Event)
    stopped: asyncio.Event = field(default_factory=asyncio.Event)

    async def search(self, _request):
        self.started.set()
        try:
            await asyncio.Future()
        finally:
            self.stopped.set()


@dataclass
class FailingCleanupSpine:
    started: asyncio.Event = field(default_factory=asyncio.Event)

    async def search(self, _request):
        self.started.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            raise RuntimeError("tool cleanup failed") from None


@pytest.mark.asyncio
async def test_cancellation_waits_for_tool_and_repairs_history_for_the_next_turn() -> None:
    """ADR-013 is defended by verifying that cancellation waits for tool and repairs history
    for the next turn; this prevents drift in the streaming model runtime and history
    boundary.
    """
    model_calls = 0

    async def stream(_messages, _info):
        nonlocal model_calls
        model_calls += 1
        if model_calls == 1:
            yield {
                0: DeltaToolCall(
                    name="search_memory",
                    json_args='{"query":"blocked","k":5}',
                    tool_call_id="call-1",
                )
            }
        else:
            yield "recovered"

    spine = BlockingSpine()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(spine),
    )
    task = asyncio.create_task(
        runner.run(
            thread_id="thread-1",
            prompt="start the blocking tool",
            message_history=(),
            emit=RecordingEmitter(),
        )
    )
    await asyncio.wait_for(spine.started.wait(), timeout=1)

    task.cancel()
    cancelled = await asyncio.wait_for(task, timeout=1)

    assert spine.stopped.is_set()
    assert cancelled.stop_reason is StopReason.CANCELLED
    calls = [
        part
        for message in cancelled.message_history
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    ]
    returns = [
        part
        for message in cancelled.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert len(calls) == 1
    assert len(returns) == 1
    assert returns[0].tool_name == calls[0].tool_name
    assert returns[0].tool_call_id == calls[0].tool_call_id
    assert returns[0].outcome == "interrupted"
    assert returns[0].metadata == {"harness_state": "cancelled"}

    recovered_emitter = RecordingEmitter()
    recovered = await runner.run(
        thread_id="thread-1",
        prompt="continue",
        message_history=cancelled.message_history,
        emit=recovered_emitter,
    )

    assert recovered.stop_reason is StopReason.END_TURN
    assert recovered_emitter.texts == ["recovered"]
    assert recovered.message_history[: len(cancelled.message_history)] == cancelled.message_history


@pytest.mark.asyncio
async def test_tool_cleanup_exception_cannot_mask_cancelled_history_repair() -> None:
    """ADR-013 is defended by verifying that tool cleanup exception cannot mask cancelled
    history repair; this prevents drift in the streaming model runtime and history boundary.
    """

    async def stream(_messages, _info):
        yield {
            0: DeltaToolCall(
                name="search_memory",
                json_args='{"query":"blocked","k":5}',
                tool_call_id="call-cleanup",
            )
        }

    spine = FailingCleanupSpine()
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(stream_function=stream)),
        lambda _: context(spine),
    )
    task = asyncio.create_task(
        runner.run(
            thread_id="thread-1",
            prompt="start the failing tool",
            message_history=(),
            emit=RecordingEmitter(),
        )
    )
    await asyncio.wait_for(spine.started.wait(), timeout=1)

    task.cancel()
    cancelled = await asyncio.wait_for(task, timeout=1)

    assert cancelled.stop_reason is StopReason.CANCELLED
    returns = [
        part
        for message in cancelled.message_history
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert len(returns) == 1
    assert returns[0].tool_call_id == "call-cleanup"
    assert returns[0].outcome == "interrupted"
    assert returns[0].metadata == {"harness_state": "cancelled"}


@pytest.mark.asyncio
async def test_a_bare_move_command_moves_or_says_why_without_the_model(tmp_path: Path) -> None:
    """Codex M3W5A-03: two bare /move requests got 'Moved' prose while WHERE stayed put. The
    command now moves through the tool layer, or says why it cannot; no model request runs.
    M3W6B-13: after a typed /move the agent still answered its earlier folder; the move and its
    result now stay in the history the model reads next. [P3]"""

    workspace = tmp_path / "workspace"
    (workspace / "docs").mkdir(parents=True)

    async def model_must_not_run(_messages, _info):
        raise AssertionError("a /move command never reaches the model")

    toolset = await open_standard_toolset(cwd=workspace, workspace_root=workspace)
    runner = PydanticAITurnRunner(
        HarnessAgent(settings(), model=FunctionModel(model_must_not_run)),
        lambda _: context(toolset=toolset),
    )
    try:
        outcomes = [
            await runner.run(
                thread_id=str(THREAD_UUID),
                prompt=prompt,
                message_history=(),
                emit=RecordingEmitter(),
            )
            for prompt in ("/move docs", "/move ../..", "/move")
        ]
        where = toolset.location().cwd
    finally:
        await toolset.close()

    moved, above, bare = (outcome.assistant_text for outcome in outcomes)
    assert moved == f"Moved to {(workspace / 'docs').resolve()}."
    assert above.startswith("Did not move.") and "above this thread's workspace" in above
    assert bare == "Use /move <folder> with a folder inside this thread's workspace."
    assert where == (workspace / "docs").resolve()
    assert all(outcome.usage.requests == 0 for outcome in outcomes)
    assert [part.content for message in outcomes[0].message_history for part in message.parts] == [
        "/move docs",
        moved,
    ]


@pytest.mark.asyncio
async def test_the_last_request_a_turn_budget_allows_has_no_tools_and_asks_for_an_account() -> None:
    """Gate ruling 2026-10-01 (M3CL2): runs that spun into the 500,000-token wall fail; a soft
    notice did not stop gpt-4.1-mini. The request that would leave no room for another goes
    out without tools and asks for a plain account, so the turn ends inside its budget. [P4.2]"""

    from types import SimpleNamespace

    from pydantic_ai.messages import ModelRequest, UserPromptPart
    from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
    from pydantic_ai.tools import ToolDefinition
    from pydantic_ai.usage import RunUsage, UsageLimits

    from harness.pydantic_ai_adapter import TurnBudgetNotice

    def request_context():
        return ModelRequestContext(
            model=TestModel(),
            messages=[ModelRequest(parts=[UserPromptPart("work")])],
            model_settings=None,
            model_request_parameters=ModelRequestParameters(
                function_tools=[ToolDefinition(name="bash")]
            ),
        )

    notice = TurnBudgetNotice()
    by_requests = UsageLimits(request_limit=40, total_tokens_limit=500_000)
    by_tokens = UsageLimits(request_limit=40, total_tokens_limit=1_000)
    outcomes = []
    for limits, requests, tokens in (
        (by_requests, 38, 1_000),
        (by_requests, 39, 1_000),
        (by_tokens, 3, 100),
        (by_tokens, 3, 999),
    ):
        context = SimpleNamespace(
            usage_limits=limits, usage=RunUsage(requests=requests, input_tokens=tokens)
        )
        prepared = await notice.before_model_request(context, request_context())
        outcomes.append(
            (
                [tool.name for tool in prepared.model_request_parameters.function_tools],
                [part.content[:44] for part in prepared.messages[-1].parts[1:]],
            )
        )

    assert outcomes[0] == (["bash"], []) and outcomes[2] == (["bash"], [])
    final = ([], ["This is the last model request this turn's b"])
    assert outcomes[1] == final and outcomes[3] == final


@pytest.mark.asyncio
async def test_an_answer_ending_in_a_promise_is_sent_back_once_to_finish() -> None:
    """Codex M3W5A-13 and the M3CL2 walk: "To fix this, I will…" and "Would you like me to
    proceed with committing?" ended turns with the asked-for work undone. M3GD / SPEC B.6 r14:
    exercised retry: "Your answer ends by promising or asking about work the user already asked
    for. Do it now with the tools; if you cannot, say plainly what is not done and why."."""

    from types import SimpleNamespace

    from pydantic_ai import ModelRetry
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.tools import ToolDefinition
    from pydantic_ai.usage import RunUsage

    from harness.pydantic_ai_adapter import FinishWhatWasAsked

    early = SimpleNamespace(
        model_request_parameters=ModelRequestParameters(
            function_tools=[ToolDefinition(name="bash")]
        )
    )
    late = SimpleNamespace(model_request_parameters=ModelRequestParameters(function_tools=[]))
    promise = ModelResponse(parts=[TextPart("The test fails. To fix this, I will patch it.")])
    asking = ModelResponse(parts=[TextPart("Would you like me to proceed with committing?")])
    working = ModelResponse(parts=[ToolCallPart("bash", {"command": "pytest"})])
    done = ModelResponse(parts=[TextPart("Committed abc123; 52 tests pass.")])

    check = FinishWhatWasAsked()
    ctx = SimpleNamespace(usage=RunUsage())
    assert await check.after_model_request(ctx, request_context=early, response=done) is done
    assert await check.after_model_request(ctx, request_context=early, response=working) is working
    with pytest.raises(ModelRetry, match="Do it now with the tools"):
        await check.after_model_request(ctx, request_context=early, response=promise)
    assert await check.after_model_request(ctx, request_context=early, response=asking) is asking
    last = FinishWhatWasAsked()
    assert await last.after_model_request(ctx, request_context=late, response=asking) is asking

    # The M3CL2 walk: "I cannot open the URL ... because it is a local address", no tool tried.
    refusal = ModelResponse(parts=[TextPart("I cannot open the URL; it is a local address.")])
    with pytest.raises(ModelRetry, match="this turn has not tried a tool"):
        await FinishWhatWasAsked().after_model_request(ctx, request_context=early, response=refusal)
    tried = SimpleNamespace(usage=RunUsage(tool_calls=1))
    honest = FinishWhatWasAsked()
    answered = await honest.after_model_request(tried, request_context=early, response=refusal)
    assert answered is refusal
    # M4AH walk: claude-opus-5.5 sent a response with no text; the check passes it through.
    silent = ModelResponse(parts=[])
    assert (
        await FinishWhatWasAsked().after_model_request(
            tried, request_context=early, response=silent
        )
        is silent
    )


@pytest.mark.asyncio
async def test_a_turn_that_changed_the_repository_is_checked_against_the_loops_account(
    tmp_path: Path,
) -> None:
    """Gate ruling 2026-10-01 (M3CL2): gpt-4.1-mini claimed a test it never added and answered
    "Checked." to a plain list of facts. The loop's own account names each file the answer
    mentions that the turn did not change; the answer goes back once with it (once more after
    new tool work), and the account ends the turn. M3GD / SPEC B.6 r14: exercised retry:
    "... make your answer match this account ... If your answer already matches, reply only:
    Checked."."""

    import subprocess
    from types import SimpleNamespace

    from pydantic_ai import ModelRetry
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.tools import ToolDefinition
    from pydantic_ai.usage import RunUsage

    from harness.agent_runtime import turn_account
    from harness.pydantic_ai_adapter import FinishFactCheck

    repository = tmp_path / "repo"
    (repository / "src").mkdir(parents=True)
    (repository / "tests").mkdir()
    (repository / "src" / "a.py").write_text("x = 1\n")
    (repository / "src" / "b.py").write_text("y = 1\n")
    (repository / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    for command in (
        ["init", "-q"],
        ["config", "user.name", "t"],
        ["config", "user.email", "t@t"],
        ["add", "."],
        ["commit", "-qm", "start"],
    ):
        subprocess.run(["git", "-C", str(repository), *command], check=True)
    toolset = await open_standard_toolset(cwd=repository, workspace_root=repository)
    try:
        account = turn_account(context(toolset=toolset))
        claim = "I changed src/a.py, added a test to tests/test_a.py and committed both."
        assert account(claim) is None
        (repository / "src" / "a.py").write_text("x = 2\n")
        subprocess.run(["git", "-C", str(repository), "commit", "-qam", "change"], check=True)
        (repository / "notes.txt").write_text("draft\n")
        (repository / "src" / "b.py").write_text("y = 2\n")
        said = account(f"{claim} I also changed src/b.py.")
    finally:
        await toolset.close()

    assert said == (
        "Checked by Osimos, this turn: committed src/a.py; "
        "not committed: ?? notes.txt, M src/b.py; "
        "not changed: tests/test_a.py."
    )
    tools = SimpleNamespace(
        model_request_parameters=ModelRequestParameters(
            function_tools=[ToolDefinition(name="bash")]
        )
    )
    answer = ModelResponse(parts=[TextPart(claim)])
    check = FinishFactCheck(lambda text: said if "tests/test_a.py" in text else None)
    ctx = SimpleNamespace(usage=RunUsage(tool_calls=3))
    with pytest.raises(ModelRetry, match="not changed: tests/test_a.py. Before you finish"):
        await check.after_model_request(ctx, request_context=tools, response=answer)
    assert await check.after_model_request(ctx, request_context=tools, response=answer) is answer
    # The M3CL2 walk: after the account, the agent ran the tests and claimed the test again.
    ctx.usage.tool_calls += 1
    with pytest.raises(ModelRetry, match="not changed: tests/test_a.py"):
        await check.after_model_request(ctx, request_context=tools, response=answer)
    ctx.usage.tool_calls += 1
    assert await check.after_model_request(ctx, request_context=tools, response=answer) is answer


@pytest.mark.asyncio
async def test_the_loops_account_names_a_changed_python_file_that_does_not_parse(
    tmp_path: Path,
) -> None:
    """F199: in the M4W1B hour a new test file that did not parse was committed and the account
    line named it as committed only; it now says the file does not parse."""

    import subprocess

    from harness.agent_runtime import turn_account

    repository = tmp_path / "repo"
    (repository / "tests").mkdir(parents=True)
    (repository / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    for command in (
        ["init", "-q"],
        ["config", "user.name", "t"],
        ["config", "user.email", "t@t"],
        ["add", "."],
        ["commit", "-qm", "start"],
    ):
        subprocess.run(["git", "-C", str(repository), *command], check=True)
    toolset = await open_standard_toolset(cwd=repository, workspace_root=repository)
    try:
        account = turn_account(context(toolset=toolset))
        (repository / "tests" / "test_new.py").write_text('def test_new():\n    x = "open\n')
        subprocess.run(["git", "-C", str(repository), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repository), "commit", "-qm", "new"], check=True)
        (repository / "tests" / "test_a.py").write_text("def test_a():\n    assert True\n")
        said = account("I added tests/test_new.py and the tests pass.")
    finally:
        await toolset.close()

    assert said == (
        "Checked by Osimos, this turn: committed tests/test_new.py; "
        "not committed: M tests/test_a.py; does not parse: tests/test_new.py."
    )
