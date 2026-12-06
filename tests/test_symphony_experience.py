from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from harness.envelope import (
    Envelope,
    EnvelopeFactory,
    MessageType,
    PromptSubmitPayload,
    ProposedResponseFirePayload,
    StopReason,
    SymphonyCancelAttemptPayload,
    SymphonyCharterForkPayload,
    SymphonyClarificationPayload,
    SymphonyCompletePayload,
    SymphonyLaunchPayload,
)
from harness.model_policy import ThreadModelResolution
from harness.run_loop import RunLoop
from harness.run_protocol import RunEmitter, TurnOutcome
from harness.symphony_experience import SymphonyExperience


@dataclass
class RecordingEmitter:
    texts: list[str] = field(default_factory=list)
    events: list[dict[str, object]] = field(default_factory=list)

    async def text(self, value: str) -> None:
        self.texts.append(value)

    async def thinking(self, value: str) -> None:
        del value

    async def event(self, value: Mapping[str, object]) -> None:
        self.events.append(dict(value))

    async def usage(self, value) -> None:
        del value

    async def open_gate(self, value):
        raise AssertionError(value)

    async def dismiss_gate(self) -> None:
        raise AssertionError("no gate")

    async def error(self, value) -> None:
        raise AssertionError(value)


class ControlledExecution:
    """Regression-only execution seam; tests decide when real-work evidence arrives."""

    def __init__(self):
        self.release = asyncio.Event()
        self.stopped_attempt_ids = ()

    def preflight(self, _thread_id):
        pass

    async def run(self, stack, update):
        await self.release.wait()
        if self.stopped_attempt_ids:
            await update("running", {"stopped_attempt_ids": self.stopped_attempt_ids})
        await update(
            "completed",
            {
                "result": "Fixture judges accepted the inspected artifact.",
                "timeline": ("judge_panel_unanimous", "completed"),
            },
        )

    def clarify(self, *_args):
        pass

    async def cancel_attempt(self, *_args):
        pass


def bind_execution(experience, emitter):
    execution = ControlledExecution()

    async def publish(_thread_id, event):
        await emitter.event(event)

    experience.bind(execution, publish)
    return execution


class ForbiddenRunner:
    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        raise AssertionError((thread_id, prompt, message_history, emit, model_resolution))


@dataclass
class EnvelopeSink:
    messages: list[Envelope] = field(default_factory=list)
    done: asyncio.Event = field(default_factory=asyncio.Event)

    async def __call__(self, message: Envelope) -> None:
        self.messages.append(message)
        if message.type is MessageType.RUN_DONE:
            self.done.set()


def ids():
    number = 0

    def next_id() -> str:
        nonlocal number
        number += 1
        return f"{number:026d}"

    return next_id


def test_specialized_prompt_refusals_preserve_one_owner_intent() -> None:
    """A-052/M3DK quote 'image, Symphony launch, and Symphony steering are mutually exclusive'
    and 'a proposed response must be an ordinary text prompt'.
    """
    value = launch("draft")
    with pytest.raises(ValidationError, match="mutually exclusive"):
        PromptSubmitPayload(
            prompt="go",
            symphony=value,
            symphony_intervention={
                "kind": "clarification",
                "symphony_id": "stack",
                "attempt_id": "attempt",
                "instruction": "clarify",
            },
        )
    with pytest.raises(
        ValidationError, match="a proposed response must be an ordinary text prompt"
    ):
        PromptSubmitPayload(
            prompt="go",
            symphony=value,
            proposed_response=ProposedResponseFirePayload(proposal_run_id="run"),
        )


