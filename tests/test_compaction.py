"""SPEC D.2 101/144/153: the one memory creation event preserves live work."""

import asyncio
import json
import re
from dataclasses import replace

import pytest
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.tools import Tool
from pydantic_ai_harness.compaction import pin

from harness import memory_installed
from harness._shared.tokens import cl100k_token_count
from harness.agent import HarnessAgent
from harness.agent_runtime import PydanticAITurnRunner, _configure_compaction
from harness.context_window import (
    OverwhelmTracker,
    cut_notice,
    send_back_instruction,
    shorten_by,
)
from harness.extraction import ExtractionService
from harness.model_policy import ThreadModelResolution
from harness.pydantic_harness_adapter import CompactionPolicy
from harness.transcript import TranscriptJournal
from tests.test_agent_runtime import RecordingEmitter, context, settings

if memory_installed():
    from spine.extraction.contracts import ConversationResult


@pytest.mark.asyncio
@pytest.mark.parametrize("strategy", ["truncate", "memories-then-drop", "human-and-final-only"])
@pytest.mark.usefixtures("memory_package")
async def test_real_runner_compacts_once_and_keeps_resumable_history(tmp_path, strategy):
    """SPEC D.2 153 / v2.133: triage removes old content without losing the next response; the
    default keeps the last share word for word and records the span beside its facts."""
    summaries = []
    requests = []

    async def answer(messages, info):
        requests.append(messages)
        yield "The final page is checked."

    class Palace:
        async def notify_compaction(self, event_uid, thread_id, *, record=None):
            pass

        async def conversation_extraction(self, segment):
            summaries.append(segment)
            return ConversationResult(
                thread=segment.thread,
                tail=segment.tail,
                cards=[],
                duplicate_count=0,
                working_summary="## Intent\nFinish the copper notebook.",
                open_loops=["Check the final page."],
            )

    model = FunctionModel(stream_function=answer)
    agent = HarnessAgent(settings(), model=model)
    deps = context()
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(str(deps.thread_id), "project-1")
    journal.append_compaction_policy(
        str(deps.thread_id), CompactionPolicy(strategy=strategy, keep=0.5).model_dump()
    )
    service = ExtractionService(
        journal=journal,
        agent=agent,
        spine=Palace(),
        principal_id="principal-1",
        machine_id="machine-1",
    )
    runner = PydanticAITurnRunner(agent, lambda _: deps, extraction=service)
    history = (
        ModelRequest([pin("Pinned task: finish the notebook.")]),
        *tuple(
            message
            for i in range(12)
            for message in (
                ModelRequest([UserPromptPart(f"Page {i}: " + "old detail " * 100)]),
                ModelResponse([TextPart("Page checked.")]),
            )
        ),
    )
    emit = RecordingEmitter()
    outcome = await runner.run(
        thread_id=str(deps.thread_id),
        prompt="Check the final page.",
        message_history=history,
        emit=emit,
        model_resolution=ThreadModelResolution(
            model=settings().chat_model, context_tokens=2000, policy="pinned"
        ),
    )
    assert outcome.stop_reason.value == "end_turn", outcome.error_message
    assert len(summaries) == 1
    assert len(outcome.message_history) < len(history)
    assert outcome.assistant_text == "The final page is checked."
    assert any(e["event_kind"] == "compaction_completed" for e in emit.events)
    assert ("Finish the copper notebook" in str(requests[0])) == (strategy == "memories-then-drop")
    assert ("Page 0:" in str(requests[0])) == (strategy == "human-and-final-only")
    if strategy == "memories-then-drop":
        prompts = [
            part.content
            for message in requests[0]
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart)
        ]
        assert "Page 11: " + "old detail " * 100 in prompts
        [record] = journal.compaction_records(str(deps.thread_id))
        kept = {
            page.group(): entry["kept"]
            for entry in record["span"]
            if (page := re.search(r"Page \d+", entry["text"]))
        }
        assert record["run_id"] == emit.run_id and record["facts"] == []
        assert kept["Page 0"] is False and kept["Page 11"] is True
    assert "Pinned task: finish the notebook." in str(requests[0])
    assert "History before this point" in str(requests[0])
    restored = journal.hydrate_threads()[0]
    assert emit.run_id in restored.compaction_histories


def _delegating_parent(parent_returns, json_args='{"task":"Report evidence"}'):
    async def parent(messages, info):
        returned = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if returned:
            parent_returns.extend(returned)
            yield "The worker result is recorded."
        else:
            yield {
                0: DeltaToolCall(
                    name="delegate_task", json_args=json_args, tool_call_id="worker-call"
                )
            }

    return parent


async def _delegate_turn(
    tmp_path,
    model,
    *,
    context_tokens=2000,
    deps=None,
    spend=None,
    ends="end_turn",
    stop=None,
    **limits,
):
    agent = HarnessAgent(settings(**limits), model=model)
    deps = deps or context()
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(str(deps.thread_id), "project-1")
    service = ExtractionService(
        journal=journal,
        agent=agent,
        spine=object(),
        principal_id="principal-1",
        machine_id="machine-1",
    )
    tracker = OverwhelmTracker(agent.return_share_bounds)
    runner = PydanticAITurnRunner(
        agent, lambda _: deps, spend, extraction=service, overwhelm=tracker
    )
    emit = RecordingEmitter()
    turn = asyncio.ensure_future(
        runner.run(
            thread_id=str(deps.thread_id),
            prompt="Delegate the evidence.",
            message_history=(),
            emit=emit,
            model_resolution=ThreadModelResolution(
                model=settings().chat_model, context_tokens=context_tokens, policy="pinned"
            ),
        )
    )
    if stop is not None:  # the owner's Stop, pressed once the worker is at work
        await stop.wait()
        turn.cancel()
    outcome = await turn
    assert outcome.stop_reason.value == ends, outcome.error_message
    rows = [
        json.loads(line)
        for line in journal.path_for_thread(str(deps.thread_id)).read_text().splitlines()
    ]
    return emit, rows, tracker.snapshot(str(deps.thread_id))


