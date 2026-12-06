from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from harness import memory_installed, symphony_worker
from harness.pydantic_harness_adapter import PydanticHarnessToolset
from harness.spine_client import InjectPrepareResponse, MemoryAllocation, SpineTransportError
from harness.symphony_context import COMPONENT_REGISTRY, WorkerContext, write_json
from harness.toolset import AgentLocation


async def _run_judge(tmp_path, monkeypatch, respond, *, inspect=True, token=None):
    """Run one performance judge worker against a scripted model that first inspects."""
    inspected = not inspect

    async def inspecting(messages, info):
        nonlocal inspected
        if not inspected:
            inspected = True
            yield {0: DeltaToolCall(name="ls", json_args="{}")}
            return
        async for chunk in respond(messages, info):
            yield chunk

    session = {
        "schema_version": 1,
        "seat": "performance",
        "judge_session_id": "judge-session",
        "charter_sha256": "a" * 64,
        "evidence_sha256": "b" * 64,
        "model_policy": "pinned:openrouter:test/model",
    }
    charter = {
        "seat": "performance",
        "rubric": ["Exact result"],
        "evidence_requirements": ["result.txt"],
        "metrics": ["café checksum = 150"],
    }
    brief = {
        "schema_version": 1,
        "packet_id": "packet",
        "search_child_id": "child",
        "packet_charge_sha256": "c" * 64,
        "child_charge": "Write result.txt",
        "motivation_chain": ["Verify real work"],
        "surfaces": ["."],
        "charter": charter,
        "candidates": [
            {
                "attempt_id": "attempt-1",
                "approach": "direct",
                "artifact_root": str(tmp_path),
                "accepted_commit": "base",
                "status": "completed",
                "smoke": None,
                "distillate": None,
            }
        ],
        "attempt_lineage": [],
    }
    (tmp_path / "JUDGE_SESSION.json").write_text(json.dumps(session))
    (tmp_path / "JUDGE_BRIEF.json").write_text(json.dumps(brief))
    if token is None:
        token = "test" if memory_installed() else ""
    (tmp_path / "env").write_text(f"SPINE_TOKEN='{token}'\nPRINCIPAL_ID=verification-test\n")
    assignment = {
        "stage": "judge",
        "brief": "Judge the result",
        "env_file": str(tmp_path / "env"),
        "model_policy": "pinned:openrouter:test/model",
        "origin_agent": "test/root",
        "thread_id": "12345678-1234-5678-1234-567812345678",
        "project_key": str(tmp_path),
        "run_id": "01M2GX8AQXEFGES6DDHNB3N178",
        "prompt_id": "01M2GX8AQXEFGES6DDHNB3N179",
        "home": str(tmp_path),
        "followups": str(tmp_path / "followups.json"),
        "attempt_id": "judge-performance",
    }
    assignment_path = tmp_path / "assignment.json"
    assignment_path.write_text(json.dumps(assignment))

    router = SimpleNamespace(
        catalog=None,
        model_for=lambda _: FunctionModel(stream_function=inspecting),
        aclose=AsyncMock(),
    )
    monkeypatch.setattr(symphony_worker, "CompletionRouter", lambda _: router)
    resolver = SimpleNamespace(
        resolve=AsyncMock(
            return_value=SimpleNamespace(
                model="test/model",
                context_tokens=10000,
            )
        )
    )
    monkeypatch.setattr(symphony_worker, "ModelPolicyResolver", lambda **_: resolver)
    monkeypatch.setattr(symphony_worker, "model_settings_for", lambda *_: {})
    spine = SimpleNamespace(aclose=AsyncMock(), record_spend_events=AsyncMock())
    connections = []

    def connect(url, secret, **kwargs):
        connections.append(secret)
        return spine

    monkeypatch.setattr(symphony_worker, "SpineClient", connect)
    monkeypatch.chdir(tmp_path)

    await symphony_worker.run(assignment_path)
    assert connections == ([token.strip()] if token.strip() else [])
    return json.loads((tmp_path / "judge-verdict.json").read_text())


@pytest.mark.asyncio
async def test_standalone_judge_with_blank_token_returns_without_memory(tmp_path, monkeypatch):
    """SD-178 / ADR-012 keeps a standalone judge's verdict independent of the Palace."""

    async def respond(messages, info):
        yield _verdict("attempt-1")

    result = await _run_judge(tmp_path, monkeypatch, respond, token="   ")
    assert result["outcome"] == "pass"