def launch(draft_id: str, **changes: object) -> SymphonyLaunchPayload:
    value: dict[str, object] = {
        "draft_id": draft_id,
        "objective": "Return a tiny proof to this chat",
        "motivation": "Prove deliberation and stack return before expensive work",
        "recipe": [
            {
                "step_id": "proof",
                "title": "Run the bounded proof",
                "done_when": "The separate stack is completed and linked here",
                "search": True,
            }
        ],
        "judge_charters": [
            {
                "seat": "motivation",
                "rubric": ["Preserves the stated reason"],
                "evidence_requirements": ["The signed launch artifact"],
                "metrics": [],
            },
            {
                "seat": "implementation",
                "rubric": ["Uses the ordinary thread and a separate stack"],
                "evidence_requirements": ["Started and result events"],
                "metrics": [],
            },
            {
                "seat": "performance",
                "rubric": ["Completes within the signed walls"],
                "evidence_requirements": ["Completed stack timeline"],
                "metrics": ["one result card", "zero model requests"],
            },
        ],
        "authority": {
            "attempts": 3,
            "spend_wall_usd": "10",
            "max_rounds": 3,
            "depth_cap": 2,
            "children_per_attempt": 4,
            "duration_minutes": 30,
            "signed": True,
        },
    }
    value.update(changes)
    return SymphonyLaunchPayload.model_validate(value)


@pytest.mark.asyncio
async def test_fresh_symphony_builds_three_max_judge_charters(tmp_path, monkeypatch):
    """A-021 / SD-139: a fresh home's signed Symphony must reach dispatch with three Max judges."""
    from harness.conductor import Conductor
    from harness.config import HarnessSettings
    from harness.symphony_runtime import SymphonyExecution

    home, repo = tmp_path / "home", tmp_path / "project"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@localhost",
            "commit",
            "--allow-empty",
            "-qm",
            "Initial checkpoint",
        ],
        cwd=repo,
        check=True,
    )
    context = Mock()
    context.toolset.location.return_value.workspace_root = repo
    runtime = SymphonyExecution(
        settings=HarnessSettings(osimos_home=home),
        home=home,
        context_factory=lambda _: context,
        model_context=AsyncMock(return_value=8192),
    )
    stack = SimpleNamespace(thread_id=str(uuid4()), symphony_id="fresh", launch=launch("signed"))

    class ReadyForWorkers(Exception):
        pass

    def check_charters(self, children):
        assert [charter.model_policy for charter in children[0].search.judge_charters] == [
            "max"
        ] * 3
        raise ReadyForWorkers

    monkeypatch.setattr(Conductor, "expand", check_charters)
    with pytest.raises(ReadyForWorkers):
        await runtime.run(stack, AsyncMock())


@pytest.mark.asyncio
async def test_explicit_phrase_opens_uninvented_deliberation_in_the_thread() -> None:
    """SYM10 / ADR-012: escalation opens deliberation, not autonomous criteria."""

    experience = SymphonyExperience(id_factory=ids())
    emitter = RecordingEmitter()
    history = ("prior provider turn",)

    outcome = await experience.run(
        thread_id="thread-a",
        prompt="Take this to a symphony.",
        launch=None,
        message_history=history,
        emit=emitter,
    )

    assert outcome.stop_reason is StopReason.END_TURN
    assert outcome.model_visible is False
    assert outcome.message_history == history
    assert emitter.events[0]["event_kind"] == "symphony_deliberation"
    assert emitter.events[0]["objective"] == ""
    assert emitter.events[0]["motivation"] == ""
    assert emitter.events[0]["authority"]["signed"] is False  # type: ignore[index]


