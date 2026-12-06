"""SPEC C.7 / M3SJ: workflow completion crosses the real typed envelope boundary."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_run_loop import RecordingResolver

from harness._shared.jobs import WorkflowDefinition
from harness.envelope import EnvelopeFactory, StopReason, generate_ulid
from harness.jobs import JobScheduler
from harness.model_policy import ThreadModelResolution
from harness.run_loop import RunLoop
from harness.run_protocol import TurnOutcome
from harness.shell_fence import fence_status
from harness.spine_client import SpineClientError
from harness.toolset_runtime import LazyStandardToolset


@pytest.mark.asyncio
async def test_palace_trigger_reads_principal_graph_without_id_filter(tmp_path):
    """A-069: Palace events need the real graph query's explicit nullable selector."""

    class Palace:
        async def memory_graph(self, request):
            assert request.principal_id == "verification" and request.memory_ids is None
            return SimpleNamespace(nodes=[])

    scheduler = JobScheduler(
        spine=Palace(),
        settings=SimpleNamespace(principal_id="verification", osimos_home=tmp_path),
        loop=None,
        definitions={},
        toolset_for=None,
    )
    assert await scheduler.cursor(SimpleNamespace(trigger="palace"))


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [None, "retry", "restart"])
async def test_workflow_receives_typed_events_and_finishes_exit_check(tmp_path, outage):
    """SPEC C.7 / M3SJ: typed deltas must not silently disconnect the completion observer."""

    from harness.agent_prompts import PROMPTS, HomePrompts

    received = []
    exit_prompt = PROMPTS["workflow.exit"]
    HomePrompts(tmp_path).save(exit_prompt, " Verify the receipt. ", exit_prompt.digest)

    class Runner:
        async def run(self, *, emit, **kwargs):
            received.append(kwargs["prompt"])
            await emit.event({"event_kind": "tool_result", "result": "done"})
            await emit.text("Done.")
            return TurnOutcome(StopReason.END_TURN, (), assistant_text="Done.")

    class Palace:
        unavailable = bool(outage)
        finished = []

        async def jobs(self, machine_id):
            return {
                "jobs": [],
                "runs": [
                    {
                        **run,
                        "job_id": "job",
                        "state": "running" if not self.finished else "completed",
                        "definition": recipe.model_dump(mode="json"),
                    }
                ],
            }

        async def job_write(self, method, path, body):
            if self.unavailable:
                raise SpineClientError("Palace unreachable")
            self.finished.append(body)

    thread_id, model = str(uuid4()), "openrouter:openai/gpt-4.1"
    resolution = ThreadModelResolution(model=model, context_tokens=1000, policy=f"pinned:{model}")
    loop = RunLoop(
        Runner(),
        EnvelopeFactory(machine_id="workflow-test"),
        model_resolver=RecordingResolver({thread_id: resolution}, {model: resolution}),
    )
    tools = LazyStandardToolset(
        cwd=tmp_path,
        workspace_root=tmp_path,
        agent_id="workflow-test",
        machine_id="test",
    )
    palace = Palace()
    options = dict(
        spine=palace,
        settings=SimpleNamespace(
            machine_id="test", chat_model=model, model_context_tokens=1000, osimos_home=tmp_path
        ),
        loop=loop,
        definitions={},
        toolset_for=lambda _: tools,
    )
    scheduler = JobScheduler(**options)
    recipe = WorkflowDefinition(
        name="Check",
        prompt="Check",
        folder=str(tmp_path),
        model_policy=f"pinned:{model}",
        budget_usd="0.01",
        memory_scope="none",
        exit_condition="true",
    )
    run = {"run_id": generate_ulid(), "thread_id": thread_id, "job_id": "job"}
    try:
        await asyncio.wait_for(
            scheduler._execute(run, recipe),
            timeout=10,
        )
        assert received == ["Check\n\nVerify the receipt.\ntrue"]
        if outage:
            if outage == "restart":
                scheduler = JobScheduler(**options)
            waiting = await scheduler.snapshot()
            assert "waiting" in str(waiting).lower()
            palace.unavailable = False
            scheduler.start()
            async with asyncio.timeout(7):
                while not palace.finished:
                    await asyncio.sleep(0.02)
        has_fence, _ = fence_status()
        assert palace.finished == [
            {
                "machine_id": "test",
                "state": "completed" if has_fence else "failed",
                "verdict": "Exit check passed."
                if has_fence
                else (
                    "Exit check failed: Secure shell is unavailable on this host; "
                    "use read, edit, and write instead."
                ),
            }
        ]
    finally:
        await scheduler.stop()
        await loop.close()
        await tools.close()


