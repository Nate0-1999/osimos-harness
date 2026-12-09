"""M8WA: exercise the manager tools with a scripted model and real request journal."""

import asyncio
from types import SimpleNamespace

import pytest

from harness import swarm
from harness.transcript import TranscriptJournal


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case, message",
    [
        ("before_skill", "Choose the planning skill"),
        ("second_plan", "save the plan once"),
        ("empty", "between 1 and"),
        ("too_many", "between 1 and"),
        ("cycle", "dependency cycle"),
        ("missing", "must name a saved piece"),
        ("write", "text-only"),
        ("duplicate_id", "distinct piece IDs"),
        ("unreturned", "once with evidence"),
        ("unknown", "once with evidence"),
        ("no_evidence", "once with evidence"),
        ("twice", "once with evidence"),
        ("already_sent", "before dispatching ready work"),
        ("missing_check", "check every return"),
    ],
)
async def test_manager_enforces_the_saved_plan_and_checks(tmp_path, monkeypatch, case, message):
    """A-090 / M8SR: a model cannot dispatch a cycle, judge missing work or change the cut."""
    request = swarm.SwarmRequest(
        {"thread_id": "t", "run_id": "r", "request": {"sender": "local"}},
        TranscriptJournal(tmp_path),
        max_pieces=1 if case == "too_many" else 2,
    )
    pieces = [
        swarm.Piece(id=key, brief=key, private_check="private", waits_on=[], may_write=[])
        for key in ("a", "b")
    ]
    if case == "cycle":
        pieces[0].waits_on, pieces[1].waits_on = ["b"], ["a"]
    if case == "missing":
        pieces[0].waits_on = ["other"]
    if case == "write":
        pieces[0].may_write = ["file"]
    if case == "duplicate_id":
        pieces[1].id = "a"

    class Model:
        def __init__(self, *, tools, **kwargs):
            self.tools = {tool.__name__: tool for tool in tools}

        def output_validator(self, validator):
            self.finish = validator
            return validator

        async def run(self, prompt, **kwargs):
            if case != "before_skill":
                await self.tools["choose_skill"]("enhanced-planning")
            await self.tools["save_plan"]([] if case == "empty" else pieces)
            if case == "second_plan":
                await self.tools["save_plan"](pieces)
            check = self.tools["check_piece"]
            if case == "unreturned":
                await check("a", True, "proof")
            dispatch = self.tools["delegate_task"]
            ctx = SimpleNamespace(run_step=3)
            await dispatch(ctx)
            if case == "already_sent":
                await dispatch(ctx)
            await check(
                "other" if case == "unknown" else "a",
                True,
                "" if case == "no_evidence" else "proof",
            )
            if case == "twice":
                await check("a", True, "repeated")
            self.finish("unchecked answer")

    async def worker(brief, *, worker_id):
        return "returned"

    monkeypatch.setattr(swarm, "Agent", Model)
    with pytest.raises(swarm.ModelRetry, match=message):
        await request.manage("notes", worker)
    assert request.answer is None


@pytest.mark.asyncio
@pytest.mark.parametrize("worker_fails", [False, True])
async def test_native_worker_context_and_sibling_cleanup(tmp_path, worker_fails):
    """A-090: each worker gets its brief; its sibling must stop before the manager ends."""
    import json

    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel
    from test_compaction import _delegate_turn

    from tests.test_agent_runtime import context

    deps = context()
    tid = str(deps.thread_id)
    journal = TranscriptJournal(tmp_path / "journal")
    request = swarm.SwarmRequest(
        {"thread_id": tid, "run_id": "request", "request": {"sender": "owner"}}, journal
    )
    a, b = "rehearsal-public-source", "guide-public-source"
    private = ["manager-only-alpha", "manager-only-beta"]
    pieces = [
        dict(id=id, brief=brief, waits_on=[], may_write=[], private_check=criterion)
        for id, brief, criterion in zip(("a", "b"), (a, b), private, strict=True)
    ]
    started = asyncio.Event()
    stopped = asyncio.Event()
    workers = []

    def tool(name, args, id):
        return ToolCallPart(name, args, tool_call_id=id)

    async def model(messages, info):
        names = {t.name for t in info.function_tools}
        if "choose_skill" not in names:
            assert not names
            history = str(messages)
            assert not any(check in history for check in private)
            assert (a in history) != (b in history)
            workers.append(history)
            if worker_fails:
                if a in history:
                    started.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        stopped.set()
                await started.wait()
                raise ValueError("worker failed")
            return ModelResponse([TextPart("checked worker return")])
        called = {p.tool_name for m in messages for p in m.parts if isinstance(p, ToolReturnPart)}
        if "choose_skill" not in called:
            parts = [tool("choose_skill", {"name": "enhanced-planning"}, "choose")]
        elif "save_plan" not in called:
            parts = [tool("save_plan", dict(plan=pieces), "save")]
        elif "delegate_task" not in called:
            parts = [tool("delegate_task", {}, "dispatch")]
        elif "check_piece" not in called:
            parts = [
                tool(
                    "check_piece",
                    dict(piece_id=id, passed=True, evidence="reviewed"),
                    "check-" + id,
                )
                for id in ("a", "b")
            ]
        else:
            parts = [TextPart("joined answer")]
        return ModelResponse(parts)

    token = swarm.current.set(request)
    try:
        await asyncio.wait_for(
            _delegate_turn(
                tmp_path,
                FunctionModel(function=model),
                deps=deps,
                ends="error" if worker_fails else "end_turn",
            ),
            10,
        )
    finally:
        swarm.current.reset(token)
    assert len(workers) == 2
    rows = [json.loads(line) for line in journal.path_for_thread(tid).read_text().splitlines()]
    edges = [r["edge"] for r in rows if r["record_type"] == "swarm_action"]
    assert [e["seq"] for e in edges] == list(range(1, len(edges) + 1))
    assert edges[-1]["kind"] == "manager" and edges[-1]["phase"] == "end"
    if worker_fails:
        assert stopped.is_set() and request.answer is None
    else:
        histories = [str(r["history"]) for r in rows if r["record_type"] == "worker_return"]
        assert len(histories) == 2
        for history in histories:
            assert not any(check in history for check in private)
            assert (a in history) != (b in history)