@pytest.mark.asyncio
async def test_signed_deliberation_waits_for_execution_before_releasing_result() -> None:
    """F085 / ADR-012: signing cannot manufacture completed work or unanimous judges."""

    experience = SymphonyExperience(
        id_factory=ids(),
        clock=lambda: datetime(2026, 8, 17, 12, tzinfo=UTC),
    )
    opening = RecordingEmitter()
    await experience.run(
        thread_id="thread-a",
        prompt="take this to a symphony",
        launch=None,
        message_history=(),
        emit=opening,
    )
    draft_id = opening.events[0]["draft_id"]
    assert isinstance(draft_id, str)
    signed = launch(draft_id)
    completed = RecordingEmitter()
    execution = bind_execution(experience, completed)
    execution.stopped_attempt_ids = ("attempt-2",)

    outcome = await experience.run(
        thread_id="thread-a",
        prompt="Launch this symphony.",
        launch=signed,
        message_history=("provider history stays put",),
        emit=completed,
    )

    assert outcome.model_visible is False
    assert outcome.message_history == ("provider history stays put",)
    assert [event["event_kind"] for event in completed.events] == [
        "symphony_started",
        "symphony_state",
    ]
    assert completed.events[-1]["state"] == "running"
    execution.release.set()
    await asyncio.gather(*experience._tasks.values())
    result = completed.events[-1]
    assert result["state"] == "completed"
    assert result["execution_kind"] == "supervised"
    assert result["thread_id"] == "thread-a"
    assert result["search_step_ids"] == ["proof"]
    assert len(result["charter_digests"]) == 3  # type: ignore[arg-type]
    stack = await experience.read(str(result["symphony_id"]))
    assert stack is not None
    assert stack.launch.authority.spend_wall_usd == 10
    assert stack.timeline[-1] == "completed"
    assert stack.attempts[1].state == "stopped"
    assert experience.recipe_snapshot("thread-a").packet_id == stack.symphony_id
    assert experience.recipe_snapshot("another-thread").nodes == ()
    # A later steering message can retain an older snapshot in durable history.
    restored = SymphonyExperience(id_factory=ids())
    restored._hydrate((completed.events[-2], completed.events[1]))
    replayed = await restored.read(str(result["symphony_id"]))
    assert replayed is not None
    assert replayed.state == "completed"


@pytest.mark.asyncio
async def test_a_restart_reshows_every_symphony_and_stops_the_interrupted_one() -> None:
    """F135 (M3EX-13): after a restart no Symphony is forgotten; one that was running is
    stopped with its reason on the card, and a finished one keeps its result."""

    experience = SymphonyExperience(
        id_factory=ids(), clock=lambda: datetime(2026, 8, 17, 12, tzinfo=UTC)
    )
    opening = RecordingEmitter()
    await experience.run(
        thread_id="thread-a",
        prompt="take this to a symphony",
        launch=None,
        message_history=(),
        emit=opening,
    )
    completed = RecordingEmitter()
    execution = bind_execution(experience, completed)
    await experience.run(
        thread_id="thread-a",
        prompt="Launch this symphony.",
        launch=launch(str(opening.events[0]["draft_id"])),
        message_history=(),
        emit=completed,
    )
    running = completed.events[-1]
    execution.release.set()
    await asyncio.gather(*experience._tasks.values())
    finished = completed.events[-1]
    symphony_id = str(running["symphony_id"])

    restarted = SymphonyExperience(id_factory=ids())
    published = RecordingEmitter()
    bind_execution(restarted, published)
    await restarted.restore((running,))
    stopped = await restarted.read(symphony_id)
    assert stopped is not None and stopped.state == "blocked"
    assert "Osimos restarted while this ran" in str(stopped.blocked_reason)
    assert published.events[-1]["state"] == "blocked"

    again = SymphonyExperience(id_factory=ids())
    bind_execution(again, RecordingEmitter())
    await again.restore((finished,))
    kept = await again.read(symphony_id)
    assert finished["event_kind"] == "symphony_result"
    assert kept is not None and kept.state == "completed"


@pytest.mark.asyncio
async def test_draft_cannot_be_launched_from_a_different_conversation() -> None:
    """SYM10 / ADR-012: a deliberation artifact remains bound to its source chat."""

    experience = SymphonyExperience(id_factory=ids())
    opening = RecordingEmitter()
    await experience.run(
        thread_id="thread-a",
        prompt="take this to a symphony",
        launch=None,
        message_history=(),
        emit=opening,
    )

    with pytest.raises(ValueError, match="does not belong"):
        await experience.run(
            thread_id="thread-b",
            prompt="Launch this symphony.",
            launch=launch(str(opening.events[0]["draft_id"])),
            message_history=(),
            emit=RecordingEmitter(),
        )


