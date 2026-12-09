"""One local Jobs request, managed through the native delegate and thread journal."""

from __future__ import annotations

import asyncio
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent, ModelRetry

from harness._shared.jobs import DEFAULT_MAX_ATTEMPTS, DEFAULT_MAX_PIECES
from harness.envelope import generate_ulid
from harness.prompt_run import with_home_prompts, wording
from harness.pydantic_ai_adapter import swarm_delegate


class Piece(BaseModel):
    id: str = Field(min_length=1)
    brief: str = Field(min_length=1)
    waits_on: list[str]
    may_write: list[str]
    private_check: str = Field(min_length=1)


@dataclass
class Work:
    plan: Piece
    worker: str = field(default_factory=generate_ulid)
    tries: int = 0
    attempt: str | None = None
    output: str | None = None
    passed: bool | None = None
    evidence: str = ""


@dataclass(frozen=True)
class Lane:
    parent: str
    actor: str
    piece: str | None = None
    attempt: str | None = None


current: ContextVar[SwarmRequest | None] = ContextVar("swarm_request", default=None)
_lane: ContextVar[Lane | None] = ContextVar("swarm_lane", default=None)


class SwarmRequest:
    def __init__(
        self,
        run,
        journal,
        *,
        home=None,
        max_pieces=DEFAULT_MAX_PIECES,
        max_attempts=DEFAULT_MAX_ATTEMPTS,
    ):
        self.home = home
        self.run = run
        self.journal = journal
        self.seq = 0
        self.loop_run_id = generate_ulid()
        self.root = run["run_id"]
        self.answer = None
        self.max_pieces = max_pieces
        self.max_attempts = max_attempts
        self.pieces: dict[str, Work] = {}
        self.needs_person = False
        self.spend_stop: str | None = None

    def edge(self, action_id, kind, phase, outcome=None, *, details=None, lane=None):
        lane = lane or _lane.get()
        self.seq += 1
        self.journal.append_swarm(
            self.run["thread_id"],
            {
                "seq": self.seq,
                "request_id": self.root,
                "user_key": self.run["request"]["sender"],
                "target": "local",
                "action_id": action_id,
                "parent_id": lane.parent if lane else None,
                "actor_id": lane.actor if lane else "manager",
                "kind": kind,
                "piece_id": lane.piece if lane else None,
                "attempt_id": lane.attempt if lane else None,
                "job_run_id": self.root,
                "loop_run_id": self.loop_run_id,
                "source_ref": f"{self.run['thread_id']}#swarm-{self.seq}",
                "phase": phase,
                "at_us": time.time_ns() // 1000,
                "outcome": outcome,
            },
            details or {},
        )

    def point(self, kind, outcome, **details):
        lane = _lane.get() or Lane(self.root, "manager")
        self.edge(generate_ulid(), kind, "point", outcome, details=details, lane=lane)

    @contextmanager
    def interval(self, kind, lane, *, action_id=None, **details):
        key = action_id or generate_ulid()
        self.edge(key, kind, "start", lane=lane, details=details)
        token = _lane.set(Lane(key, lane.actor, lane.piece, lane.attempt))
        try:
            yield
        except BaseException:
            self.edge(key, kind, "end", "failed", lane=lane)
            raise
        else:
            self.edge(key, kind, "end", "completed", lane=lane)
        finally:
            _lane.reset(token)

    def ready(self):
        return [
            work
            for work in self.pieces.values()
            if work.passed is not True
            and work.tries < self.max_attempts
            and (work.tries == 0 or work.passed is False)
            and all(self.pieces[key].passed is True for key in work.plan.waits_on)
        ]

    def partial_answer(self, reason=None):
        lines = []
        for key, work in self.pieces.items():
            if work.passed:
                lines.append(f"{key}: {work.output}")
                continue
            waiting = [p for p in work.plan.waits_on if self.pieces[p].passed is not True]
            if work.passed is False:
                defect = work.evidence
            elif waiting:
                defect = f"No accepted output from {', '.join(waiting)}."
            else:
                defect = "The piece did not pass a check."
            lines.append(f"{' '.join(key.split())}: {' '.join(defect.split())}")
        self.needs_person = True
        if reason:
            lines.append(reason)
        return "\n".join(lines)

    @with_home_prompts(lambda request: request.home)
    async def manage(self, prompt, delegate, **settings):
        selected = False
        dispatching = False

        async def choose_skill(name: Literal["enhanced-planning"]) -> str:
            nonlocal selected
            selected = True
            self.point("skill", name)
            return (
                f"{wording('swarm.plan')}\nPiece limit: {self.max_pieces}. "
                f"Tries per piece: {self.max_attempts}."
            )

        async def save_plan(plan: list[Piece]) -> str:
            if not selected or self.pieces:
                raise ModelRetry("Choose the planning skill first and save the plan once.")
            if not 1 <= len(plan) <= self.max_pieces:
                raise ModelRetry(f"Save between 1 and {self.max_pieces} pieces.")
            graph = {p.id: p.waits_on for p in plan}
            if len(graph) != len(plan) or any(p.may_write for p in plan):
                raise ModelRetry("Use distinct piece IDs and text-only briefs.")
            if any(key not in graph for p in plan for key in p.waits_on):
                raise ModelRetry("Every dependency must name a saved piece.")
            try:
                TopologicalSorter(graph).prepare()
            except CycleError as exc:
                raise ModelRetry("The pieces contain a dependency cycle.") from exc
            self.pieces = {p.id: Work(p) for p in plan}
            self.point("cut", "planned", pieces=[p.model_dump() for p in plan])
            return wording("swarm.dispatch")

        async def run_piece(work, manager_step):
            piece = work.plan
            brief = piece.brief
            for key in piece.waits_on:
                brief += f"\n\nAccepted output from {key}:\n{self.pieces[key].output}"
            if work.tries:
                brief += (
                    f"\n\nYour previous return:\n{work.output}\n\nObserved defect:\n{work.evidence}"
                )
            work.tries += 1
            work.attempt = generate_ulid()
            work.passed = work.output = None
            lane = Lane(_lane.get().parent, work.worker, piece.id, work.attempt)
            with self.interval("worker_attempt", lane, manager_step=manager_step):
                work.output = await delegate(brief, worker_id=work.worker)
            return work.output

        async def dispatch(manager_step):
            nonlocal dispatching
            ready = self.ready()
            if (
                dispatching
                or not ready
                or any(w.tries and w.passed is None for w in self.pieces.values())
            ):
                raise ModelRetry("Check every returned piece before dispatching ready work.")
            dispatching = True
            tasks = [asyncio.create_task(run_piece(w, manager_step)) for w in ready]
            try:
                outputs = await asyncio.gather(*tasks)
            finally:
                if not self.spend_stop:
                    for task in tasks:
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                dispatching = False
            return dict(zip((w.plan.id for w in ready), outputs, strict=True))

        async def check_piece(piece_id: str, passed: bool, evidence: str) -> str:
            w = self.pieces.get(piece_id)
            if (
                dispatching
                or w is None
                or w.output is None
                or w.passed is not None
                or not evidence.strip()
            ):
                raise ModelRetry("Check each returned piece once with evidence.")
            w.passed = passed
            w.evidence = evidence.strip()
            self.edge(
                generate_ulid(),
                "check",
                "point",
                "passed" if passed else "failed",
                lane=Lane(_lane.get().parent, "manager", piece_id, w.attempt),
                details={"evidence": w.evidence},
            )
            return "Check saved."

        choose_skill.__doc__ = wording("swarm.choose")
        save_plan.__doc__ = wording("swarm.save")
        check_piece.__doc__ = wording("swarm.check")
        manager = Agent(
            tools=[choose_skill, save_plan, swarm_delegate(dispatch), check_piece],
            instructions=wording("swarm.start"),
        )

        @manager.output_validator
        def finish(answer: str) -> str:
            if (
                not self.pieces
                or self.ready()
                or any(w.tries and w.passed is None for w in self.pieces.values())
            ):
                raise ModelRetry("Save the plan, dispatch ready pieces and check every return.")
            if not all(w.passed for w in self.pieces.values()):
                return self.partial_answer()
            if not answer.strip():
                raise ModelRetry("Assemble the accepted outputs into an answer.")
            return answer

        with self.interval("manager", Lane(self.root, "manager")):
            result = await manager.run(prompt, **settings)
            self.answer = result.output
            self.point("assembly", "partial" if self.needs_person else "completed")
        return result


@contextmanager
def model_interval():
    request = current.get()
    if request is None:
        yield
    else:
        with request.interval("model", _lane.get() or Lane(request.root, "manager")):
            yield
