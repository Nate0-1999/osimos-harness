"""M3SJ / SD-059: the daemon runs saved recipes through its ordinary thread loop."""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from harness._shared.jobs import WorkflowDefinition
from harness.bundle import SealedTools, bundle_definition, bundle_record
from harness.envelope import MessageType, generate_ulid
from harness.model_policy import ModelPolicyResolver, parse_model_policy
from harness.onboarding import OnboardingError, _atomic_write_config, osimos_home
from harness.prompt_run import with_home_prompts, wording
from harness.spend_walls import workflow_budget
from harness.spine_client import MemoryGraphQuery, SpineClientError
from harness.swarm import SwarmRequest
from harness.transcript import DamagedConversation, TranscriptJournalUnavailable


class WorkflowTurnRunner:
    def __init__(self, delegate, definitions):
        self.delegate, self.definitions = delegate, definitions

    async def run(self, **kwargs):
        definition = self.definitions.get(kwargs["thread_id"])
        if definition is None:
            return await self.delegate.run(**kwargs)
        with workflow_budget(definition.budget_usd):
            return await self.delegate.run_workflow(memory_scope=definition.memory_scope, **kwargs)


class WorkflowModelResolver:
    """Resolve a saved policy before the ordinary loop opens its new thread."""

    def __init__(self, delegate, definitions, settings, catalog, burn=None):
        self.delegate, self.definitions = delegate, definitions
        self.settings, self.catalog, self.burn = settings, catalog, burn
        self.resolvers = {}

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    async def resolve(self, thread_id):
        definition = self.definitions.get(thread_id)
        if definition is None:
            return await self.delegate.resolve(thread_id)
        if thread_id not in self.resolvers:
            self.resolvers[thread_id] = ModelPolicyResolver(
                policy=definition.model_policy,
                static_model=self.settings.chat_model,
                choices=self.settings.model_choices,
                static_context_tokens=self.settings.model_context_tokens,
                catalog=self.catalog,
                burn=self.burn,
            )
        return await self.resolvers[thread_id].resolve(thread_id)


class WorkflowSave(BaseModel):
    definition: WorkflowDefinition
    expected_revision: int = 0
    enabled: bool = True
    grants_confirmed: bool = False


