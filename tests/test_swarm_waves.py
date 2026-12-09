import asyncio
import json

import pytest
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from harness.swarm import SwarmRequest
from harness.transcript import TranscriptJournal


@pytest.mark.asyncio
@pytest.mark.parametrize("repair", [True, False])
async def test_checked_output_releases_dependents_and_defects_return_to_the_worker(
    tmp_path, repair
):
    """A-090 / SD-155: a rejected return must not lose siblings or release a dependent."""
    request = SwarmRequest(
        {"thread_id": "t", "run_id": "r", "request": {"sender": "local"}},
        TranscriptJournal(tmp_path),
    )
    staged = ["apple", "pear", "plum", "juice"]
    pieces = [
        dict(id=name, brief=name, private_check="manager only", waits_on=waits, may_write=[])
        for name, waits in zip(staged, [[], [], [], ["apple"]], strict=True)
    ]
    sends = []
    wave = asyncio.Event()

    async def worker(brief, *, worker_id):
        sends.append((worker_id, brief))
        if len(sends) == 3:
            wave.set()
        await asyncio.wait_for(wave.wait(), 2)
        if brief == "apple":
            return "unripe"
        return "ripe " + brief.splitlines()[0]

    def call(tool, **args):
        return ToolCallPart(tool, args)

    def check(name, passed=True, evidence="matches the brief"):
        return call("check_piece", piece_id=name, passed=passed, evidence=evidence)

    steps = iter(
        [
            [call("choose_skill", name="enhanced-planning")],
            [call("save_plan", plan=pieces)],
            [call("delegate_task")],
            [check("apple", False, "fruit is unripe"), check("pear"), check("plum")],
            [call("delegate_task")],
            [check("apple", repair, "checked ripeness again")],
            *([[call("delegate_task")], [check("juice")]] if repair else []),
            [TextPart("assembled")],
        ]
    )

    def model(messages, info):
        return ModelResponse(next(steps))

    await request.manage("fruit", worker, model=FunctionModel(model))
    assert len(sends) == 4 + int(repair)
    assert sends[3][0] == sends[0][0]
    assert "fruit is unripe" in sends[3][1] and "unripe" in sends[3][1]
    assert all("manager only" not in brief for _, brief in sends)
    edges = [
        json.loads(line)["edge"]
        for line in request.journal.path_for_thread("t").read_text().splitlines()
    ]
    starts = [e for e in edges if e["kind"] == "worker_attempt" and e["phase"] == "start"]
    assert len({e["attempt_id"] for e in starts}) == len(sends)
    if repair:
        assert "ripe apple" in sends[-1][1]
        accepted = next(e for e in edges if e["piece_id"] == "apple" and e["outcome"] == "passed")
        assert accepted["seq"] < starts[-1]["seq"] and request.answer == "assembled"
    else:
        assert (
            request.needs_person and "ripe pear" in request.answer and "ripe plum" in request.answer
        )
        assert "apple: checked ripeness again" in request.answer
        assert "juice:" in request.answer