@pytest.mark.asyncio
async def test_a_failed_run_says_why(tmp_path):
    """M3EX-23 / A-069: a failed job run records the turn's reason, not only 'error'."""

    class Runner:
        async def run(self, **kwargs):
            raise RuntimeError("The Palace refused this run's memory.")

    class Palace:
        finished = []

        async def job_write(self, method, path, body):
            self.finished.append(body)

    thread_id, model = str(uuid4()), "openrouter:openai/gpt-4.1"
    resolution = ThreadModelResolution(model=model, context_tokens=1000, policy=f"pinned:{model}")
    loop = RunLoop(
        Runner(),
        EnvelopeFactory(machine_id="workflow-test"),
        model_resolver=RecordingResolver({thread_id: resolution}, {model: resolution}),
    )
    palace = Palace()
    scheduler = JobScheduler(
        spine=palace,
        settings=SimpleNamespace(
            machine_id="test", chat_model=model, model_context_tokens=1000, osimos_home=tmp_path
        ),
        loop=loop,
        definitions={},
        toolset_for=None,
    )
    recipe = WorkflowDefinition(
        name="Check",
        prompt="Check",
        folder=str(tmp_path),
        model_policy=f"pinned:{model}",
        budget_usd="0.01",
        memory_scope="none",
        exit_condition="true",
    )
    try:
        await asyncio.wait_for(
            scheduler._execute(
                {"run_id": generate_ulid(), "thread_id": thread_id, "job_id": "job"}, recipe
            ),
            timeout=10,
        )
        assert palace.finished == [
            {
                "machine_id": "test",
                "state": "failed",
                "verdict": "Run ended: error. The Palace refused this run's memory.",
            }
        ]
    finally:
        await loop.close()


def test_the_jobs_help_example_is_a_valid_recipe(capsys):
    """M3EX-23 / A-069: the recipe format `osimos jobs --help` shows is one the Palace accepts."""
    from harness import cli

    with pytest.raises(SystemExit):
        cli.main(["jobs", "--help"])
    example = capsys.readouterr().out.split("example:\n", 1)[1]
    WorkflowDefinition.model_validate(json.loads(example))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        ("folder", "folder is missing"),
        ("file", "path and permissions"),
        ("queue", "Palace could not check"),
    ],
)
async def test_trigger_error_names_the_failed_job_and_another_job_still_starts(
    tmp_path, monkeypatch, failure, reason
):
    """A-069: a failed trigger check must not starve an unrelated due workflow."""
    from datetime import UTC, datetime

    recipe = WorkflowDefinition(
        name="Invoice inbox",
        prompt="Check",
        folder=str(tmp_path / "moved" if failure == "folder" else tmp_path),
        model_policy="elbow",
        budget_usd="0.01",
        exit_condition="true",
        trigger="queue" if failure == "queue" else "file",
        trigger_path=None if failure == "queue" else "invoice",
    )
    healthy = recipe.model_copy(
        update={
            "name": "Calendar",
            "folder": str(tmp_path),
            "trigger": None,
            "trigger_path": None,
            "cron": "* * * * *",
        }
    )
    jobs = [
        {
            "job_id": generate_ulid(),
            "revision": 1,
            "definition": d.model_dump(mode="json"),
            "enabled": True,
            "next_run_at": None if d.trigger else datetime.now(UTC).isoformat(),
            "trigger_cursor": None,
        }
        for d in (recipe, healthy)
    ]
    started = asyncio.Event()
    if failure == "file":
        (tmp_path / "invoice").touch()
        read = Path.read_bytes

        def inaccessible(path):
            if path == tmp_path / "invoice":
                raise PermissionError("denied")
            return read(path)

        monkeypatch.setattr(Path, "read_bytes", inaccessible)

    class Palace:
        async def approval_queue(self, principal_id):
            raise SpineClientError("Queue unavailable")

        async def jobs(self, machine_id):
            return {"jobs": [dict(job) for job in jobs], "runs": []}

        async def job_write(self, method, path, body):
            assert path == f"v1/jobs/{jobs[1]['job_id']}/runs"
            return {**body, "job_id": jobs[1]["job_id"]}

    async def record_start(run, definition):
        assert definition.name == "Calendar"
        started.set()

    scheduler = JobScheduler(
        spine=Palace(),
        settings=SimpleNamespace(machine_id="test", principal_id="test", osimos_home=tmp_path),
        loop=None,
        definitions={},
        toolset_for=None,
    )
    scheduler._execute = record_start
    scheduler.start()
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        snapshot = await scheduler.snapshot()
        broken = snapshot["jobs"][0]
        assert broken["definition"]["name"] == "Invoice inbox"
        assert reason in broken["check_error"]
    finally:
        await scheduler.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["different", "absent", "already recorded", "unreadable"])