@pytest.mark.asyncio
async def test_a_sent_back_worker_cannot_write(tmp_path):
    """M3W6B-18: a sub-agent sent back to shorten wrote a new file into the project although
    told not to; a send-back runs with the worker's tools off. [SPEC D.2 153]"""
    from harness.toolset import open_standard_toolset

    project = tmp_path / "project"
    project.mkdir()
    toolset = await open_standard_toolset(cwd=project, workspace_root=project)

    def worker(messages, info):
        if isinstance(messages[-1].parts[-1], ToolReturnPart):
            return ModelResponse([TextPart("short")])
        if _last_prompt(messages).startswith("Your return is"):
            write = {"path": "bulk.txt", "content": "bulk"}
            return ModelResponse([ToolCallPart("write", write, tool_call_id="bulk")])
        return ModelResponse([TextPart("worker evidence " * 6000)])

    try:
        model = FunctionModel(function=worker, stream_function=_delegating_parent([]))
        emit, _rows, _snapshot = await _delegate_turn(
            tmp_path, model, deps=context(toolset=toolset)
        )
    finally:
        await toolset.close()

    worker_event = next(event for event in emit.events if event["event_kind"] == "worker_return")
    assert worker_event["send_backs"] == 1
    assert not (project / "bulk.txt").exists()


@pytest.mark.asyncio
async def test_a_sub_agent_announces_its_start_and_each_tool_step_before_it_returns(tmp_path):
    """P2 / SD-098 / A-093: nothing was announced while a sub-agent worked, so a run's profile could
    not show it until it had returned. Its start, with the task, instructions and tools its
    first request carries, and each tool step reach the run's events before its return."""
    from harness.toolset import open_standard_toolset

    project = tmp_path / "project"
    project.mkdir()
    (project / "note.txt").write_text("evidence\n")
    toolset = await open_standard_toolset(cwd=project, workspace_root=project)

    def worker(messages, info):
        if isinstance(messages[-1].parts[-1], ToolReturnPart):
            return ModelResponse([TextPart("read it")])
        return ModelResponse([ToolCallPart("read", {"path": "note.txt"}, tool_call_id="r1")])

    try:
        model = FunctionModel(function=worker, stream_function=_delegating_parent([]))
        emit, _rows, _snapshot = await _delegate_turn(
            tmp_path, model, deps=context(toolset=toolset)
        )
    finally:
        await toolset.close()

    announced = [event for event in emit.events if event["event_kind"].startswith("worker_")]
    assert [event["event_kind"] for event in announced] == [
        "worker_started",
        "worker_step",
        "worker_step",
        "worker_return",
    ]
    started, call, result, returned = announced
    assert len({event["worker_id"] for event in announced}) == 1
    assert started["task"] == "Report evidence"
    assert started["instructions"].startswith("Complete only the delegated task.")
    assert "read" in started["tools"] and "delegate_task" not in started["tools"]
    assert (call["tool"], call["call_id"], call["state"]) == ("read", "r1", "started")
    assert (result["tool"], result["call_id"], result["state"]) == ("read", "r1", "finished")
    assert returned["returned_bytes"] == len("read it")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["provider", "stall", "folder"])
