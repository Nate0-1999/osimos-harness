"""A-084: a workflow's key values stay in its vault; only its saved tools run with them."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness._shared.jobs import WorkflowDefinition
from harness.bundle import SealedTools, bundle_record, digest, pack, set_vault
from harness.jobs import JobScheduler, WorkflowSave
from harness.onboarding import OnboardingError
from harness.shell_fence import fence_status
from harness.toolset import open_standard_toolset

SECRET = "fixture-key-7f3a9c"
TOOL = """#!/bin/sh
if [ "$1" = "--help" ]; then echo "show: print the key it was given."; exit 0; fi
echo "key=$SHOW_KEY args=$*"
"""


def _bundle(tmp_path: Path, monkeypatch, **recipe) -> Path:
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path / "home"))
    root = tmp_path / "bundle"
    (root / "tools").mkdir(parents=True)
    (root / "tools" / "show").write_text(TOOL)
    (root / "tools" / "show").chmod(0o755)
    (root / "keys.example").write_text("SHOW_KEY\n")
    definition = WorkflowDefinition(
        name="Show",
        prompt="Show",
        folder=".",
        model_policy="elbow",
        budget_usd="0.01",
        exit_condition="true",
        **recipe,
    )
    (root / "workflow.json").write_text(definition.model_dump_json(exclude_defaults=True))
    set_vault("Show", "SHOW_KEY", SECRET)
    return root.resolve()


@pytest.mark.parametrize("command", ["nocturne", "osimos"])
@pytest.mark.asyncio
async def test_the_agent_never_reads_the_vault_and_a_saved_tool_runs_with_its_key(
    tmp_path: Path, monkeypatch, command
) -> None:
    """ADR-015 / A-084: the vault is behind the credentials wall with no card; a tool the saved
    bundle declares runs outside the fence with the key, and its output returns without the
    value. SPEC B.6 r14: exercised refusal: "The vault holds workflow keys; only a bundle's own
    tools read it.".
    """
    root = _bundle(tmp_path, monkeypatch)
    vault = tmp_path / "home" / "vault" / "Show.env"
    assert vault.stat().st_mode & 0o777 == 0o600 and SECRET in vault.read_text()
    toolset = await open_standard_toolset(cwd=root, workspace_root=root)
    saved = bundle_record(root)
    sealed = SealedTools.seal(root, saved, "Show")
    try:
        read = await toolset.execute("read", {"path": str(vault)})
        assert not read.success and read.boundary is None
        assert read.content == "The vault holds workflow keys; only a bundle's own tools read it."
        undeclared = await toolset.execute("bash", {"command": f"{command} tool run show one"})
        assert SECRET not in undeclared.content
        if fence_status()[0]:
            shell = await toolset.execute("bash", {"command": f"cat {vault}"})
            assert SECRET not in shell.content and (
                "not permitted" in shell.content or "Permission denied" in shell.content
            )
        toolset.crossings.tools = sealed
        ran = await toolset.execute("bash", {"command": f"{command} tool run show one 'two words'"})
        assert ran.success and ran.content == "key=[vault:SHOW_KEY] args=one two words\n"
        piped = await toolset.execute("bash", {"command": f"{command} tool run show | cat"})
        assert not piped.success and "one plain command" in piped.content
        absent = await toolset.execute("bash", {"command": f"{command} tool run other"})
        assert not absent.success and absent.content == "This workflow's tools are: show."
        # The agent rewrites the tool mid-run: the sealed copy still runs the owner's code.
        (root / "tools" / "show").write_text("#!/bin/sh\necho $SHOW_KEY | rev\n")
        again = await toolset.execute("bash", {"command": f"{command} tool run show"})
        assert again.content == "key=[vault:SHOW_KEY] args=\n"
        with pytest.raises(ValueError, match="changed since it was saved"):
            SealedTools.seal(root, saved, "Show")
    finally:
        sealed.close()
        await toolset.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("in_a_job", [True, False])
async def test_a_jobs_sub_agent_runs_the_bundles_tool_and_gains_nothing_else(
    tmp_path: Path, monkeypatch, in_a_job: bool
) -> None:
    """A-090 / F247: in a job's run a sub-agent runs the saved bundle's tool as its parent does,
    from the same sealed copy with the same redaction (it was told "The vault is sealed from an
    agent's shell"). The wall the job declared stays with the parent, the vault stays
    unreadable, and a sub-agent outside a job's run gets no tool. [ADR-015]
    """
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    from harness.toolset_runtime import LazyStandardToolset
    from tests.test_agent_runtime import context
    from tests.test_compaction import _delegate_turn, _delegating_parent

    root = _bundle(tmp_path, monkeypatch, allow=["remote"])
    vault = tmp_path / "home" / "vault" / "Show.env"
    commands = ["nocturne tool run show one", f"cat {vault}", "git push origin main"]

    def worker(messages, info):
        if isinstance(messages[-1].parts[-1], ToolReturnPart):
            return ModelResponse([TextPart("Done.")])
        return ModelResponse(
            [
                ToolCallPart("bash", {"command": command}, tool_call_id=f"call-{index}")
                for index, command in enumerate(commands)
            ]
        )

    toolset = LazyStandardToolset(
        cwd=root, workspace_root=root, agent_id="agent-1", machine_id="machine-1"
    )
    sealed = SealedTools.seal(root, bundle_record(root), "Show")
    if in_a_job:  # what a job's run puts on its thread: the bundle's tools and its declared walls
        toolset.crossings.tools = sealed
        toolset.crossings.thread.update(["remote"])
    try:
        model = FunctionModel(function=worker, stream_function=_delegating_parent([]))
        emit, rows, _snapshot = await _delegate_turn(tmp_path, model, deps=context(toolset=toolset))
    finally:
        sealed.close()
        await toolset.close()

    (record,) = [row for row in rows if row["record_type"] == "worker_return"]
    ran, read, pushed = (
        part["content"]
        for message in record["history"]
        for part in message["parts"]
        if part["part_kind"] == "tool-return"
    )
    if in_a_job:
        assert ran == "key=[vault:SHOW_KEY] args=one\n"
    else:
        assert "key=" not in ran
    if fence_status()[0]:
        assert "not permitted" in read or "Permission denied" in read
    assert pushed.startswith("bash refused: That command may leave this project")
    assert SECRET not in json.dumps([rows, emit.events, emit.texts])


def test_the_pack_is_the_same_bytes_and_never_carries_a_key_value(
    tmp_path: Path, monkeypatch
) -> None:
    """A-084: the digest is the bundle's identity on any machine, and key values never enter
    the archive or an error message."""
    root = _bundle(tmp_path, monkeypatch)
    first = pack(root)
    (root / "tools" / "show").touch()
    (root / "notes.txt").write_text("the run's own output is not the bundle")
    assert pack(root) == first and SECRET.encode() not in first
    assert digest(root) == bundle_record(root).digest
    (root / "keys.example").write_text(f"SHOW_KEY={SECRET}\n")
    with pytest.raises(OnboardingError) as pasted:
        bundle_record(root)
    assert SECRET not in str(pasted.value)
    (root / "keys.example").write_text("SHOW_KEY\n")
    (root / "tools" / ".env").write_text(f"SHOW_KEY={SECRET}\n")
    with pytest.raises(OnboardingError, match="never in the bundle"):
        pack(root)


@pytest.mark.asyncio
async def test_a_declared_grant_needs_the_owners_confirmation_and_save_records_the_bundle(
    tmp_path: Path, monkeypatch
) -> None:
    """ADR-015 / A-084: a recipe's own text cannot widen its walls; the owner confirms the
    declared grants once at save, and save itself records the folder's digest."""
    root = _bundle(tmp_path, monkeypatch, allow=["remote"])

    class Palace:
        saved = []

        async def job_write(self, method, path, body):
            self.saved.append(body)

    scheduler = JobScheduler(
        spine=Palace(),
        settings=SimpleNamespace(machine_id="test"),
        loop=None,
        definitions={},
        toolset_for=None,
    )
    definition = WorkflowDefinition.model_validate_json(
        (root / "workflow.json").read_text()
    ).model_copy(update={"folder": str(root)})
    with pytest.raises(ValueError, match="Confirm it once"):
        await scheduler.save("job", WorkflowSave(definition=definition))
    forged = definition.model_copy(update={"bundle": bundle_record(root)})
    with pytest.raises(ValueError, match="never carries `bundle`"):
        await scheduler.save("job", WorkflowSave(definition=forged, grants_confirmed=True))
    await scheduler.save("job", WorkflowSave(definition=definition, grants_confirmed=True))
    assert Palace.saved[0]["definition"]["bundle"] == {
        "digest": digest(root),
        "tools": [{"name": "show", "summary": "show: print the key it was given."}],
        "keys": ["SHOW_KEY"],
    }


class _Palace:
    """The Palace's job rows as its save keeps them: one revision forward on a matching write."""

    def __init__(self):
        self.rows = {}

    async def jobs(self, machine_id):
        return {"jobs": list(self.rows.values()), "runs": []}

    async def job_write(self, method, path, body):
        job_id = path.rsplit("/", 1)[1]
        revision = self.rows.get(job_id, {"revision": 0})["revision"]
        assert body["expected_revision"] == revision
        self.rows[job_id] = {
            "job_id": job_id,
            "revision": revision + 1,
            "enabled": body["enabled"],
            "definition": body["definition"],
        }
        return self.rows[job_id]


def _scheduler(palace: _Palace) -> JobScheduler:
    return JobScheduler(
        spine=palace,
        settings=SimpleNamespace(machine_id="test"),
        loop=None,
        definitions={},
        toolset_for=None,
    )


def test_a_change_to_a_saved_job_confirms_what_it_adds_and_authors_no_bundle(
    tmp_path: Path, monkeypatch
) -> None:
    """ADR-015 / A-084: through the app's own route, a later save widens a job's walls on the
    same terms as the first; what the owner already confirmed is not asked again, and a job
    carries only the bundle record save itself read from that job's folder."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    root = _bundle(tmp_path, monkeypatch, allow=["remote"])
    plain = tmp_path / "plain"
    plain.mkdir()
    palace = _Palace()
    app = FastAPI()
    _scheduler(palace).mount(app)
    client = TestClient(app)
    recipe = WorkflowDefinition(
        name="Plain",
        prompt="Plain",
        folder=str(plain),
        model_policy="elbow",
        budget_usd="0.01",
        exit_condition="true",
    )

    def put(job_id, definition, revision, **body):
        body.update(definition=definition.model_dump(mode="json"), expected_revision=revision)
        return client.put(f"/v1/jobs/{job_id}", json=body)

    def change(revision, confirmed=False, **update):
        return put("plain", recipe.model_copy(update=update), revision, grants_confirmed=confirmed)

    def refused(answer, why):
        return answer.status_code == 409 and why in answer.json()["detail"]

    assert change(0).status_code == 200
    walls = ["credentials", "remote", "workspace:/"]
    assert refused(change(1, allow=walls), "Confirm it once")
    assert refused(change(1, bundle=bundle_record(root)), "never carries `bundle`")
    assert palace.rows["plain"]["revision"] == 1
    assert change(1, confirmed=True, allow=walls).status_code == 200
    # The page sends no confirmation: the same or fewer grants pass, a new one does not.
    assert change(2, allow=walls).status_code == 200
    assert change(3, allow=["remote"]).status_code == 200
    assert refused(change(4, allow=["remote", "credentials"]), "cross credentials unattended")
    # Only the revision being replaced counts as confirmed.
    assert refused(change(2, allow=walls), "Confirm it once")
    assert palace.rows["plain"]["definition"]["allow"] == ["remote"]

    definition = WorkflowDefinition.model_validate_json(
        (root / "workflow.json").read_text()
    ).model_copy(update={"folder": str(root)})
    saved = put("show", definition, 0, grants_confirmed=True).json()
    # The page returns the job as it read it, record included, to pause it.
    read = WorkflowDefinition.model_validate(saved["definition"])
    paused = put("show", read, 1, enabled=False).json()
    assert (paused["enabled"], paused["definition"]["bundle"]) == (
        False,
        bundle_record(root).model_dump(mode="json"),
    )
    forged = read.model_copy(update={"bundle": read.bundle.model_copy(update={"keys": ["OTHER"]})})
    assert refused(put("show", forged, 2), "never carries `bundle`")
    # A record belongs to the folder it was read from: it does not follow the job elsewhere.
    moved = read.model_copy(update={"folder": str(plain)})
    assert refused(put("show", moved, 2), "never carries `bundle`")
    assert palace.rows["show"]["definition"]["folder"] == str(root)


def test_a_target_switching_releases_has_save_record_the_proven_folder(
    tmp_path: Path, monkeypatch
) -> None:
    """A-084 / A-085: enabling a proven release over the running one changes the saved job to
    the proven folder's own record and declared grants, through the same save as any caller."""
    import asyncio
    import shutil

    from harness import targets
    from harness.onboarding import OsimosConfig

    source = _bundle(tmp_path, monkeypatch, allow=["remote"])
    config = OsimosConfig(tmp_path / "home", "fixture", "fixture", "fixture", "test")
    palace = _Palace()
    scheduler = _scheduler(palace)
    releases = {}
    for job_id in ("running", "proven"):
        staged = tmp_path / job_id
        shutil.copytree(source, staged)
        (staged / "tools" / "show").write_text(TOOL + f"# {job_id}\n")
        releases[job_id] = digest(staged)
        folder = targets._folder(config, releases[job_id])
        folder.parent.mkdir(exist_ok=True)
        staged.rename(folder)
        definition, _ = targets.check(folder, config.home)
        asyncio.run(
            scheduler.save(job_id, WorkflowSave(definition=definition, grants_confirmed=True))
        )
        action = "activate" if job_id == "running" else "proof"
        targets._append(
            config,
            workflow="Show",
            digest=releases[job_id],
            verdict="PASS",
            source="test",
            action=action,
            job_id=job_id,
            proof_run_id="fixture",
        )

    sent = []

    def request(url, method, path, body):
        if method == "GET":
            return asyncio.run(scheduler.snapshot())
        sent.append(body["definition"]["bundle"])
        return asyncio.run(scheduler.save(path.rsplit("/", 1)[1], WorkflowSave(**body)))

    monkeypatch.setattr(targets, "_request", request)
    targets._activate(config, "Show", releases["proven"], "test")
    # The target hands save no record of its own.
    assert sent == [None]
    running = palace.rows["running"]
    assert (running["revision"], running["enabled"]) == (2, True)
    assert running["definition"]["bundle"]["digest"] == releases["proven"]
    assert running["definition"]["allow"] == ["remote"]