async def test_a_local_verdict_defers_to_the_palace_without_blocking_other_jobs(tmp_path, outcome):
    """A-069: one run's result must neither erase Palace history nor stop another workflow."""
    recipe = WorkflowDefinition(
        name="Receipts",
        prompt="File",
        folder=str(tmp_path),
        model_policy="elbow",
        budget_usd="0.01",
        exit_condition="true",
    )
    job = dict(
        job_id="receipt",
        enabled=True,
        revision=1,
        next_run_at=None,
        trigger_cursor=None,
        definition=recipe.model_dump(mode="json"),
    )
    run = dict(
        job_id="receipt",
        run_id="old",
        thread_id="thread",
        definition=job["definition"],
        state="interrupted",
        verdict="Earlier shutdown.",
    )
    local = dict(job_id="receipt", name="Receipts", state="completed", verdict="Exit check passed.")
    if outcome == "already recorded":
        run.update(state=local["state"], verdict=local["verdict"])
    elif outcome == "unreadable":
        run.update(state="running", verdict=None)
    healthy = dict(job, job_id="due", next_run_at="2001-01-01T00:00:00+00:00")
    started = asyncio.Event()
    claims = []

    class Palace:
        async def jobs(self, machine_id):
            return {
                "jobs": [dict(job), dict(healthy)],
                "runs": [] if outcome == "absent" else [dict(run)],
            }

        async def job_write(self, method, path, body):
            if path.endswith("/finish"):
                raise SpineClientError("Run is absent or already finished.")
            claims.append(path)
            return body

    async def record(run, definition):
        started.set()

    options = dict(
        spine=Palace(),
        settings=SimpleNamespace(machine_id="test", osimos_home=tmp_path),
        loop=None,
        definitions={},
        toolset_for=None,
    )
    scheduler = JobScheduler(**options)
    scheduler._execute = record
    scheduler.results.mkdir(parents=True)
    path = scheduler.results / "old.json"
    path.write_text("" if outcome == "unreadable" else json.dumps(local))
    scheduler.start()
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
    finally:
        await scheduler.stop()
    assert claims == ["v1/jobs/due/runs"]
    reopened = JobScheduler(**options)
    snapshot = await reopened.snapshot()
    owner, other = snapshot["jobs"]
    assert not other.get("result_notices")
    notes = " ".join(owner.get("result_notices", []))
    if outcome == "unreadable":
        assert "cannot be read" in notes
        assert path.exists() and snapshot["runs"][0]["state"] == "running"
    else:
        assert not path.exists()
        if outcome == "already recorded":
            assert not notes
        else:
            assert "completed" in notes and "Exit check passed." in notes
            assert (
                ("interrupted" in notes and "Earlier shutdown." in notes)
                if outcome == "different"
                else "no record" in notes
            )
        reopened._execute = record
        await reopened.launch(job, manual=True)
        await reopened.stop()
        assert claims[-1] == "v1/jobs/receipt/runs"