async def test_a_failed_worker_answers_its_parent_and_the_run_goes_on(tmp_path, failure):
    """F247 / A-090: a sub-agent that failed ended its parent's whole run ("Run ended: error").
    It answers its parent with what failed and the run goes on; the failure is journaled with
    the work the worker had done, and what it had spent is receipted."""
    from pydantic_ai import ModelHTTPError

    from harness.openrouter_runtime import ModelStalled
    from harness.toolset_runtime import LazyStandardToolset
    from tests.test_agent_runtime import RecordingSpend

    def worker(messages, info):
        if failure == "stall":
            raise ModelStalled("openai/gpt-4.1-mini", quiet_seconds=60, waited_seconds=60)
        if isinstance(messages[-1].parts[-1], ToolReturnPart):
            raise ModelHTTPError(
                500, "openai/gpt-4.1-mini", {"error": {"message": "Upstream fell"}}
            )
        return ModelResponse([ToolCallPart("ls", {"path": "."}, tool_call_id="look")])

    deps = context()
    if failure == "folder":  # the folder the parent stands in is gone when the worker starts
        project = tmp_path / "project"
        project.mkdir()
        deps = context(
            toolset=LazyStandardToolset(
                cwd=project, workspace_root=project, agent_id="agent-1", machine_id="machine-1"
            )
        )
        project.rmdir()
    parent_returns, spend = [], RecordingSpend()
    model = FunctionModel(function=worker, stream_function=_delegating_parent(parent_returns))
    emit, rows, _snapshot = await _delegate_turn(tmp_path, model, deps=deps, spend=spend)

    what = {
        "provider": "the provider refused its request: Upstream fell",
        "stall": "openai/gpt-4.1-mini stopped answering: nothing arrived for 1 min",
        "folder": "No such file or directory",
    }[failure]
    (told,) = parent_returns
    assert told.outcome == "failed"
    assert told.content.startswith("The sub-agent failed and returned nothing. What failed: ")
    assert what in told.content
    assert told.content.endswith("Its work so far is kept in the journal.")
    (record,) = [row for row in rows if row["record_type"].startswith("worker")]
    assert record["record_type"] == "worker_failure" and what in record["result"]
    # A-093 announces the start and steps; the ending is still the one failure event.
    (event,) = [
        event for event in emit.events if event["event_kind"] in {"worker_return", "worker_failed"}
    ]
    assert event["event_kind"] == "worker_failed" and event["reason"] == record["result"]
    worker_receipts = [
        event
        for request in spend.requests
        for event in request.events
        if event.origin_agent != "agent-1"
    ]
    if failure == "provider":  # one answered request before the provider fell
        assert [part["part_kind"] for part in record["history"][-1]["parts"]] == ["tool-return"]
        assert worker_receipts and {e.origin_agent for e in worker_receipts} == {
            f"agent-1/{record['worker_id']}"
        }
    else:
        assert not worker_receipts


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", ["cancel", "limit"])
async def test_an_owners_stop_inside_a_worker_still_ends_the_run(tmp_path, stop):
    """A-090: only a worker's own failure is answered. A cancel, and the run's request limit
    reached inside the worker, end the run as before; neither is journaled as a failure."""
    at_work = asyncio.Event()

    async def worker(messages, info):
        if stop == "cancel":
            at_work.set()
            await asyncio.sleep(60)
        return ModelResponse(
            [ToolCallPart("ls", {"path": "."}, tool_call_id=f"ls-{len(messages)}")]
        )

    model = FunctionModel(function=worker, stream_function=_delegating_parent([]))
    emit, rows, _snapshot = await _delegate_turn(
        tmp_path,
        model,
        ends="cancelled" if stop == "cancel" else "budget_exceeded",
        stop=at_work if stop == "cancel" else None,
        run_request_limit=4,
    )
    assert not [row for row in rows if row["record_type"].startswith("worker")]
    assert not [
        event for event in emit.events if event["event_kind"] in {"worker_return", "worker_failed"}
    ]


def _last_prompt(messages):
    return next(
        part.content
        for message in reversed(messages)
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    )


@pytest.mark.asyncio
async def test_large_worker_return_is_sent_back_twice_then_cut_with_a_head(tmp_path):
    """SPEC D.2 153 / FL-198: a return over its share is told the exact shorten-by, twice,
    then delivered as an error with a brief head; every full return stays in the journal."""
    full_return = "worker evidence " * 6000
    parent_returns = []
    worker_prompts = []

    def worker(messages, info):
        assert not {"save_memory", "search_memory", "edit_memory"} & {
            tool.name for tool in info.function_tools
        }
        worker_prompts.append(_last_prompt(messages))
        return ModelResponse([TextPart(full_return)])

    model = FunctionModel(function=worker, stream_function=_delegating_parent(parent_returns))
    emit, rows, snapshot = await _delegate_turn(tmp_path, model)

    share = snapshot.shares[snapshot.selected_thread_id]
    assert (share.percent, share.limit_tokens, share.tokens) == (10.0, 1600, 160)
    size = cl100k_token_count(full_return)
    expected_d = shorten_by(size, share, thread_id="t", agent_id="a")
    assert expected_d == size - 160 + cl100k_token_count(
        cut_notice(snapshot.cuts[-1], "", journaled=True)
    )
    assert [cut.action for cut in snapshot.cuts] == ["send_back", "send_back", "cut"]
    assert [cut.shorten_by for cut in snapshot.cuts] == [expected_d, expected_d, None]
    assert len(worker_prompts) == 3
    assert worker_prompts[1] == worker_prompts[2] == send_back_instruction(snapshot.cuts[0])
    assert f"shortened by exactly {expected_d:,} tokens" in worker_prompts[1]

    assert len(parent_returns) == 1
    delivered = parent_returns[0].content
    assert delivered.startswith(
        f"Not delivered for its size: this sub-agent return is {size:,} tokens; its share is "
        "160 tokens "
        "(10% of the 1,600-token compaction limit). The full text is in the conversation "
        "journal.\nHead:\n"
    )
    assert delivered.endswith("\n[the rest was not delivered for its size]")
    assert cl100k_token_count(delivered) < 160
    assert not any(event["event_kind"].startswith("compaction") for event in emit.events)
    worker_event = next(event for event in emit.events if event["event_kind"] == "worker_return")
    assert (worker_event["capped"], worker_event["send_backs"]) == (True, 2)
    assert [event["action"] for event in emit.events if event["event_kind"] == "context_cut"] == [
        "send_back",
        "send_back",
        "cut",
    ]
    assert [row["result"] for row in rows if row["record_type"] == "worker_return"] == [
        full_return
    ] * 3
    cuts = [row for row in rows if row["record_type"] == "return_cut"]
    assert [row["cut"]["action"] for row in cuts] == ["send_back", "send_back", "cut"]
    assert all(row["result"] == full_return for row in cuts)