@pytest.mark.asyncio
async def test_durable_thread_event_reopens_launch_after_daemon_restart() -> None:
    """ADR-012: reloading the same conversation must not strand its open deliberation."""

    draft_id = "00000000000000000000000044"
    restarted = SymphonyExperience(id_factory=ids())
    emitter = RecordingEmitter()
    bind_execution(restarted, emitter)

    await restarted.run(
        thread_id="thread-a",
        prompt="Launch this symphony.",
        launch=launch(draft_id),
        accepted_draft_ids=(draft_id,),
        message_history=(),
        emit=emitter,
    )

    assert emitter.events[-1]["event_kind"] == "symphony_state"
    assert emitter.events[-1]["state"] == "running"
    await restarted.close()


@pytest.mark.asyncio
async def test_the_phrase_anywhere_opens_and_the_launching_chat_steers_the_run() -> None:
    """M3W5B-09/10: the phrase inside a longer message opens the deliberation; while the
    Symphony runs, chat typed in its thread clarifies every running attempt; slash commands
    and other threads stay ordinary chat. [ADR-012, ADR-014]"""

    experience = SymphonyExperience(id_factory=ids())
    assert not experience.is_trigger("What would a symphony cost here?")
    opening = RecordingEmitter()
    await experience.run(
        thread_id="thread-a",
        prompt="Keep scratch/README.md to one line, and take this to a Symphony please.",
        launch=None,
        message_history=(),
        emit=opening,
    )
    assert opening.events[0]["event_kind"] == "symphony_deliberation"
    assert not experience.handles("thread-a", "Steer: one line only")
    launched = RecordingEmitter()
    execution = bind_execution(experience, launched)
    clarified: list[tuple[object, ...]] = []
    execution.clarify = lambda *args: clarified.append(args)
    await experience.run(
        thread_id="thread-a",
        prompt="Launch this symphony.",
        launch=launch(str(opening.events[0]["draft_id"])),
        message_history=(),
        emit=launched,
    )
    symphony_id = str(launched.events[-1]["symphony_id"])
    assert experience.handles("thread-a", "Steer: one line only")
    assert not experience.handles("thread-a", "/remember the README stays short")
    assert not experience.handles("thread-b", "Steer: one line only")

    steered = RecordingEmitter()
    outcome = await experience.run(
        thread_id="thread-a",
        prompt="Steer: one line only",
        launch=None,
        message_history=(),
        emit=steered,
    )

    assert clarified == [
        (symphony_id, f"attempt-{number}", "Steer: one line only") for number in (1, 2, 3)
    ]
    assert [attempt["follow_ups"] for attempt in steered.events[-1]["attempts"]] == [  # type: ignore[index]
        ["Steer: one line only"]
    ] * 3
    assert steered.texts[-1].startswith("Steering sent to the running Symphony")
    assert outcome.model_visible is False
    execution.release.set()
    await asyncio.gather(*experience._tasks.values())
    assert not experience.handles("thread-a", "Steer: one line only")
    await experience.close()