@pytest.mark.asyncio
async def test_judge_retries_missing_metrics_and_writes_the_panel_return(tmp_path, monkeypatch):
    """M3SY / ADR-012: a real worker uses the panel contract before publishing PASS."""
    from harness.agent_prompts import PROMPTS, HomePrompts

    guidance = "Read the dates in the signed work."
    prompt = PROMPTS["judge.signed"]
    HomePrompts(tmp_path).save(prompt, guidance, prompt.digest)
    calls = []

    async def respond(messages, info):
        calls.append(messages)
        verdict = {
            "outcome": "pass",
            "selected_attempt_id": "attempt-1",
            "rationale": "Read and checked the exact file",
            "evidence_refs": ["result.txt"],
            "feedback": [],
            "metrics": []
            if len(calls) == 1
            else [
                {
                    "observed": "checksum returned 150",
                    "passed": True,
                    "evidence_ref": "result.txt",
                }
            ],
        }
        yield json.dumps(verdict)

    result = await _run_judge(tmp_path, monkeypatch, respond)

    assert len(calls) == 2
    assert all(
        any(
            guidance in str(part.content)
            for msg in messages
            for part in msg.parts
            if getattr(part, "part_kind", None) == "user-prompt"
        )
        for messages in calls
    )
    assert result["outcome"] == "pass"
    assert result["metrics"][0]["metric"] == "café checksum = 150"
    assert result["charter_sha256"] == "a" * 64
    assert json.loads((tmp_path / "result.json").read_text()) == result


@pytest.mark.asyncio
async def test_pytest_cache_warnings_do_not_stop_a_worker(tmp_path, monkeypatch):
    """F176: tool output is not a workspace-denial signal; pytest may warn and pass."""
    tested = AsyncMock(
        return_value="PytestCacheWarning: .pytest_cache: Operation not permitted\n19 passed"
    )
    monkeypatch.setattr(PydanticHarnessToolset, "_bash", tested)

    async def respond(messages, info):
        if tested.call_count == 2:
            yield _verdict("attempt-1")
            return
        yield {
            0: DeltaToolCall(
                name="bash",
                json_args=json.dumps({"command": "python -m pytest tests/test_cli.py -q"}),
            )
        }

    result = await _run_judge(tmp_path, monkeypatch, respond)

    assert tested.call_count == 2
    assert result["outcome"] == "pass"
    assert not (tmp_path / "blocked.json").exists()


def _verdict(selected, feedback=()):
    return json.dumps(
        {
            "outcome": "pass",
            "selected_attempt_id": selected,
            "rationale": "Read and checked the exact file",
            "evidence_refs": ["result.txt"],
            "feedback": list(feedback),
            "metrics": [{"observed": "150", "passed": True, "evidence_ref": "result.txt"}],
        }
    )


def test_product_capture_uses_step_title_without_moving_named_branch(tmp_path):
    """F154 / M3SF2: a worker's own commit cannot rename the step or move the reviewer's branch."""

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "-q", "-b", "worker")
    git("config", "user.name", "test")
    git("config", "user.email", "test@test")
    git("commit", "--allow-empty", "-qm", "base")
    base = git("rev-parse", "HEAD")
    assert symphony_worker._capture_product(tmp_path, base, "Read only") == base
    (tmp_path / "result.txt").write_text("result")
    git("add", "result.txt")
    git("commit", "-qm", "worker chose another title")
    worker = git("rev-parse", "HEAD")

    result = symphony_worker._capture_product(tmp_path, base, "The signed step title")

    assert git("log", "-1", "--format=%s", result) == "The signed step title"
    assert git("rev-parse", f"{result}^") == base
    assert git("rev-parse", "HEAD") == worker
    assert git("diff", worker, result) == ""


@pytest.mark.asyncio
async def test_judge_pass_may_carry_advisory_notes(tmp_path, monkeypatch):
    """F137 / M3SF / M3EX-07: a PASS with notes is a PASS, not a validation failure."""
    calls = []

    async def respond(messages, info):
        calls.append(messages)
        note = {"problem": "Wording", "desired_observation": "Tighter", "evidence_refs": ["x"]}
        yield _verdict("attempt-1", [note])

    result = await _run_judge(tmp_path, monkeypatch, respond)

    assert len(calls) == 1
    assert result["outcome"] == "pass"
    assert result["feedback"][0]["problem"] == "Wording"


@pytest.mark.asyncio
async def test_judge_that_cannot_return_writes_a_failed_verdict_with_its_reason(
    tmp_path, monkeypatch
):
    """F137 / M3SF / M3EX-07: an invented attempt is refused by the schema; retries end in FAIL."""
    calls = []

    async def respond(messages, info):
        calls.append(messages)
        yield _verdict("round-1-attempt-9")

    result = await _run_judge(tmp_path, monkeypatch, respond)

    assert len(calls) == 8
    assert (tmp_path / "judge-retry.json").is_file()
    assert result["outcome"] == "fail"
    assert result["selected_attempt_id"] is None
    assert "The judge returned no valid verdict" in result["rationale"]
    assert result["metrics"][0]["passed"] is False
    assert result["feedback"][0]["evidence_refs"] == [str(tmp_path / "messages.json")]