@pytest.mark.asyncio
async def test_worker_that_shortens_on_request_is_delivered_whole(tmp_path):
    """SPEC D.2 153 / FL-198: one send-back, a compliant return under the share, delivered
    untouched — worker bulk never forces the main thread to compact."""
    full_return = "worker evidence " * 6000
    parent_returns = []

    def worker(messages, info):
        if _last_prompt(messages).startswith("Your return is"):
            return ModelResponse([TextPart("Short evidence.")])
        return ModelResponse([TextPart(full_return)])

    model = FunctionModel(function=worker, stream_function=_delegating_parent(parent_returns))
    emit, rows, snapshot = await _delegate_turn(tmp_path, model)

    assert parent_returns[0].content == "Short evidence."
    assert [cut.action for cut in snapshot.cuts] == ["send_back"]
    worker_event = next(event for event in emit.events if event["event_kind"] == "worker_return")
    assert (worker_event["capped"], worker_event["send_backs"]) == (False, 1)
    assert [row["result"] for row in rows if row["record_type"] == "worker_return"] == [
        full_return,
        "Short evidence.",
    ]


@pytest.mark.asyncio
async def test_sender_picks_a_share_inside_the_system_bounds(tmp_path):
    """SPEC D.2 153 / FL-198: the delegating agent chooses the share per call and the
    system bounds clamp it, so no sender can exceed the compaction protection."""
    parent_returns = []

    def worker(messages, info):
        return ModelResponse([TextPart("worker evidence " * 6000)])

    model = FunctionModel(
        function=worker,
        stream_function=_delegating_parent(
            parent_returns, json_args='{"task":"Report evidence","share_percent":90}'
        ),
    )
    _, _, snapshot = await _delegate_turn(tmp_path, model)
    assert snapshot.bounds.max_percent == 25.0
    assert {(cut.share.percent, cut.share.tokens) for cut in snapshot.cuts} == {(25.0, 400)}