@pytest.mark.asyncio
async def test_live_stack_exercises_steering_without_manufacturing_completion() -> None:
    """ADR-014 and G19-G20 require typed, append-only steering classes."""

    next_id = ids()
    experience = SymphonyExperience(
        id_factory=next_id,
        clock=lambda: datetime(2026, 8, 17, 13, tzinfo=UTC),
    )
    opening = RecordingEmitter()
    await experience.run(
        thread_id="thread-a",
        prompt="take this to a symphony",
        launch=None,
        message_history=(),
        emit=opening,
    )
    original = launch(str(opening.events[0]["draft_id"]), hold_for_steering=True)
    launched = RecordingEmitter()
    bind_execution(experience, launched)
    await experience.run(
        thread_id="thread-a",
        prompt="Launch this symphony.",
        launch=original,
        message_history=(),
        emit=launched,
    )
    live = launched.events[-1]
    symphony_id = str(live["symphony_id"])
    assert live["state"] == "running"

    clarified = RecordingEmitter()
    await experience.run(
        thread_id="thread-a",
        prompt="Steer this symphony.",
        launch=None,
        intervention=SymphonyClarificationPayload(
            kind="clarification",
            symphony_id=symphony_id,
            attempt_id="attempt-1",
            instruction="Show the owner-visible lineage mark.",
        ),
        message_history=(),
        emit=clarified,
    )
    assert clarified.events[-1]["attempts"][0]["follow_ups"] == [  # type: ignore[index]
        "Show the owner-visible lineage mark."
    ]

    # Durable steering snapshots may be replayed without replacing the live execution.
    restarted = experience
    cancelled = RecordingEmitter()
    await restarted.run(
        thread_id="thread-a",
        prompt="Steer this symphony.",
        launch=None,
        intervention=SymphonyCancelAttemptPayload(
            kind="cancel_attempt",
            symphony_id=symphony_id,
            attempt_id="attempt-2",
        ),
        accepted_stack_events=(clarified.events[-1],),
        message_history=(),
        emit=cancelled,
    )
    assert [event["state"] for event in cancelled.events[:3]] == [
        "requested",
        "draining",
        "cancelled",
    ]
    cancelled_state = cancelled.events[-1]
    assert cancelled_state["attempts"][1]["partial_evidence"][-1] == (  # type: ignore[index]
        "retained after drain"
    )
    assert cancelled_state["attempts"][1]["memories_admitted"] is False  # type: ignore[index]

    forked = RecordingEmitter()
    await restarted.run(
        thread_id="thread-a",
        prompt="Steer this symphony.",
        launch=None,
        intervention=SymphonyCharterForkPayload(
            kind="charter_change",
            symphony_id=symphony_id,
            charter={
                "seat": "motivation",
                "rubric": ["Preserves the revised owner reason"],
                "evidence_requirements": ["A fresh signed fork"],
                "metrics": [],
            },
            fork_signed=True,
        ),
        accepted_stack_events=(cancelled_state,),
        message_history=(),
        emit=forked,
    )
    parent, child = forked.events
    assert parent["state"] == "blocked"
    assert (
        parent["launch"]["judge_charters"]
        == original.model_dump(mode="json")[  # type: ignore[index]
            "judge_charters"
        ]
    )
    assert child["forked_from"] == symphony_id
    assert parent["forked_to"] == child["symphony_id"]
    assert child["charter_digests"] != parent["charter_digests"]

    completed = RecordingEmitter()
    await restarted.run(
        thread_id="thread-a",
        prompt="Steer this symphony.",
        launch=None,
        intervention=SymphonyCompletePayload(
            kind="complete",
            symphony_id=str(child["symphony_id"]),
        ),
        accepted_stack_events=(parent, child),
        message_history=(),
        emit=completed,
    )
    assert completed.events[-1]["event_kind"] == "symphony_state"
    assert completed.events[-1]["state"] == "running"
    await experience.close()


def test_launch_requires_core_charter_order_performance_metrics_and_signature() -> None:
    """ADR-012 / D.2 102 / T2: auto mode cannot omit judgment or authority acceptance. M3GD /
    SPEC B.6 r14: exercised refusal: "the performance charter requires precalculated metrics".
    """

    valid = launch("00000000000000000000000001").model_dump(mode="json")
    valid["judge_charters"][2]["metrics"] = []
    with pytest.raises(ValidationError, match="performance charter"):
        SymphonyLaunchPayload.model_validate(valid)

    valid = launch("00000000000000000000000001").model_dump(mode="json")
    valid["authority"]["signed"] = False
    with pytest.raises(ValidationError, match="literal_error"):
        SymphonyLaunchPayload.model_validate(valid)


@pytest.mark.parametrize(
    "damage,message",
    [
        ("metric-seat", "precalculated metrics belong only to performance"),
        ("recipe", "recipe step ids must be unique"),
        ("judges", "judge charters must fix motivation, implementation, performance"),
    ],
)
def test_signed_launch_cannot_mix_judge_authority_or_step_identity(damage, message) -> None:
    """T2 / D.2 102: a paid launch preserves distinct judge authority and workspace steps.
    [ADR-012] M3GD / SPEC B.6 r14: exercised refusals: "judge charters must fix motivation,
    implementation, performance"; "precalculated metrics belong only to performance"; "recipe
    step ids must be unique".
    """
    raw = launch("00000000000000000000000001").model_dump(mode="json")
    if damage == "metric-seat":
        raw["judge_charters"][0]["metrics"] = ["misplaced"]
    elif damage == "recipe":
        raw["recipe"].append(raw["recipe"][0])
    else:
        raw["judge_charters"][1]["seat"] = "motivation"
    with pytest.raises(ValidationError, match=message):
        SymphonyLaunchPayload.model_validate(raw)


