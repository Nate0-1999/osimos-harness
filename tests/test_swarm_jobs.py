"""Exercise request admission, task isolation and deadline delivery through Jobs."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_run_loop import RecordingResolver

from harness._shared.jobs import WorkflowDefinition
from harness.envelope import EnvelopeFactory, MessageType, StopReason, generate_ulid
from harness.jobs import JobScheduler, RequestInput, WorkflowSave, WorkflowTurnRunner
from harness.model_policy import ThreadModelResolution
from harness.run_loop import RunLoop
from harness.run_protocol import TurnOutcome
from harness.spend_walls import SpendLimits, SpendWalls
from harness.swarm import SwarmRequest, current, model_interval
from harness.transcript import DamagedConversation, TranscriptJournal, TranscriptJournalUnavailable
from harness.visualization import agent_profile
from tests.test_agent_runtime import settings


def recipe(folder, **updates):
    return WorkflowDefinition.model_validate(
        {
            "name": "Notes",
            "prompt": "Join notes",
            "folder": str(folder),
            "model_policy": "elbow",
            "budget_usd": "0.12",
            "exit_condition": "true",
            "memory_scope": "none",
            "request_timeout_seconds": 5,
            **updates,
        }
    )


def record(seconds=5):
    now = datetime.now(UTC)
    return {
        "run_id": generate_ulid(),
        "job_id": "job",
        "thread_id": str(uuid4()),
        "request": {
            "sender": "local",
            "received": now.isoformat(),
            "deadline": (now + timedelta(seconds=seconds)).isoformat(),
            "input": "notes",
        },
    }


def scheduler(tmp_path, loop=None):
    return JobScheduler(
        spine=SimpleNamespace(job_write=AsyncMock()),
        settings=SimpleNamespace(
            osimos_home=tmp_path, machine_id="machine", spine_url="https://palace.example"
        ),
        loop=loop,
        definitions={},
        toolset_for=None,
        journal=TranscriptJournal(tmp_path / "journal"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes,reason",
    [
        ({}, "Confirm the planning skill"),
        ({"memory_scope": "workspace"}, "memory_scope"),
        ({"allow": ["remote"]}, "wall grants"),
    ],
)
async def test_request_save_explains_authority(tmp_path, changes, reason):
    """A-084: invalid unattended memory and grants must never ride a generic approval."""
    job = scheduler(tmp_path)
    with pytest.raises(ValueError, match=reason):
        await job.save(
            "job",
            WorkflowSave(definition=recipe(tmp_path, **changes), grants_confirmed=bool(changes)),
        )
    job.spine.job_write.assert_not_awaited()


@pytest.mark.asyncio
async def test_request_may_use_the_configured_palace(tmp_path):
    """A-069: handing in a request on this computer must work with its configured Palace."""
    job = scheduler(tmp_path)
    job.spine.job_write.return_value = {"run_id": "already-received"}
    reply = await job.launch(
        {"definition": recipe(tmp_path).model_dump(), "revision": 2, "job_id": "j"},
        manual=True,
        request=RequestInput(key=uuid4(), text="notes"),
    )
    assert reply["run_id"] == "already-received"
    assert job.spine.job_write.await_args.args[2]["request_text"] == "notes"
    with pytest.raises(ValidationError):
        RequestInput(key=uuid4(), text="  \n")


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["expired", "resolving", "starting", "spend"])
async def test_deadline_stops_work_and_delivers_the_failed_record(tmp_path, phase):
    """A-069: the receipt deadline covers model resolution and a wait at the real spend wall."""
    run = record(-1 if phase == "expired" else 0.35)
    stopped = asyncio.Event()
    wall_entered = asyncio.Event()

    class Runner:
        async def run(self, *, emit, **kwargs):
            from decimal import Decimal

            from test_spend_walls import Gateway

            gateway = Gateway()
            gateway.total = Decimal("1")
            walls = SpendWalls(tmp_path / "limits", gateway, gateway.read)
            await walls.configure(SpendLimits(day_usd="0.01"))
            try:
                with walls.bind(emit.run_id, emit):
                    wall_entered.set()
                    from harness.spend_walls import _current

                    await walls.check(_current.get())
            finally:
                stopped.set()
            raise AssertionError("A blocking wall admitted the model.")

    class Resolver(RecordingResolver):
        async def resolve(self, thread_id):
            if phase == "resolving":
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            return await super().resolve(thread_id)

    model = settings().chat_model
    res = ThreadModelResolution(model=model, context_tokens=1000, policy="pinned")
    job = scheduler(tmp_path)
    job.loop = RunLoop(
        Runner(),
        EnvelopeFactory(machine_id="test"),
        transcript_journal=job.journal,
        model_resolver=Resolver({run["thread_id"]: res}, {model: res}),
    )
    if phase == "starting":
        publish = job.loop._publish_locked

        async def hold_start(thread, envelope):
            await publish(thread, envelope)
            if envelope.type.value == "run.started":
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

        job.loop._publish_locked = hold_start
    try:
        await asyncio.wait_for(job._execute(run, recipe(tmp_path)), 3)
        finish = job.spine.job_write.await_args.args[2]
        assert finish["state"] == "failed" and "deadline" in finish["verdict"]
        assert wall_entered.is_set() == (phase == "spend")
        assert stopped.is_set() == (phase != "expired")
        rows = [
            json.loads(s)
            for s in job.journal.path_for_thread(run["thread_id"]).read_text().splitlines()
        ]
        edges = [r["edge"] for r in rows if r["record_type"] == "swarm_action"]
        ended_at = edges[-1]["at_us"] / 1e6
        assert 0 <= ended_at - datetime.fromisoformat(run["request"]["deadline"]).timestamp() < 2
        assert edges[-1]["kind"] == "request" and edges[-1]["outcome"] == "failed"
        profile = agent_profile(job.journal, tmp_path, {}, run["thread_id"])
        assert profile["swarm"]["marks"][0]["outcome"] == "failed"
        assert profile["run"]["end"] is not None
    finally:
        await job.loop.close()


@pytest.mark.asyncio
async def test_overlapping_and_queued_turns_bind_only_their_own_request(tmp_path):
    """A-093: ordinary jobs and conversations cannot acquire a concurrent request’s trace."""
    journal = TranscriptJournal(tmp_path / "journal")
    runs = [record() for _ in range(2)]
    scopes = [SwarmRequest(r, journal) for r in runs]
    for scope in scopes:
        scope.edge(scope.root, "request", "start")
    seen = {}
    entered = [asyncio.Event(), asyncio.Event()]
    release = asyncio.Event()
    finished = asyncio.Event()

    async def ordinary_worker(name):
        from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
        from pydantic_ai.models.function import FunctionModel
        from test_compaction import _delegate_turn, _delegating_parent

        from harness.toolset import open_standard_toolset
        from tests.test_agent_runtime import context

        project = tmp_path / name
        project.mkdir()
        (project / "note.txt").write_text(name)
        toolset = await open_standard_toolset(cwd=project, workspace_root=project)

        def worker(messages, info):
            last = messages[-1].parts[-1]
            if isinstance(last, ToolReturnPart):
                assert name in str(last.content)
                return ModelResponse([TextPart("read the note")])
            return ModelResponse([ToolCallPart("read", {"path": "note.txt"}, tool_call_id="read")])

        try:
            model = FunctionModel(function=worker, stream_function=_delegating_parent([]))
            _, rows, _ = await _delegate_turn(project, model, deps=context(toolset=toolset))
            assert any(row["record_type"] == "worker_return" for row in rows)
            assert all(row["record_type"] != "swarm_action" for row in rows)
        finally:
            await toolset.close()

    class Runner:
        async def run(self, *, prompt, **kwargs):
            return await self.work(prompt, "chat")

        async def run_workflow(self, *, prompt, memory_scope, **kwargs):
            return await self.work(prompt, memory_scope)

        async def work(self, prompt, mode):
            req = current.get()
            if prompt in ("conversation", "job"):
                await ordinary_worker(prompt)
            seen[prompt] = (req.root if req else None, mode)
            with model_interval():
                if prompt in ("0", "1"):
                    entered[int(prompt)].set()
                    await release.wait()
            if prompt == "followup":
                finished.set()
            return TurnOutcome(StopReason.END_TURN, (), assistant_text="done")

    threads = [r["thread_id"] for r in runs] + [str(uuid4()), str(uuid4())]
    model = settings().chat_model
    res = ThreadModelResolution(model=model, context_tokens=1000, policy="pinned")
    definitions = {t: recipe(tmp_path) for t in threads[:2]}
    definitions[threads[3]] = recipe(
        tmp_path, request_timeout_seconds=None, memory_scope="workspace"
    )
    loop = RunLoop(
        WorkflowTurnRunner(Runner(), definitions),
        EnvelopeFactory(machine_id="test"),
        transcript_journal=journal,
        model_resolver=RecordingResolver(dict.fromkeys(threads, res), {model: res}),
    )

    async def send(thread, prompt, **kwargs):
        return await loop.submit(
            thread_id=thread, prompt_id=generate_ulid(), prompt=prompt, **kwargs
        )

    try:
        async with asyncio.timeout(15):
            for i in range(2):
                await send(threads[i], str(i), swarm=scopes[i])
            await asyncio.gather(*(e.wait() for e in entered))
            await send(threads[0], "followup")
            await send(threads[2], "conversation")
            await send(threads[3], "job")
            while not {"conversation", "job"} <= seen.keys():
                await asyncio.sleep(0)
            release.set()
            await finished.wait()
        assert seen == {
            "0": (scopes[0].root, "none"),
            "1": (scopes[1].root, "none"),
            "conversation": (None, "chat"),
            "job": (None, "workspace"),
            "followup": (None, "none"),
        }
        for i, thread in enumerate(threads):
            rows = [json.loads(s) for s in journal.path_for_thread(thread).read_text().splitlines()]
            assert {
                r["edge"]["request_id"] for r in rows if r["record_type"] == "swarm_action"
            } == ({scopes[i].root} if i < 2 else set())
        assert "swarm" not in agent_profile(journal, tmp_path, {}, threads[0])
    finally:
        release.set()
        await loop.close()


@pytest.mark.asyncio
async def test_outbox_closes_root_with_the_palace_verdict(tmp_path):
    """A-069: a conflicting Palace verdict must close the root before retiring the local outbox."""
    job = scheduler(tmp_path)
    run = record()
    req = SwarmRequest(run, job.journal)
    req.edge(req.root, "request", "start")
    definition = recipe(tmp_path)
    job.spine.jobs = AsyncMock(
        return_value={
            "jobs": [],
            "runs": [
                {
                    **run,
                    "definition": definition.model_dump(),
                    "state": "cancelled",
                    "verdict": "Palace cancellation",
                }
            ],
        }
    )
    pending = job.results / (req.root + ".json")
    pending.parent.mkdir(parents=True)
    pending.write_text(
        json.dumps(
            dict(
                job_id="job",
                name="Notes",
                state="completed",
                verdict="local answer",
                swarm_thread=run["thread_id"],
            )
        )
    )
    job.start()
    try:
        async with asyncio.timeout(2):
            while pending.exists():
                await asyncio.sleep(0.01)
        rows = job.journal.path_for_thread(run["thread_id"]).read_text().splitlines()
        assert json.loads(rows[-1])["edge"]["outcome"] == "failed"
    finally:
        await job.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["running", "completed"])
@pytest.mark.parametrize(
    "damage", ["torn", "invalid", "absent", "catalog_damage", "append_refusal"]
)
async def test_damaged_request_does_not_block_a_due_job(tmp_path, state, damage, monkeypatch):
    """A-121: damage in one request cannot strand its verdict or another due workflow."""
    job = scheduler(tmp_path)
    run = record()
    req = SwarmRequest(run, job.journal)
    req.edge(req.root, "request", "start")
    path = job.journal.path_for_thread(run["thread_id"])
    if damage == "absent":
        path.unlink()
    elif damage in ("catalog_damage", "append_refusal"):
        # Parses as JSON and belongs to this thread, but cannot be hydrated.
        row = {"record_type": "", "thread_id": run["thread_id"]}
        damaged = path.read_bytes() + json.dumps(row).encode() + b"\n"
        path.write_bytes(damaged)
        if damage == "catalog_damage":
            with pytest.raises(DamagedConversation):
                job.journal.require_available(run["thread_id"])
        refused = []
        append = job.journal.append_swarm

        def observe_refusal(*args):
            try:
                return append(*args)
            except (DamagedConversation, TranscriptJournalUnavailable) as exc:
                refused.append(type(exc))
                raise

        monkeypatch.setattr(job.journal, "append_swarm", observe_refusal)
    else:
        damaged = path.read_bytes() + (b'{"torn"' if damage == "torn" else b"invalid\n")
        path.write_bytes(damaged)
    ordinary = {
        "job_id": "ordinary",
        "enabled": True,
        "next_run_at": datetime.now(UTC).isoformat(),
        "definition": recipe(tmp_path, request_timeout_seconds=None).model_dump(),
        "trigger_cursor": None,
    }
    job.spine.jobs = AsyncMock(
        return_value={
            "jobs": [ordinary],
            "runs": [
                {
                    **run,
                    "definition": recipe(tmp_path).model_dump(),
                    "state": state,
                    "verdict": "answer",
                }
            ],
        }
    )
    pending = job.results / (req.root + ".json")
    pending.parent.mkdir(parents=True)
    pending.write_text(
        json.dumps(
            dict(
                job_id="job",
                name="Notes",
                state="completed",
                verdict="answer",
                swarm_thread=run["thread_id"],
            )
        )
    )
    job.launch = AsyncMock()
    job.start()
    try:
        async with asyncio.timeout(2):
            while not job.error and not job.launch.await_count:
                if job._task.done():
                    job._task.result()
                await asyncio.sleep(0.01)
        assert job.launch.await_count == 1, job.error
        assert not pending.exists()
        assert job.spine.job_write.await_count == (state == "running")
        if damage in ("catalog_damage", "append_refusal"):
            expected = (
                DamagedConversation if damage == "catalog_damage" else TranscriptJournalUnavailable
            )
            assert refused == [expected]
        assert not path.exists() if damage == "absent" else path.read_bytes() == damaged
    finally:
        await job.stop()


@pytest.mark.asyncio
async def test_request_edges_share_the_worker_clock_when_palace_is_ahead(tmp_path):
    """A-093: remote receipt time must not put local child actions outside the request."""
    import sqlite3

    from harness.swarm_trace import compare, display, snapshot

    run = record()
    received = datetime.now(UTC) + timedelta(minutes=3)
    run["request"].update(
        received=received.isoformat(), deadline=(received + timedelta(seconds=5)).isoformat()
    )

    async def submit(*, swarm, **kwargs):
        swarm.point("skill", "chosen")
        raise ValueError("manager stopped")

    job = scheduler(
        tmp_path, SimpleNamespace(request_snapshot=AsyncMock(), submit=submit, detach=AsyncMock())
    )
    await job._execute(run, recipe(tmp_path))
    thread = run["thread_id"]
    edges, pos = snapshot(job.journal.path_for_thread(thread), thread)
    result = compare(
        lambda: sqlite3.connect(":memory:"),
        job.journal,
        thread,
        {**run, "state": "failed"},
        pos,
        display(edges, pos)["marks"],
    )
    assert result["verified"], result["mismatches"]
    assert run["request"]["received"] == received.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize("skew", [-3600, 3600])
async def test_request_deadline_counts_palace_duration_from_local_claim(tmp_path, skew):
    """A-069: a skewed Palace clock cannot shorten or extend the locally claimed run."""
    job = scheduler(tmp_path)
    started = asyncio.Event()

    async def wait_for_snapshot(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    job.loop = SimpleNamespace(request_snapshot=wait_for_snapshot, detach=AsyncMock())
    received = datetime.now(UTC) + timedelta(seconds=skew)
    request = record()["request"]
    request.update(
        received=received.isoformat(), deadline=(received + timedelta(seconds=0.4)).isoformat()
    )

    async def write(method, path, body):
        if path.endswith("/runs"):
            return {**body, "job_id": "job", "request": request}

    job.spine.job_write.side_effect = write
    run = await job.launch(
        {"job_id": "job", "definition": recipe(tmp_path).model_dump(), "revision": 1},
        manual=True,
        request=RequestInput(key=uuid4(), text="notes"),
    )
    # Time spent waiting for the scheduled task to run counts against the claim.
    import time

    time.sleep(0.25)
    try:
        async with asyncio.timeout(0.32):
            await started.wait()
            await asyncio.shield(job.tasks[run["run_id"]])
        assert (
            job.spine.job_write.await_args.args[2]["verdict"] == "The request reached its deadline."
        )
    finally:
        await job.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "delivery", ["settled", "executing", "pending", "other_selection", "new_turn", "missing"]
)
async def test_profiler_observes_delivery_after_the_palace_answers(tmp_path, delivery):
    """A-093: a terminal Palace receipt cannot freeze a healthy or unselected turn."""
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from harness.visualization import mount_visualization_routes

    job = scheduler(tmp_path)
    run = record()
    request = SwarmRequest(run, job.journal)
    request.edge(request.root, "request", "start")
    reached = asyncio.Event()
    release = asyncio.Event()

    async def jobs():
        reached.set()
        await release.wait()
        return {"runs": [{**run, "state": "completed"}]}

    app = FastAPI()
    mount_visualization_routes(
        app,
        home=tmp_path,
        journal=job.journal,
        root=tmp_path,
        graph_reader=None,
        curator_reader=None,
        spend_reader=None,
        progress_reader=None,
        jobs_reader=jobs,
        request_in_flight=job.holds_run,
    )
    thread = run["thread_id"]
    params = {"thread_id": thread}
    result = dict(
        job_id="job", name="Notes", state="completed", verdict="answer", swarm_thread=thread
    )
    if delivery == "other_selection":
        params["run_id"] = "another-turn"
        release.set()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        reading = asyncio.create_task(client.get("/v1/profile", params=params))
        if delivery != "other_selection":
            await asyncio.wait_for(reached.wait(), 5)
            if delivery == "settled":
                await job._deliver(request.root, result)
                job.spine.job_write.assert_awaited_once()
            elif delivery == "executing":
                job.tasks[request.root] = asyncio.current_task()
            elif delivery == "missing":
                job.journal.path_for_thread(thread).unlink()
            elif delivery == "new_turn":
                other = generate_ulid()
                job.journal.append_event(
                    thread,
                    EnvelopeFactory(machine_id="test").create(
                        MessageType.RUN_STARTED,
                        {"run_id": other, "prompt_id": generate_ulid()},
                        thread_id=thread,
                    ),
                )
            else:
                job.results.mkdir(parents=True)
                (job.results / f"{request.root}.json").write_text(json.dumps(result))
            release.set()
        profile = (await reading).json()
        if delivery == "missing":
            assert profile["run"] is None and not profile["runs"] and "swarm" not in profile
            return
        if delivery == "new_turn":
            assert profile["run"]["id"] == other and "swarm" not in profile
            assert all(entry["end"] is None for entry in profile["runs"])
            return
        trace = profile["swarm"]
        assert "incomplete_state" not in trace
        if delivery == "settled":
            assert profile["run"]["end"] == trace["marks"][0]["end_us"] / 1e6
            proof = await client.post(
                f"/v1/profile/{thread}/proof",
                json={"position": trace["position"], "marks": trace["marks"]},
            )
            assert proof.json()["verified"] and proof.json()["differences"] == 0
        else:
            assert profile["run"]["end"] is None and profile["runs"][0]["end"] is None