@pytest.mark.asyncio
async def test_query_result_over_its_share_is_refused_with_a_brief_head():
    """SPEC D.2 153 / FL-198: a tool result over the share is not delivered; the agent gets
    the error and the library's head, and the full text goes to the journal through record_cut."""
    seen = []

    def model(messages, info):
        returned = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if returned:
            seen.extend(returned)
            return ModelResponse([TextPart("done")])
        return ModelResponse([ToolCallPart(tool_name="probe", args={}, tool_call_id="c1")])

    def probe() -> str:
        return "page text " * 2000

    recorded = []

    async def record(cut, text):
        recorded.append((cut, text))

    share = HarnessAgent(settings()).return_share_bounds.share(1600)
    deps = replace(context(), return_share=share, record_cut=record)
    agent = HarnessAgent(settings(), model=FunctionModel(function=model))
    await agent.chat_agent.run(
        "go", deps=deps, capabilities=[Capability(id="probe", tools=[Tool(probe)])]
    )
    assert seen[0].content == cut_notice(recorded[0][0], "page text " * 2000, journaled=True)
    assert seen[0].content.startswith(
        "Not delivered for its size: this result is 4,001 tokens; its share is 160 tokens "
        "(10% of the 1,600-token compaction limit). The full text is in the conversation "
        "journal.\nHead:\npage text page text"
    )
    assert seen[0].content.endswith("\n[the rest was not delivered for its size]")
    assert (recorded[0][0].kind, recorded[0][0].source, recorded[0][1]) == (
        "query",
        "probe",
        "page text " * 2000,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_admission", [False, True])
@pytest.mark.usefixtures("memory_package")
async def test_failure_keeps_the_correct_history_before_or_after_admission(
    tmp_path, fail_admission
):
    """SPEC D.2 101: queue failure keeps history; later failure retains admitted compaction."""

    def extract(messages, info):
        return ModelResponse(
            [
                TextPart(
                    json.dumps(
                        {
                            "working_summary": "The notebook is nearly done.",
                            "open_loops": [],
                            "candidates": [],
                        }
                    )
                )
            ]
        )

    async def fail(messages, info):
        yield "The partial answer."
        raise RuntimeError("provider stopped")

    class Palace:
        async def conversation_extraction(self, request):
            if fail_admission:
                raise RuntimeError("queue unavailable")
            return ConversationResult(
                thread=request.thread,
                tail=request.tail,
                cards=[],
                duplicate_count=0,
                working_summary="The notebook is nearly done.",
            )

        async def notify_compaction(self, event_uid, thread_id, *, record=None):
            pass

    model = FunctionModel(function=extract, stream_function=fail)
    agent = HarnessAgent(settings(), model=model)
    deps = context()
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(str(deps.thread_id), "project-1")
    service = ExtractionService(
        journal=journal,
        agent=agent,
        spine=Palace(),
        principal_id="principal-1",
        machine_id="machine-1",
    )
    runner = PydanticAITurnRunner(agent, lambda _: deps, extraction=service)
    history = tuple(
        message
        for i in range(8)
        for message in (
            ModelRequest([UserPromptPart(f"Page {i}")]),
            ModelResponse([TextPart("old details " * 200)]),
        )
    )
    emit = RecordingEmitter()
    outcome = await runner.run(
        thread_id=str(deps.thread_id),
        prompt="Continue.",
        message_history=history,
        emit=emit,
        model_resolution=ThreadModelResolution(
            model=settings().chat_model, context_tokens=1000, policy="pinned"
        ),
    )
    assert outcome.stop_reason.value == "error"
    checkpoint = journal.hydrate_threads()[0].compaction_histories.get(emit.run_id)
    if fail_admission:
        assert checkpoint is None
        assert all(message in outcome.message_history for message in history)
        assert "Continue." in str(outcome.message_history)
    else:
        assert checkpoint is not None
        assert len(outcome.message_history) < len(history)
        assert "History before this point" in str(outcome.message_history)


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_policy_commands_survive_restart_and_manual_compaction_bypasses_fill(tmp_path):
    """SPEC D.2 153: manual controls are per-thread durable and work below the automatic line."""

    with pytest.raises(ValueError, match="Unknown compaction control"):
        _configure_compaction(CompactionPolicy(), "unsupported setting")
    # Owner 2026-10-07: summarize and the default are one strategy under one name.
    with pytest.raises(ValueError):
        _configure_compaction(CompactionPolicy(), "strategy summarize")
    legacy = TranscriptJournal(tmp_path / "legacy")
    legacy.append_compaction_policy("thread-1", {"strategy": "summarize"})
    assert legacy.compaction_policy("thread-1") == {"strategy": "memories-then-drop"}

    def extract(messages, info):
        return ModelResponse(
            [
                TextPart(
                    json.dumps(
                        {
                            "working_summary": "Continue the notebook.",
                            "open_loops": [],
                            "candidates": [],
                        }
                    )
                )
            ]
        )

    class Palace:
        async def conversation_extraction(self, request):
            return ConversationResult(
                thread=request.thread,
                tail=request.tail,
                cards=[],
                duplicate_count=0,
                working_summary="The notebook is nearly done.",
            )

        async def notify_compaction(self, event_uid, thread_id, *, record=None):
            pass

    agent = HarnessAgent(settings(), model=FunctionModel(function=extract))
    deps = context()
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(str(deps.thread_id), "project-1")
    service = ExtractionService(
        journal=journal,
        agent=agent,
        spine=Palace(),
        principal_id="principal-1",
        machine_id="machine-1",
    )
    for command in (
        "/compact policy cost 0.45",
        "/compact keep 30%",
        "/compact strategy human-and-final-only",
    ):
        runner = PydanticAITurnRunner(agent, lambda _: deps, extraction=service)
        outcome = await runner.run(
            thread_id=str(deps.thread_id),
            prompt=command,
            message_history=(),
            emit=RecordingEmitter(),
        )
        assert outcome.stop_reason.value == "end_turn"
        assert outcome.model_visible is False
    restored = TranscriptJournal(tmp_path / "journal").compaction_policy(str(deps.thread_id))
    assert restored["policy"] == "cost"
    assert restored["fraction"] == 0.45
    assert restored["strategy"] == "human-and-final-only"
    # v2.133: the kept share of the conversation is the owner's setting, 20% unless changed.
    assert restored["keep"] == 0.3 and CompactionPolicy().keep == 0.2
    history = (
        ModelRequest([UserPromptPart("First")]),
        ModelResponse([TextPart("Old answer")]),
        ModelRequest([UserPromptPart("Second")]),
        ModelResponse([TextPart("Final answer")]),
    )
    outcome = await runner.run(
        thread_id=str(deps.thread_id),
        prompt="/compact",
        message_history=history,
        emit=RecordingEmitter(),
    )
    assert outcome.stop_reason.value == "end_turn", outcome.error_message
    assert "Old answer" not in str(outcome.message_history)
    assert "Final answer" in str(outcome.message_history)
    repeated = await runner.run(
        thread_id=str(deps.thread_id),
        prompt="/compact",
        message_history=outcome.message_history,
        emit=RecordingEmitter(),
    )
    assert repeated.assistant_text == "No older context to compact yet."


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_plan_compaction_keeps_history_until_answer_after_restart(tmp_path):
    """SPEC D.2 177 / PLAN M6CP: model clarification cannot drop a plan before its answer."""
    from harness.pydantic_harness_adapter import MemoryCompaction, PlanCompactionQuestions

    class Agent:
        async def compaction_questions(self, *args, **kwargs):
            return ["Which decision must survive?", "What remains open?"]

    class Palace:
        async def notify_compaction(self, *args, **kwargs):
            pass

    class Service(ExtractionService):
        async def submit(self, segment):
            assert "Keep the copper notebook" in segment.clarification
            return ConversationResult(
                thread=segment.thread,
                tail=segment.tail,
                working_summary="Keep the copper notebook.",
                cards=[],
                duplicate_count=0,
            )

    deps = context()
    agent = Agent()
    agent.memory_max_tokens = 128
    service = Service(
        journal=TranscriptJournal(tmp_path),
        agent=agent,
        spine=Palace(),
        machine_id="studio",
        principal_id="owner",
    )
    history = [
        ModelRequest([UserPromptPart("Plan the notebook.")]),
        ModelResponse([TextPart("copper " * 1000)]),
        ModelRequest([UserPromptPart("Continue the plan.")]),
    ]
    compaction = MemoryCompaction(service, RecordingEmitter(), policy=CompactionPolicy(plan=True))
    from pydantic_ai.usage import RunUsage

    with pytest.raises(PlanCompactionQuestions):
        await compaction.manual(
            history, model=FunctionModel(function=lambda *_: None), deps=deps, usage=RunUsage()
        )
    assert not compaction.completed
    assert compaction.original_history == history
    service._journal = TranscriptJournal(tmp_path)
    pending = service._journal.plan_compaction(str(deps.thread_id))
    assert pending["status"] == "waiting" and len(pending["questions"]) == 2
    service._journal.append_plan_compaction(
        str(deps.thread_id),
        status="answered",
        questions=pending["questions"],
        answer="Keep the copper notebook",
    )
    resumed = MemoryCompaction(service, RecordingEmitter(), policy=CompactionPolicy(plan=True))
    await resumed.manual(
        history, model=FunctionModel(function=lambda *_: None), deps=deps, usage=RunUsage()
    )
    assert resumed.completed
    assert service._journal.plan_compaction(str(deps.thread_id))["status"] == "completed"
    record = service._journal.compaction_records(str(deps.thread_id))[-1]
    assert record["plan_clarification"]["answer"] == "Keep the copper notebook"


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_compaction_memories_are_born_in_the_folders_their_facts_were_worked(tmp_path):
    """ADR-010 (SD-072): at compaction each memory carries the folder the agent stood in for
    the messages it came from — read from each request's workspace context, or a restored
    turn's stamp — never the one folder the thread happens to be in at compaction time."""

    from harness.progressive_prompt import render_workspace_context
    from harness.toolset import AgentLocation

    root = tmp_path / "repo"
    web, docs, lib = root / "web", root / "docs", root / "lib"
    for folder in (web, docs, lib):
        folder.mkdir(parents=True)

    def standing_in(folder):
        return render_workspace_context(
            AgentLocation("agent-1", "machine-1", "session-1", root, folder, False)
        )

    async def answer(messages, info):
        yield "Noted."

    class Palace:
        def __init__(self):
            self.requests = []

        async def notify_compaction(self, event_uid, thread_id, *, record=None):
            pass

        async def conversation_extraction(self, request):
            self.requests.append(request)
            return ConversationResult(
                thread=request.thread, tail=request.tail, cards=[], duplicate_count=0
            )

    model = FunctionModel(stream_function=answer)
    agent = HarnessAgent(settings(), model=model)
    deps = context()
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(
        str(deps.thread_id), str(root), workspace_root=str(root), current_location=str(root)
    )
    palace = Palace()
    service = ExtractionService(
        journal=journal, agent=agent, spine=palace, principal_id="p", machine_id="m"
    )
    runner = PydanticAITurnRunner(agent, lambda _: deps, extraction=service)
    filler = " old detail" * 100
    history = (
        # A turn restored after a restart carries its journal stamp, not instructions.
        ModelRequest(
            [UserPromptPart("The lib uses cffi." + filler)], metadata={"location": str(lib)}
        ),
        ModelResponse([TextPart("Noted.")]),
        ModelRequest(
            [UserPromptPart("The web build uses Vite." + filler)], instructions=standing_in(web)
        ),
        ModelResponse([TextPart("Noted.")]),
        ModelRequest(
            [UserPromptPart("The docs build uses mkdocs." + filler)], instructions=standing_in(docs)
        ),
        ModelResponse([TextPart("Noted.")]),
        *(
            message
            for i in range(10)
            for message in (
                ModelRequest([UserPromptPart(f"Page {i}:" + filler)]),
                ModelResponse([TextPart("Page checked.")]),
            )
        ),
    )
    outcome = await runner.run(
        thread_id=str(deps.thread_id),
        prompt="Check the final page.",
        message_history=history,
        emit=RecordingEmitter(),
        model_resolution=ThreadModelResolution(
            model=settings().chat_model, context_tokens=2000, policy="pinned"
        ),
    )

    assert outcome.stop_reason.value == "end_turn", outcome.error_message
    [request] = palace.requests
    assert [(m.id, m.location) for m in request.messages if m.id in {"m0", "m2", "m4"}] == [
        ("m0", str(lib)),
        ("m2", str(web)),
        ("m4", str(docs)),
    ]


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_timed_out_memory_still_cuts_and_queues_dropped_messages(tmp_path):
    """A-079 preserves the dropped messages for later review while the turn continues."""
    from harness.envelope import EnvelopeFactory
    from harness.memory_outbox import MemoryOutbox
    from harness.spine_client import SpineTimeoutError

    class Offline:
        async def conversation_extraction(self, request):
            raise SpineTimeoutError

        async def notify_compaction(self, *args, **kwargs):
            raise SpineTimeoutError

    async def answer(messages, info):
        yield "Still working."

    agent = HarnessAgent(settings(), model=FunctionModel(stream_function=answer))
    deps = context()
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(str(deps.thread_id), "project-1")
    outbox = MemoryOutbox(tmp_path / "outbox", ids=EnvelopeFactory(machine_id="mac"))
    service = ExtractionService(
        agent=agent,
        journal=journal,
        spine=Offline(),
        principal_id="owner",
        machine_id="mac",
        outbox=outbox,
    )
    runner = PydanticAITurnRunner(agent, lambda _: deps, extraction=service)
    history = tuple(
        message
        for i in range(10)
        for message in (
            ModelRequest([UserPromptPart(f"Page {i}: " + "detail " * 150)]),
            ModelResponse([TextPart("Checked.")]),
        )
    )
    emit = RecordingEmitter()
    outcome = await runner.run(
        thread_id=str(deps.thread_id),
        prompt="Continue.",
        message_history=history,
        emit=emit,
        model_resolution=ThreadModelResolution(
            model=settings().chat_model, context_tokens=1000, policy="pinned"
        ),
    )
    assert outcome.assistant_text == "Still working.", outcome.error_message
    assert len(outcome.message_history) < len(history)
    [record] = journal.compaction_records(str(deps.thread_id))
    [queued] = outbox.waiting()
    segment = queued.payload["segment"]
    assert segment["reason"] == "compaction"
    assert {m["id"] for m in segment["messages"]} == {
        r["id"] for r in record["span"] if not r["kept"]
    }
    assert record["extraction_deferred"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["all_kept", "equal_messages", "key", "replay", "old_adapter"])
@pytest.mark.usefixtures("memory_package")
async def test_offline_cut_tracks_positions_configuration_and_replay(tmp_path, monkeypatch, case):
    """A-079 and A-033 preserve the exact dropped span and resolve its review after reconnection."""
    from copy import deepcopy
    from types import SimpleNamespace

    import httpx
    from pydantic_ai.usage import RunUsage

    import harness.spine_client as client_module
    from harness.envelope import EnvelopeFactory
    from harness.memory_outbox import MemoryOutbox
    from harness.pydantic_harness_adapter import MemoryCompaction, SlidingWindowCompaction
    from harness.spine_client import SpineClient

    monkeypatch.setattr(client_module, "_RETRY_DELAYS", ())

    def unavailable(req):
        if case == "key":
            return httpx.Response(
                503,
                json=dict(
                    type="about:blank",
                    status=503,
                    title="Service Unavailable",
                    detail="Memory extraction needs SPINE_OPENAI_API_KEY.",
                ),
            )
        raise httpx.ReadTimeout("timeout", request=req)

    journal = TranscriptJournal(tmp_path / "journal")
    deps = context()
    thread = str(deps.thread_id)
    journal.append_thread_context(thread, "project")
    outbox = MemoryOutbox(tmp_path / "outbox", ids=EnvelopeFactory(machine_id="mac"))
    emitter = RecordingEmitter()
    args = dict(
        agent=HarnessAgent(settings(), model=FunctionModel(lambda *_: None)),
        journal=journal,
        principal_id="owner",
        machine_id="mac",
        outbox=None if case == "all_kept" else outbox,
    )
    first = ModelRequest([UserPromptPart("An old passage. " * 100)])
    history = [
        first,
        ModelResponse([TextPart("Checked.")]),
        deepcopy(first),
        ModelResponse([TextPart("Done.")]),
    ]

    async def fallback(self, messages, ctx):
        return messages if case == "all_kept" else messages[2:]

    monkeypatch.setattr(SlidingWindowCompaction, "compact", fallback)
    async with SpineClient(
        "http://fixture", "test", transport=httpx.MockTransport(unavailable)
    ) as client:
        service = ExtractionService(spine=client, **args)
        if case == "key":
            journal.append_message(
                thread, dict(message_id="u", role="user", content="Archive me."), parent_id=None
            )
            from harness.spine_client import SpineClientError

            with pytest.raises(SpineClientError, match="Memory's model key is not set"):
                await service.archive(deps.thread_id)
            assert journal.extracted_tail(thread) is None
        cut = MemoryCompaction(service, emitter)
        result = await cut.manual(
            history, model=FunctionModel(lambda *_: None), deps=deps, usage=RunUsage()
        )
    if case == "all_kept":
        assert result == history and not outbox.waiting() and not journal.compaction_records(thread)
        assert not any(e["event_kind"].startswith("compaction_") for e in emitter.events)
        return
    [record] = journal.compaction_records(thread)
    if case == "key":
        assert result == history[2:] and not outbox.waiting() and not record["extraction_deferred"]
        assert "Memory's model key is not set" in record["extraction_error"]
        return
    [item] = outbox.waiting()
    if case == "equal_messages":
        assert [m["id"] for m in item.payload["segment"]["messages"]] == ["m0", "m1"]
        assert [r["kept"] for r in record["span"]] == [False, False, True, True]
        return
    from unittest.mock import AsyncMock

    facts = [
        dict(
            label="Paper",
            body="The book uses paper.",
            source_message_ids=["m0"],
            outcome=dict(status="admitted"),
        )
    ]

    if case == "old_adapter":
        facts[0]["outcome"]["memory_id"] = str(deps.thread_id)

    async def submit(segment):
        assert segment.reason == "compaction"
        return ConversationResult(
            thread=thread, tail=segment.tail, cards=[], duplicate_count=0, facts=facts
        )

    notices = []

    async def old_notice(event_uid, thread_id):
        notices.append((event_uid, thread_id))

    async def notice(event_uid, thread_id, *, record):
        notices.append((event_uid, thread_id))
        assert record["facts"] == []

    online = SimpleNamespace(
        conversation_extraction=submit,
        notify_compaction=old_notice if case == "old_adapter" else notice,
    )
    if case != "old_adapter":
        online.compaction_policy = AsyncMock()
    replay = ExtractionService(spine=online, **args)

    async def deliver(entry):
        await replay.replay(entry.payload)

    assert await outbox.flush(deliver) == 1
    assert await outbox.flush(deliver) == 0
    assert notices == [(item.payload["event_uid"], deps.thread_id)]
    [record] = journal.compaction_records(thread)
    assert record["facts"] == facts and not record["extraction_deferred"]


@pytest.mark.asyncio
@pytest.mark.parametrize("replay_failure", ["refused", "key", "notice", "empty"])
@pytest.mark.usefixtures("memory_package")
async def test_compaction_waits_for_changed_settings_and_finishes_the_turn(
    tmp_path, monkeypatch, replay_failure
):
    """A-079 and A-033 keep a successful cut usable while deferred review waits for settings."""
    from unittest.mock import AsyncMock

    import httpx

    import harness.pydantic_harness_adapter as adapter
    import harness.spine_client as client_module
    from harness.envelope import EnvelopeFactory
    from harness.memory_outbox import MemoryOutbox
    from harness.spine_client import SpineClient

    monkeypatch.setattr(client_module, "_RETRY_DELAYS", ())
    deps = context()
    thread = str(deps.thread_id)
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context(thread, "project")
    box = MemoryOutbox(tmp_path / "box", ids=EnvelopeFactory(machine_id="mac"))
    history = tuple(
        msg
        for i in range(10)
        for msg in (
            ModelRequest([UserPromptPart(f"Grid {i}. " + "detail " * 100)]),
            ModelResponse([TextPart("Ready.")]),
        )
    )
    if replay_failure == "empty":
        monkeypatch.setattr(
            adapter,
            "_format_messages",
            lambda messages: "Ready." if messages[-1] is history[-1] else "",
        )
    attempts = []
    notifications = []
    version = "v1"
    reason = "Memory's extractor model was refused by the provider."

    def respond(req):
        if req.url.path.endswith("/configuration"):
            return httpx.Response(200, json={"version": version})
        if req.url.path.endswith("/compactions"):
            notifications.append(req)
            assert not journal.compaction_records(thread)[0]["extraction_deferred"]
            return httpx.Response(
                403, json=dict(status=403, title="Forbidden", detail="Only the owner can notify.")
            )
        attempts.append(req)
        if len(attempts) == 1 and replay_failure != "refused":
            raise httpx.ReadTimeout("offline", request=req)
        if version == "v1" and replay_failure in ("refused", "key"):
            return httpx.Response(
                503,
                json=dict(
                    status=503,
                    title="Unavailable",
                    detail=reason
                    if replay_failure == "refused"
                    else "Memory extraction needs SPINE_OPENAI_API_KEY.",
                ),
                headers={"X-Extractor-Configuration": version},
            )
        return httpx.Response(
            200,
            json=dict(
                thread=thread,
                tail=RecordingEmitter().run_id,
                cards=[],
                duplicate_count=0,
                model="configured",
                fallback_from="selected",
                facts=[dict(body="Grid paper.", outcome={"status": "admitted"})],
            ),
        )

    async with SpineClient(
        "http://fixture", "test", transport=httpx.MockTransport(respond)
    ) as client:
        client.on_busy = AsyncMock()
        agent = HarnessAgent(settings(), model=FunctionModel(lambda *_: None))
        service = ExtractionService(
            journal=journal,
            outbox=box,
            agent=agent,
            spine=client,
            principal_id="owner",
            machine_id="mac",
        )
        runner = PydanticAITurnRunner(agent, lambda _: deps, extraction=service)
        outcome = await runner.run(
            thread_id=thread, prompt="/compact", message_history=history, emit=RecordingEmitter()
        )
        assert outcome.stop_reason.value == "end_turn" and not outcome.error_message
        client.on_busy.assert_not_awaited()
        if replay_failure == "empty":
            assert not notifications and not box.waiting()
            return
        if replay_failure == "refused":
            assert reason in journal.compaction_records(thread)[0]["extraction_error"]

        async def deliver(item):
            await service.replay(item.payload)

        if replay_failure in ("key", "refused"):
            assert await box.flush(deliver) == 0
            n = len(attempts)
            assert await box.flush(deliver) == 0 and len(attempts) == n
            [record] = journal.compaction_records(thread)
            assert (
                record["extraction_deferred"]
                and ("key" if replay_failure == "key" else "refused") in record["extraction_error"]
            )
            version = "v2"
        assert await box.flush(deliver) == 1 and len(notifications) == 1
        [done] = journal.compaction_records(thread)
        assert (done["model"], done["fallback_from"]) == ("configured", "selected")
        assert (
            done["facts"] and not done["extraction_deferred"] and not done.get("extraction_error")
        )


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_direct_manual_compaction_sends_the_home_summary_to_memory(tmp_path):
    """P2 / SD-177: standalone compaction uses the selected home’s prompt."""
    from pydantic_ai.usage import RunUsage

    from harness.agent_prompts import PROMPTS, HomePrompts
    from harness.pydantic_harness_adapter import MemoryCompaction

    observed = []

    class Palace:
        async def conversation_extraction(self, request):
            observed.append(request.fallback_instructions)
            return ConversationResult(
                thread=request.thread, tail=request.tail, cards=[], duplicate_count=0
            )

        async def notify_compaction(self, *args, **kwargs):
            pass

    deps = context()
    model = FunctionModel(lambda *_: ModelResponse([TextPart("fixture")]))
    service = ExtractionService(
        journal=TranscriptJournal(tmp_path / "journal"),
        agent=HarnessAgent(settings(osimos_home=tmp_path), model=model),
        spine=Palace(),
        principal_id="local",
        machine_id="walk",
    )
    service._journal.append_thread_context(str(deps.thread_id), "test-project")
    compactor = MemoryCompaction(service, RecordingEmitter(), window=2048)
    prompt = PROMPTS["compaction.summary"]
    HomePrompts(tmp_path).save(prompt, "Extract dates from {messages}.", prompt.digest)
    history = [
        ModelRequest([UserPromptPart("Notes " * 100)]),
        ModelResponse([TextPart("Done " * 60)]),
        ModelRequest([UserPromptPart("Next")]),
    ]
    await compactor.manual(history, model=model, deps=deps, usage=RunUsage())
    assert observed == ["Extract dates from {messages}."]