@pytest.mark.asyncio
async def test_run_loop_routes_both_symphony_turns_locally_and_keeps_fifo_events() -> None:
    """ADR-012: the escalation protocol lives in the ordinary journaled run lifecycle."""

    next_id = ids()
    factory = EnvelopeFactory(
        machine_id="machine",
        agent_id="agent",
        id_factory=next_id,
    )
    experience = SymphonyExperience(id_factory=next_id)
    loop = RunLoop(
        ForbiddenRunner(),
        factory,
        run_id_factory=next_id,
        symphony_experience=experience,
    )
    execution = ControlledExecution()
    experience.bind(execution, loop.publish_symphony_state)
    sink = EnvelopeSink()
    thread_id = "12345678-1234-5678-1234-567812345678"
    await loop.attach(sink)
    await loop.submit(
        thread_id=thread_id,
        prompt_id="00000000000000000000000090",
        prompt="take this to a symphony",
        sink=sink,
    )
    await asyncio.wait_for(sink.done.wait(), 1)
    draft_event = next(
        message.payload.event
        for message in sink.messages
        if message.type is MessageType.RUN_DELTA
        and getattr(message.payload, "kind", None) == "event"
        and message.payload.event.get("event_kind") == "symphony_deliberation"
    )

    sink.done.clear()
    await loop.submit(
        thread_id=thread_id,
        prompt_id="00000000000000000000000091",
        prompt="Launch this symphony.",
        symphony=launch(str(draft_event["draft_id"])),
        sink=sink,
    )
    await asyncio.wait_for(sink.done.wait(), 1)
    result_event = next(
        message.payload.event
        for message in sink.messages
        if message.type is MessageType.RUN_DELTA
        and getattr(message.payload, "kind", None) == "event"
        and message.payload.event.get("event_kind") == "symphony_state"
    )

    assert result_event["thread_id"] == thread_id
    assert result_event["state"] == "running"
    assert sum(message.type is MessageType.RUN_DONE for message in sink.messages) == 2
    sink.done.clear()
    await loop.submit(
        thread_id=thread_id,
        prompt_id="00000000000000000000000092",
        prompt="Keep the same scope.",
        sink=sink,
        symphony_intervention=SymphonyClarificationPayload(
            kind="clarification",
            symphony_id=result_event["symphony_id"],
            attempt_id="attempt-1",
            instruction="Keep the same scope.",
        ),
    )
    await asyncio.wait_for(sink.done.wait(), 1)
    # M3W5B-10: plain typing in the launching chat steers it; the model runner never runs.
    sink.done.clear()
    await loop.submit(
        thread_id=thread_id,
        prompt_id="00000000000000000000000093",
        prompt="Steer: keep it to one line.",
        sink=sink,
    )
    await asyncio.wait_for(sink.done.wait(), 1)
    steered = await experience.read(result_event["symphony_id"])
    assert [attempt.follow_ups[-1] for attempt in steered.attempts] == [
        "Steer: keep it to one line."
    ] * 3
    execution.release.set()
    await asyncio.gather(*experience._tasks.values())
    assert (await experience.read(result_event["symphony_id"])).state == "completed"
    snapshots = [m for m in sink.messages if m.type is MessageType.THREAD_SNAPSHOT]
    states = [
        event
        for message in snapshots[-1].payload.messages
        if message["role"] == "assistant"
        for event in message["events"]
        if event.get("event_kind") == "symphony_state"
    ]
    assert states[-1]["state"] == "completed"
    await experience.close()
    await loop.close()