@pytest.mark.asyncio
async def test_a_judge_retries_an_unusable_return_then_inspects_and_passes(tmp_path, monkeypatch):
    """PLAN M4SY / F176: an unusable judge return gets one fresh inspection attempt."""
    calls = 0

    async def respond(messages, info):
        nonlocal calls
        calls += 1
        if calls <= 4:
            yield _verdict("unknown-attempt")
        elif calls == 5:
            yield {0: DeltaToolCall(name="ls", json_args="{}")}
        else:
            yield _verdict("attempt-1")

    result = await _run_judge(tmp_path, monkeypatch, respond)
    assert result["outcome"] == "pass"
    assert calls == 6
    assert (tmp_path / "judge-retry.json").is_file()


@pytest.mark.asyncio
@pytest.mark.parametrize("response_lost", [False, True])
async def test_worker_context_injects_without_a_gate_and_reacts_to_selection(
    tmp_path, response_lost
):
    """A-059 / FL-096/097: leaf startup carries real memory selection and tree context."""
    prepared = InjectPrepareResponse(
        injection_id="12345678-1234-5678-1234-567812345678",
        snapshot_ts=datetime.now(UTC),
        scorer_version="test",
        injected=[],
        near_misses=[],
        final_block="<memories>UTF-8 checksum</memories>",
        memory_allocation=MemoryAllocation(
            memory_context_share=0.05,
            share_tokens=500,
            regular_tokens=4,
            pinned_tokens=0,
            total_tokens=4,
            pinned_overflow_tokens=0,
        ),
    )
    spine = SimpleNamespace(
        prepare_injection=AsyncMock(
            side_effect=[SpineTransportError(), prepared, prepared],
            __name__="prepare_injection",
        ),
        restore_injection=AsyncMock(
            return_value=SimpleNamespace(prepared=prepared) if response_lost else None
        ),
    )
    location = AgentLocation("worker", "machine", "session", tmp_path, tmp_path, False)
    context = SimpleNamespace(
        spine=spine,
        agent_id="worker",
        machine_id="machine",
        principal_id="verification",
        project_key=str(tmp_path),
        toolset=SimpleNamespace(location=lambda: location),
    )
    assignment = dict(
        stage="completion",
        brief="Implement checksum",
        prompt_id="worker-id",
        attempt_id="attempt",
        followups=str(tmp_path / "followups.json"),
    )
    worker = WorkerContext(
        assignment=assignment,
        output=tmp_path,
        context=context,
        resolution=SimpleNamespace(context_tokens=10000, model="test"),
    )
    rendered = await worker.render([])
    assert COMPONENT_REGISTRY in rendered and "UTF-8 checksum" in rendered
    assert spine.prepare_injection.call_args.args[0].mode == "gate"
    await worker.render([])
    assert spine.prepare_injection.call_count == (1 if response_lost else 2)
    spine.restore_injection.assert_awaited_once()
    assert (tmp_path / "palace-retry.json").is_file()
    removed = "22345678-1234-5678-1234-567812345678"
    write_json(tmp_path / "memory-selection.json", {"removed": [removed], "added": []})
    await worker.render([])
    assert str(spine.prepare_injection.call_args.args[0].excluded_memory_ids[0]) == removed
    assignment["stage"] = "judge"
    judge = WorkerContext(
        assignment=assignment, output=tmp_path, context=context, resolution=worker.resolution
    )
    assert "UTF-8 checksum" not in await judge.render([])
    assert spine.prepare_injection.call_count == (2 if response_lost else 3)


