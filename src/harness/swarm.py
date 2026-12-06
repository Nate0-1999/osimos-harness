"""One local Jobs request, managed through the native delegate and thread journal."""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_ai import Agent

from harness.envelope import generate_ulid
from harness.prompt_run import with_home_prompts, wording
from harness.pydantic_ai_adapter import swarm_delegate


class Piece(BaseModel):
    id: str = Field(min_length=1)
    brief: str = Field(min_length=1)
    waits_on: list[str]
    may_write: list[str]
    private_check: str = Field(min_length=1)


@dataclass(frozen=True)
class Lane:
    parent: str
    actor: str
    piece: str | None = None
    attempt: str | None = None


current: ContextVar[SwarmRequest | None] = ContextVar("swarm_request", default=None)
_lane: ContextVar[Lane | None] = ContextVar("swarm_lane", default=None)


class SwarmRequest:
    def __init__(self, run, journal, *, home=None):
        self.home = home
        self.run = run
        self.journal = journal
        self.seq = 0
        self.loop_run_id = generate_ulid()
        self.root = run["run_id"]
        self.answer = None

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

    @with_home_prompts(lambda request: request.home)
    async def manage(self, prompt, delegate, **settings):
        pieces = {}
        returns = {}
        checks = {}
        selected = False
        step = None

        async def choose_skill(name: Literal["enhanced-planning"]) -> str:
            nonlocal selected
            selected = True
            self.point("skill", name)
            return wording("swarm.plan")

        async def save_plan(first: Piece, second: Piece) -> str:
            if (
                not selected
                or pieces
                or first.id == second.id
                or any(p.waits_on or p.may_write for p in (first, second))
            ):
                raise ValueError("This request needs two independent text-only pieces.")
            pieces.update((p.id, p) for p in (first, second))
            self.point("cut", "planned", pieces=[p.model_dump() for p in (first, second)])
            return wording("swarm.dispatch")

        async def dispatch(manager_step: int, piece_id: str) -> str:
            nonlocal step
            if piece_id not in pieces or piece_id in returns or step not in (None, manager_step):
                raise ValueError("Dispatch both distinct pieces together.")
            step = manager_step
            returns[piece_id] = None
            worker = generate_ulid()
            lane = Lane(_lane.get().parent, worker, piece_id, generate_ulid())
            with self.interval("worker_attempt", lane, manager_step=step):
                answer = await delegate(pieces[piece_id].brief, worker_id=worker)
            returns[piece_id] = answer
            return answer

        async def check_piece(piece_id: str, passed: bool, evidence: str) -> str:
            if returns.get(piece_id) is None or piece_id in checks or not evidence.strip():
                raise ValueError("Check each returned piece once with evidence.")
            checks[piece_id] = (passed, evidence)
            lane = Lane(_lane.get().parent, "manager", piece_id)
            self.edge(
                generate_ulid(),
                "check",
                "point",
                "passed" if passed else "failed",
                lane=lane,
                details={"evidence": evidence},
            )
            return "Check saved."

        choose_skill.__doc__ = wording("swarm.choose")
        save_plan.__doc__ = wording("swarm.save")
        check_piece.__doc__ = wording("swarm.check")
        manager = Agent(
            tools=[choose_skill, save_plan, swarm_delegate(dispatch), check_piece],
            instructions=wording("swarm.start"),
        )
        with self.interval("manager", Lane(self.root, "manager")):
            try:
                result = await manager.run(prompt, **settings)
            except Exception:
                # An error in a later model step must not replace a recorded rejection.
                if all(passed for passed, _ in checks.values()):
                    raise
            failures = [
                f"{piece}: {evidence}" for piece, (passed, evidence) in checks.items() if not passed
            ]
            if failures:
                raise ValueError("Failed piece checks: " + "; ".join(failures))
            if len(checks) != 2 or not result.output.strip():
                raise ValueError(
                    "The manager did not accept both returned pieces and assemble an answer."
                )
            self.answer = result.output
            self.point("assembly", "completed")
        return result


@contextmanager
def model_interval():
    request = current.get()
    if request is None:
        yield
    else:
        with request.interval("model", _lane.get() or Lane(request.root, "manager")):
            yield