class RequestInput(BaseModel):
    key: UUID
    text: str = Field(min_length=1)

    @field_validator("text")
    @classmethod
    def nonblank(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("Enter request text.")
        return text


class JobScheduler:
    def __init__(self, *, spine, settings, loop, definitions, toolset_for, journal=None):
        self.spine, self.settings, self.loop = spine, settings, loop
        self.journal = journal
        self.definitions, self.toolset_for = definitions, toolset_for
        self.tasks: dict[str, asyncio.Task] = {}
        self.active: dict[str, dict] = {}
        home = getattr(settings, "osimos_home", None) or osimos_home()
        self.home = Path(home).resolve()
        scope = [getattr(settings, key, "") for key in ("spine_url", "principal_id", "machine_id")]
        self.results = home / "job-results" / hashlib.sha256(json.dumps(scope).encode()).hexdigest()
        self.check_errors: dict[str, str] = {}
        self.error: str | None = None
        self._task: asyncio.Task | None = None

    def start(self):
        self._task = asyncio.create_task(self._watch(), name="workflow-scheduler")

    def holds_run(self, run_id: str) -> bool:
        return run_id in self.tasks or (self.results / f"{run_id}.json").is_file()

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        for task in list(self.tasks.values()):
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)

    async def snapshot(self):
        pending = self._results("json")
        settled = self._results("settled")
        try:
            snapshot = await self.spine.jobs(self.settings.machine_id)
        except SpineClientError:
            if not pending and not settled:
                raise
            snapshot = {
                "jobs": [],
                "runs": [],
                "pending_results": [r for r in pending.values() if r],
                "palace_unavailable": True,
            }
        jobs = {job["job_id"]: job for job in snapshot["jobs"]}
        runs = {run["run_id"]: run for run in snapshot["runs"]}
        snapshot["result_notices"] = []
        for run_id, result in (pending | settled).items():
            run = runs.get(run_id, {})
            if result is None:
                notice = f"Run {run_id}: its saved verdict cannot be read. Check its journal."
                job_id = run.get("job_id")
            elif run_id in settled:
                job_id = result["job_id"]
                notice = (
                    f"{result['name']} recorded {result['state']}: {result['verdict']} "
                    f"{result['resolution']}"
                )
            else:
                continue
            if job_id in jobs:
                jobs[job_id].setdefault("result_notices", []).append(notice)
            else:
                snapshot["result_notices"].append(notice)
        for job_id, job in jobs.items():
            job["check_error"] = self.check_errors.get(job_id)
        for run in snapshot["runs"]:
            if run["state"] == "running" and (result := pending.get(run["run_id"])):
                run.update(state="awaiting acknowledgement", verdict=result["verdict"])
                if run.get("request") and result.get("needs_person"):
                    run["request"]["needs_person"] = True
            elif run["run_id"] in self.active:
                run.update(self.active[run["run_id"]])
        snapshot["scheduler_error"] = self.error
        return snapshot

    def _results(self, suffix):
        records = {}
        fields = ("job_id", "name", "state", "verdict")
        if suffix == "settled":
            fields += ("resolution",)
        for path in self.results.glob(f"*.{suffix}"):
            try:
                value = json.loads(path.read_text())
                valid = isinstance(value, dict) and all(
                    isinstance(value.get(k), str) for k in fields
                )
                if valid and value["state"] in ("completed", "failed", "cancelled", "interrupted"):
                    records[path.stem] = value
                else:
                    records[path.stem] = None
            except FileNotFoundError:
                continue
            except (OSError, ValueError, RecursionError):
                records[path.stem] = None
        return records

    async def cursor(self, definition):
        if definition.trigger == "file":
            path = Path(definition.trigger_path).expanduser()
            root = Path(definition.folder).resolve()
            if not root.is_dir():
                raise ValueError("Workflow folder is missing. Restore it to resume checks.")
            path = (path if path.is_absolute() else root / path).resolve()
            if not path.is_relative_to(root):
                raise ValueError("The watched file must be inside the workflow folder.")
            return (
                hashlib.sha256(await asyncio.to_thread(path.read_bytes)).hexdigest()
                if path.is_file()
                else "missing"
            )
        if definition.trigger == "queue":
            queue = await self.spine.approval_queue(self.settings.principal_id)
            return max((card.item_uid for card in queue.cards), default="")
        if definition.trigger == "palace":
            graph = await self.spine.memory_graph(
                MemoryGraphQuery(principal_id=self.settings.principal_id, memory_ids=None)
            )
            revisions = sorted(
                (str(node["memory"]["memory_id"]), node["memory"]["revision"])
                for node in graph.nodes
            )
            return hashlib.sha256(json.dumps(revisions).encode()).hexdigest()
        return None

    async def save(self, job_id, body):
        definition = body.definition
        definition.check_request_scope()
        root = Path(definition.folder).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Choose an existing workflow folder.")
        parse_model_policy(definition.model_policy)
        definition = definition.model_copy(update={"folder": str(root)})
        replaced = None
        if body.expected_revision:
            jobs = (await self.spine.jobs(self.settings.machine_id))["jobs"]
            replaced = next(
                (
                    WorkflowDefinition.model_validate(job["definition"])
                    for job in jobs
                    if (job["job_id"], job["revision"]) == (job_id, body.expected_revision)
                ),
                None,
            )
        # A-084: a record stays only with the folder save read it from.
        kept = replaced.bundle if replaced and replaced.folder == definition.folder else None
        if definition.bundle is not None and definition.bundle != kept:
            raise ValueError("A recipe never carries `bundle`; save its folder to record it.")
        added = [
            wall
            for wall in definition.allow
            if not replaced or replaced.request_timeout_seconds or wall not in replaced.allow
        ]
        if (
            definition.request_timeout_seconds
            and not body.grants_confirmed
            and definition != replaced
        ):
            raise ValueError(
                "Confirm the planning skill, text-only workers, budget and deadline at save."
            )
        if added and not body.grants_confirmed:
            # ADR-015 / A-084: a declared grant escalates only once the owner confirms it.
            raise ValueError(
                f"This workflow asks to cross {', '.join(added)} unattended. "
                "Confirm it once with `osimos jobs save`."
            )
        if (
            definition.bundle is None
            and (root / "workflow.json").is_file()
            and bundle_definition(root) == definition
        ):
            # A-084: the folder's own recipe is a bundle; its digest, tools and key names ride it.
            definition = definition.model_copy(
                update={"bundle": await asyncio.to_thread(bundle_record, root)}
            )
        return await self.spine.job_write(
            "PUT",
            f"v1/jobs/{job_id}",
            {
                "machine_id": self.settings.machine_id,
                "definition": definition.model_dump(mode="json"),
                "expected_revision": body.expected_revision,
                "enabled": body.enabled,
                "trigger_cursor": await self.cursor(definition),
            },
        )

    async def launch(self, job, *, manual=False, cursor=None, request=None):
        if (
            not request
            and manual
            and any(r and r["job_id"] == job["job_id"] for r in self._results("json").values())
        ):
            raise SpineClientError("The last run finished. Waiting for the Palace to confirm.")
        definition = WorkflowDefinition.model_validate(job["definition"])
        run_id, thread_id = generate_ulid(), str(uuid4())
        scheduled = job.get("next_run_at")
        if scheduled:
            scheduled = datetime.fromisoformat(scheduled).isoformat()
        key = scheduled if not manual and definition.cron else run_id
        run = await self.spine.job_write(
            "POST",
            f"v1/jobs/{job['job_id']}/runs",
            {
                "machine_id": self.settings.machine_id,
                "run_id": run_id,
                "thread_id": thread_id,
                "trigger_key": str(request.key) if request else key,
                **({"request_text": request.text} if request else {}),
                "expected_revision": job["revision"],
                "trigger_cursor": cursor,
                "manual": manual,
            },
        )
        if run["run_id"] != run_id:
            return run
        self.definitions[thread_id] = definition
        task = asyncio.create_task(self._execute(run, definition), name=f"job-{run_id}")
        self.tasks[run_id] = task
        task.add_done_callback(lambda _task: self.tasks.pop(run_id, None))
        return run

    async def _watch(self):
        recovered = False
        while True:
            try:
                pending = self._results("json")
                executing = set(self.tasks)
                snapshot = await self.spine.jobs(self.settings.machine_id)
                runs = {run["run_id"]: run for run in snapshot["runs"]}
                for run_id, result in pending.items():
                    if result is None or run_id in executing:
                        continue
                    run = runs.get(run_id)
                    if run is not None and run["state"] == "running":
                        await self._deliver(run_id, result)
                    else:
                        if not run or (
                            run["state"],
                            run["verdict"],
                            bool((run.get("request") or {}).get("needs_person")),
                        ) != (
                            result["state"],
                            result["verdict"],
                            bool(result.get("needs_person")),
                        ):
                            result["resolution"] = (
                                f"The Palace kept {run['state']}: {run['verdict']}"
                                if run
                                else "The Palace has no record of this run."
                            )
                            _atomic_write_config(
                                self.results / f"{run_id}.settled", json.dumps(result)
                            )
                        if run and result.get("swarm_thread"):
                            self._settle_request(run_id, {**result, "state": run["state"]})
                        (self.results / f"{run_id}.json").unlink(missing_ok=True)
                if not recovered:
                    # Another job can finish while the Palace snapshot or a retry is in flight.
                    pending_at_recovery = self._results("json")
                    for run in snapshot["runs"]:
                        self.definitions[run["thread_id"]] = WorkflowDefinition.model_validate(
                            run["definition"]
                        )
                        if (
                            run["state"] == "running"
                            and run["run_id"] not in self.tasks
                            and run["run_id"] not in executing
                            and run["run_id"] not in pending
                            and run["run_id"] not in pending_at_recovery
                        ):
                            await self._finish(
                                run["run_id"],
                                "interrupted",
                                "Daemon stopped during this run; "
                                "inspect its journal before rerunning.",
                            )
                    recovered = True
                running = {run["job_id"] for run in snapshot["runs"] if run["state"] == "running"}
                errors = {}
                for job in snapshot["jobs"]:
                    if not job["enabled"] or job["job_id"] in running:
                        continue
                    try:
                        await self._check(job)
                    except ValueError as exc:
                        errors[job["job_id"]] = str(exc)
                    except SpineClientError:
                        errors[job["job_id"]] = (
                            "The Palace could not check or start this workflow. Retrying."
                        )
                    except (OSError, RuntimeError):
                        errors[job["job_id"]] = (
                            "Cannot read the trigger. Check the watched path and permissions."
                        )
                self.check_errors = errors
                self.error = None
            except (SpineClientError, OSError, ValueError) as exc:
                self.error = f"Jobs unavailable: {exc}"
            await asyncio.sleep(5)

    async def _check(self, job):
        definition = WorkflowDefinition.model_validate(job["definition"])
        cursor = await self.cursor(definition)
        due = job["next_run_at"] and datetime.fromisoformat(job["next_run_at"]) <= datetime.now(UTC)
        changed = cursor is not None and cursor != job["trigger_cursor"]
        if definition.trigger == "queue":
            changed = cursor > (job["trigger_cursor"] or "")
        if due or changed:
            await self.launch(job, cursor=cursor)

    async def _deliver(self, run_id, result):
        try:
            await self._finish(
                run_id, result["state"], result["verdict"], result.get("needs_person", False)
            )
        except SpineClientError:
            return
        if result.get("swarm_thread"):
            self._settle_request(run_id, result)
        (self.results / f"{run_id}.json").unlink(missing_ok=True)

    def _settle_request(self, run_id, result):
        from harness.swarm_trace import settle

        try:
            settle(self.journal, result["swarm_thread"], run_id, result["state"])
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            DamagedConversation,
            TranscriptJournalUnavailable,
        ):
            # A-121: a damaged trace belongs to the journal reader. Jobs still delivers.
            return

    async def _finish(self, run_id, state, verdict, needs_person=False):
        await self.spine.job_write(
            "POST",
            f"v1/job-runs/{run_id}/finish",
            {
                "machine_id": self.settings.machine_id,
                "state": state,
                "verdict": verdict,
                **({"needs_person": True} if needs_person else {}),
            },
        )

    def _execute(self, run, definition):
        # Start the allowance at claim, before the coroutine waits to be scheduled.
        return self._execute_claimed(run, definition, asyncio.get_running_loop().time())

    @with_home_prompts(lambda scheduler: scheduler.home)
    async def _execute_claimed(self, run, definition, claimed_at):
        run_id, thread_id = run["run_id"], run["thread_id"]
        done = asyncio.get_running_loop().create_future()
        loop_run_id = None

        async def observe(envelope):
            payload = envelope.model_dump(mode="json")["payload"]
            if envelope.type == MessageType.RUN_DONE and not done.done():
                done.set_result(payload)
            if envelope.type == MessageType.RUN_DELTA:
                event = payload.get("event", {})
                if event.get("event_kind") == "boundary_card":
                    self.active[run_id] = {"state": "waiting", "verdict": event.get("reason")}

        state, verdict = "failed", "Workflow did not complete."
        crossings = sealed = None
        swarm = (
            SwarmRequest(
                run,
                self.journal,
                home=self.home,
                max_pieces=definition.max_pieces,
                max_attempts=definition.max_attempts,
            )
            if run.get("request")
            else None
        )
        try:
            if swarm:
                swarm.edge(run_id, "request", "start")
                definition.check_request_scope()
            if definition.bundle and not swarm:
                sealed = SealedTools.seal(
                    Path(definition.folder), definition.bundle, definition.name, home=self.home
                )
            if not swarm:
                await self.loop.request_snapshot(
                    thread_id, observe, workspace_root=definition.folder
                )
            if not swarm and (definition.allow or sealed):
                # A-084: the walls the owner declared at save, and the bundle's tools, for this run.
                crossings = self.toolset_for(thread_id).crossings
                crossings.thread.update(definition.allow)
                crossings.tools = sealed
            prompt = definition.prompt + wording("workflow.exit") + definition.exit_condition
            expires_at = None
            if swarm:
                prompt = wording(
                    "workflow.swarm",
                    workflow=definition.prompt,
                    request=run["request"]["input"],
                )
                deadline = datetime.fromisoformat(run["request"]["deadline"])
                received = datetime.fromisoformat(run["request"]["received"])
                expires_at = claimed_at + (deadline - received).total_seconds()
                if asyncio.get_running_loop().time() >= expires_at:
                    raise TimeoutError
            async with asyncio.timeout_at(expires_at):
                if swarm:
                    await self.loop.request_snapshot(
                        thread_id, observe, workspace_root=definition.folder
                    )
                loop_run_id = await self.loop.submit(
                    thread_id=thread_id,
                    prompt_id=generate_ulid(),
                    prompt=prompt,
                    sink=observe,
                    **({"swarm": swarm} if swarm else {}),
                )
                result = await asyncio.shield(done)
            if swarm and result["stop_reason"] == "end_turn" and swarm.answer:
                state, verdict = "failed" if swarm.needs_person else "completed", swarm.answer
            elif not swarm and result["stop_reason"] == "end_turn":
                marker = f"OSIMOS_JOB_CHECK_{run_id}"
                await self.toolset_for(thread_id).move(Path(definition.folder))
                checked = await self.toolset_for(thread_id).execute(
                    "bash",
                    {
                        "command": f"({definition.exit_condition}) && printf '\\n{marker}\\n'",
                    },
                )
                passed = checked.success and checked.content.strip().endswith(marker)
                state = "completed" if passed else "failed"
                verdict = (
                    "Exit check passed." if passed else f"Exit check failed: {checked.content}"
                )
            else:
                state = "cancelled" if result["stop_reason"] == "cancelled" else "failed"
                reason = result.get("error_message")
                verdict = f"Run ended: {result['stop_reason']}." + (f" {reason}" if reason else "")
        except TimeoutError:
            if loop_run_id is not None:
                await self.loop.cancel(thread_id=thread_id, run_id=loop_run_id)
                await done
            verdict = "The request reached its deadline."
        except asyncio.CancelledError:
            if loop_run_id is not None:
                await self.loop.cancel(thread_id=thread_id, run_id=loop_run_id)
                if swarm:
                    await done
            state, verdict = "cancelled", "Stopped explicitly or during daemon shutdown."
        except Exception as exc:
            verdict = f"Workflow failed: {exc}"
        finally:
            if swarm and swarm.spend_stop and state != "cancelled":
                state, verdict = "failed", swarm.partial_answer(swarm.spend_stop)
            elif swarm and state == "failed" and not swarm.needs_person:
                verdict = swarm.partial_answer(verdict)
            result = {
                "job_id": run["job_id"],
                "name": definition.name,
                "state": state,
                "verdict": verdict,
                **({"swarm_thread": thread_id} if swarm else {}),
                **({"needs_person": True} if swarm and swarm.needs_person else {}),
            }
            if crossings is not None:
                crossings.thread.difference_update(definition.allow)
                crossings.tools = None
            if sealed is not None:
                sealed.close()
            try:
                _atomic_write_config(self.results / f"{run_id}.json", json.dumps(result))
            finally:
                self.active.pop(run_id, None)
                await self.loop.detach(observe)
                await self._deliver(run_id, result)

    def mount(self, app: FastAPI):
        from harness.targets import mount_targets

        mount_targets(app)

        @app.get("/v1/jobs")
        async def read_jobs():
            try:
                return await self.snapshot()
            except SpineClientError as exc:
                raise HTTPException(503, "Jobs need an updated, reachable Palace.") from exc

        @app.put("/v1/jobs/{job_id}")
        async def save_job(job_id: str, body: WorkflowSave):
            try:
                return await self.save(job_id, body)
            except (ValueError, OSError, SpineClientError, OnboardingError) as exc:
                raise HTTPException(409, str(exc)) from exc

        @app.post("/v1/jobs")
        async def create_job(body: WorkflowSave):
            return await save_job(generate_ulid(), body)

        @app.post("/v1/jobs/{job_id}/run")
        async def run_job(job_id: str, body: RequestInput | None = None):
            try:
                snapshot = await self.snapshot()
                job = next((job for job in snapshot["jobs"] if job["job_id"] == job_id), None)
                if job is None:
                    raise HTTPException(404, "Workflow not found.")
                return await self.launch(job, manual=True, request=body)
            except SpineClientError as exc:
                raise HTTPException(409, str(exc)) from exc

        @app.post("/v1/job-runs/{run_id}/stop")
        async def stop_job(run_id: str):
            task = self.tasks.get(run_id)
            if task is None:
                raise HTTPException(404, "This job is not running here.")
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return {"stopped": True}

        app.router.add_event_handler("startup", self.start)
        app.router.on_shutdown.insert(0, self.stop)