@pytest.mark.asyncio
async def test_completion_artifacts_are_relative_to_the_worktree(tmp_path, monkeypatch):
    """F137 / M3SF: an attempt citing its own files by absolute path is not refused after the work,
    and only the signed walls, not the chat's per-run caps, bound the worker."""
    attempt = tmp_path / "attempt"
    attempt.mkdir()
    subprocess.run(["git", "init", "-q", str(attempt)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(attempt),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "--allow-empty",
            "-qm",
            "base",
        ],
        check=True,
    )
    (attempt / "README.md").write_text("done\n")
    out = tmp_path / "out"
    out.mkdir()
    # The chat's per-run caps must not stop a worker below the signed walls.
    (out / "env").write_text(
        ("" if memory_installed() else "OSIMOS_PALACE_MODE=standalone\n")
        + "SPINE_TOKEN='test'\nPRINCIPAL_ID='verification-test'\nRUN_TOTAL_TOKENS_LIMIT='1'\n"
    )
    assignment = {
        "stage": "completion",
        "brief": "Write README.md",
        "env_file": str(out / "env"),
        "model_policy": "pinned:openrouter:test/model",
        "origin_agent": "test/root.1",
        "thread_id": "12345678-1234-5678-1234-567812345678",
        "project_key": str(attempt),
        "run_id": "01M2GX8AQXEFGES6DDHNB3N178",
        "prompt_id": "01M2GX8AQXEFGES6DDHNB3N179",
        "home": str(tmp_path),
        "followups": str(out / "followups.json"),
        "attempt_id": "round-1-attempt-1",
    }
    (out / "assignment.json").write_text(json.dumps(assignment))

    from harness.agent_prompts import PROMPTS, HomePrompts

    prompt = PROMPTS["symphony.complete"]
    guidance = "Include the observed file date."
    HomePrompts(tmp_path).save(prompt, guidance, prompt.digest)
    requests = []

    async def respond(messages, info):
        requests.append(
            [
                part.content
                for message in messages
                for part in message.parts
                if getattr(part, "part_kind", None) == "user-prompt"
            ]
        )
        yield json.dumps(
            {
                "completed": True,
                "claims": ["README.md written"],
                "evidence_refs": [f"{attempt}/README.md", "README.md (line 1)", "/elsewhere/n.txt"],
                "uncertainties": [],
                **({"memories": []} if memory_installed() else {}),
            }
        )

    router = SimpleNamespace(
        catalog=None, model_for=lambda _: FunctionModel(stream_function=respond), aclose=AsyncMock()
    )
    monkeypatch.setattr(symphony_worker, "CompletionRouter", lambda _: router)
    resolution = SimpleNamespace(model="test/model", context_tokens=10000)
    resolver = SimpleNamespace(resolve=AsyncMock(return_value=resolution))
    monkeypatch.setattr(symphony_worker, "ModelPolicyResolver", lambda **_: resolver)
    monkeypatch.setattr(symphony_worker, "model_settings_for", lambda *_: {})
    prepared = InjectPrepareResponse(
        injection_id="12345678-1234-5678-1234-567812345678",
        snapshot_ts=datetime.now(UTC),
        scorer_version="test",
        injected=[],
        near_misses=[],
        final_block="",
        memory_allocation=MemoryAllocation(
            memory_context_share=0.05,
            share_tokens=500,
            regular_tokens=0,
            pinned_tokens=0,
            total_tokens=0,
            pinned_overflow_tokens=0,
        ),
    )
    spine = SimpleNamespace(
        aclose=AsyncMock(),
        record_spend_events=AsyncMock(),
        prepare_injection=AsyncMock(return_value=prepared),
    )
    monkeypatch.setattr(symphony_worker, "SpineClient", lambda *_, **__: spine)
    monkeypatch.chdir(attempt)

    await symphony_worker.run(out / "assignment.json")

    assert requests and all(any(guidance in part for part in parts) for parts in requests)
    result = json.loads((out / "result.json").read_text())
    assert result["artifacts"] == ["README.md", "README.md (line 1)"]
    assert result["evidence_refs"][2] == "/elsewhere/n.txt"


@pytest.mark.asyncio
async def test_a_judge_that_never_looks_returns_a_failed_verdict(tmp_path, monkeypatch):
    """F137 / M3SF: a verdict with no inspection is sent back, then recorded as a FAIL with why."""
    calls = []

    async def respond(messages, info):
        calls.append(messages)
        yield _verdict("attempt-1")

    result = await _run_judge(tmp_path, monkeypatch, respond, inspect=False)

    assert len(calls) == 8
    assert result["outcome"] == "fail"
    assert "without inspecting any candidate" in result["rationale"]


@pytest.mark.asyncio
async def test_a_judge_answer_wrapped_in_prose_gets_more_than_one_retry(tmp_path, monkeypatch):
    """F137 / M3SF: minimax wrapped finished answers in prose twice; a third clean one counts."""
    calls = []

    async def respond(messages, info):
        calls.append(messages)
        prefix = (
            "Evidence still holds. Re-emitting the result object:\n\n" if len(calls) < 3 else ""
        )
        yield prefix + _verdict("attempt-1")

    result = await _run_judge(tmp_path, monkeypatch, respond)

    assert len(calls) == 3
    assert result["outcome"] == "pass"
