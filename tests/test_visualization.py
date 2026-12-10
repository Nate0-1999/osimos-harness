from pathlib import Path

import pytest
from fastapi import HTTPException

from harness.visualization import VisualizationHistory, directory_tree, observe_worker


def test_tree_preserves_empty_hidden_and_untracked_entries_without_following_links(tmp_path):
    """FL-126 / ADR-018: chamber truth includes empty folders and every file, not Git alone."""
    (tmp_path / "empty").mkdir()
    (tmp_path / ".hidden").write_text("private content must never enter the feed")
    (tmp_path / "link").symlink_to(tmp_path, target_is_directory=True)
    tree = directory_tree(tmp_path)
    assert {row["path"]: row["kind"] for row in tree["nodes"]} == {
        ".": "directory",
        ".hidden": "file",
        "empty": "directory",
        "link": "link",
    }
    assert "private content" not in str(tree)
    assert not tree["errors"]


def test_trees_rewalk_only_within_the_walk_budget(tmp_path, monkeypatch):
    """P2.1 / M3HW / FL-166: walking every tree every 2 s held a core; a known tree waits its
    budget, a new root is walked at once, and a root that left is forgotten."""
    from harness import visualization

    clock = {"now": 100.0}
    walks = []

    def walk(root):
        walks.append(root.name)
        clock["now"] += 0.1  # each walk costs 0.1 s
        return {"root": str(root), "nodes": [], "errors": []}

    monkeypatch.setattr(visualization.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(visualization, "directory_tree", walk)
    one, two = str(tmp_path / "one"), str(tmp_path / "two")
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    cache: dict = {}
    visualization._project_trees({one}, cache)
    clock["now"] += 2
    visualization._project_trees({one, two}, cache)
    assert walks == ["one", "two"]
    clock["now"] += 0.1 / visualization._WALK_SHARE - 0.1
    assert [tree["root"] for tree in visualization._project_trees({one}, cache)] == [one]
    assert walks == ["one", "two"] and set(cache["trees"]) == {one}
    clock["now"] += 0.2
    visualization._project_trees({one}, cache)
    assert walks == ["one", "two", "one"]
    (tmp_path / "two").rmdir()  # a removed worktree is no longer a project
    assert visualization._project_trees({one, two}, cache) == [cache["trees"][one]]


def test_recorded_history_survives_restart_and_replays_deletion_exactly(tmp_path):
    """ADR-018 / FL-134: past observations are immutable, never reconstructed from today's tree."""
    root = tmp_path / "work"
    root.mkdir()
    file = root / "one.txt"
    file.write_text("one")
    path = tmp_path / "history.sqlite3"
    history = VisualizationHistory(path)
    first = {"agents": [], "projects": [directory_tree(root)]}
    history.append(first, "2026-09-16T01:00:00+00:00")
    history.append(first, "2026-09-16T01:00:01+00:00")
    file.unlink()
    history.append({"agents": [], "projects": [directory_tree(root)]}, "2026-09-16T01:00:02+00:00")
    history = VisualizationHistory(path)
    past = history.read("2026-09-16T01:00:00+00:00")
    assert past["projects"] == first["projects"]
    assert past == history.read("2026-09-16T01:00:00+00:00")
    assert len(history.read()["projects"][0]["nodes"]) == 1
    assert len(past["timeline"]) == 2
    with pytest.raises(HTTPException, match="No recorded"):
        history.read("2026-09-15T00:00:00+00:00")


def test_trees_are_stored_once_then_as_changes_and_replay_exactly(tmp_path):
    """P2.1 / M3HW / FL-134: each changed sample stored whole trees (1 GB in a day); a tree is now
    written once, then as its changed entries, and every past state still replays exactly."""
    import json
    import sqlite3
    import zlib

    root = tmp_path / "work"
    root.mkdir()
    for index in range(20):
        (root / f"f{index}.txt").write_text("x")
    path = tmp_path / "history.sqlite3"
    history = VisualizationHistory(path)
    trees = []
    for second, change in enumerate(
        (lambda: None, lambda: (root / "f1.txt").write_text("longer"), (root / "f2.txt").unlink)
    ):
        change()
        trees.append(directory_tree(root))
        agent = {"id": "a", "location": str(root), "cost_usd": None, "state": "running"}
        history.append(
            {"agents": [agent], "projects": [trees[-1]]}, f"2026-09-30T00:00:0{second}+00:00"
        )
    history.append(
        {"agents": [{**agent, "state": "stopped"}], "projects": [trees[-1]]},
        "2026-09-30T00:00:03+00:00",
    )
    restarted = VisualizationHistory(path)
    for second, tree in enumerate([*trees, trees[-1]]):
        assert restarted.read(f"2026-09-30T00:00:0{second}+00:00")["projects"] == [tree]
    assert restarted.read()["projects"] == [trees[-1]]
    with sqlite3.connect(path) as db:
        stored = db.execute("SELECT base IS NULL, payload FROM tree ORDER BY depth").fetchall()
    assert [keyframe for keyframe, _payload in stored] == [1, 0, 0]
    changed, removed = (json.loads(zlib.decompress(payload)) for _, payload in stored[1:])
    assert "f1.txt" in [node["path"] for node in changed["set"]] and not changed["drop"]
    assert removed["drop"] == ["f2.txt"] and len(removed["set"]) <= 1  # the folder's own size


def test_retention_drops_old_rows_keeps_needed_trees_and_reads_the_old_format(tmp_path):
    """P2.1 / M3HW: the store is bounded by a retention window; a tree a kept row builds on
    survives, and rows written before M3HW (whole trees, no trail) are read until they age out."""
    import json
    import sqlite3
    import zlib
    from datetime import timedelta

    root = tmp_path / "work"
    root.mkdir()
    for index in range(20):
        (root / f"f{index}.txt").write_text("x")
    path = tmp_path / "history.sqlite3"
    old_tree = directory_tree(root)
    legacy = {"agents": [{"id": "a", "location": "/x", "cost_usd": None, "state": "stopped"}]}
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE observation "
            "(ts TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL)"
        )
        for ts in ("2026-09-28T00:00:00+00:00", "2026-09-29T23:00:00+00:00"):
            payload = zlib.compress(json.dumps({**legacy, "projects": [old_tree]}).encode())
            db.execute("INSERT INTO observation VALUES (?, ?, ?)", (ts, ts, payload))
    history = VisualizationHistory(path, retention=timedelta(hours=24))
    assert history.read()["projects"] == [old_tree]
    assert history.read()["trails"]["a"][0]["state"] == "stopped"
    running = {"id": "a", "location": "/x", "cost_usd": None, "state": "running"}
    first = directory_tree(root)
    history.append({"agents": [running], "projects": [first]}, "2026-09-30T00:00:00+00:00")
    assert history.read()["timeline"] == ["2026-09-29T23:00:00+00:00", "2026-09-30T00:00:00+00:00"]
    (root / "f1.txt").write_text("longer")
    second = directory_tree(root)
    history.append({"agents": [running], "projects": [second]}, "2026-10-01T01:00:00+00:00")
    assert history.read()["timeline"] == ["2026-10-01T01:00:00+00:00"]
    assert history.read()["projects"] == [second]
    assert VisualizationHistory(path).read("2026-10-01T01:00:00+00:00")["projects"] == [second]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM tree").fetchone() == (2,)  # the base stays
        assert db.execute("PRAGMA auto_vacuum").fetchone() == (2,)


def test_worker_observation_uses_actual_location_without_assignment_secrets(tmp_path):
    """ADR-018 / FL-126/129: ants follow real feet; feeds never serialize private assignments."""
    from types import SimpleNamespace

    assignment = {
        "origin_agent": "run/root.1",
        "thread_id": "thread",
        "project_key": "/work",
        "stage": "completion",
        "env_file": "secret",
        "brief": "private prompt",
    }
    observe_worker(
        tmp_path,
        assignment,
        SimpleNamespace(cwd=Path("/work/src"), workspace_root=Path("/work")),
        "running",
    )
    value = (tmp_path / "visualization.json").read_text()
    assert "/work/src" in value
    assert "private prompt" not in value and "secret" not in value


def test_worker_observation_preserves_start_and_does_not_block_work_on_io_failure(tmp_path):
    """ADR-018 / FL-129: a moving ant keeps its birth time; telemetry is not authority."""
    import json
    from types import SimpleNamespace

    assignment = {
        "origin_agent": "worker",
        "thread_id": "thread",
        "project_key": "/work",
        "stage": "completion",
    }
    location = SimpleNamespace(cwd=Path("/work"), workspace_root=Path("/work"))
    observe_worker(tmp_path, assignment, location, "running")
    path = tmp_path / "visualization.json"
    first = json.loads(path.read_text())
    observe_worker(tmp_path, assignment, location, "running")
    assert json.loads(path.read_text()) == first
    location.cwd = Path("/work/src")
    observe_worker(tmp_path, assignment, location, "stopped")
    assert json.loads(path.read_text())["started_at"] == first["started_at"]
    observe_worker(tmp_path / "missing", assignment, location, "running")


def test_file_capillaries_project_successful_paths_without_contents_or_directory_guesses(tmp_path):
    """ADR-018 / PLAN M3VL: capillaries are evidenced file touches, never directory guesses."""
    import json
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from harness.visualization import _journal_file_touch

    files, pending = {}, {}
    call = {"tool_name": "read", "tool_call_id": "read-1", "args": '{"path":"one.txt"}'}
    _journal_file_touch(
        {"event_kind": "function_tool_call", "part": call}, "/work/src", "1", pending, files
    )
    result = {**call, "part_kind": "tool-return", "content": "read refused: File not found"}
    _journal_file_touch(
        {"event_kind": "function_tool_result", "part": result}, "/elsewhere", "2", pending, files
    )
    assert files == {}
    _journal_file_touch(
        {"event_kind": "function_tool_call", "part": call}, "/work/src", "3", pending, files
    )
    result["content"] = "Private file contents must never enter the feed"
    _journal_file_touch(
        {"event_kind": "function_tool_result", "part": result}, "/elsewhere", "4", pending, files
    )
    assert files == {"/work/src/one.txt": "4"}

    touched = tmp_path / "one.txt"
    touched.write_text("Private contents")
    presence = [
        SimpleNamespace(event="read", path=path, ts=datetime(2026, 9, 16, tzinfo=UTC))
        for path in (touched, tmp_path)
    ]
    observe_worker(
        tmp_path,
        {"origin_agent": "child", "thread_id": "parent", "stage": "completion"},
        SimpleNamespace(cwd=tmp_path, workspace_root=tmp_path),
        "running",
        presence,
    )
    value = json.loads((tmp_path / "visualization.json").read_text())
    assert value["touched_files"] == [{"path": str(touched), "ts": "2026-09-16T00:00:00+00:00"}]
    assert "Private contents" not in json.dumps(value)
    observe_worker(
        tmp_path,
        {"origin_agent": "child", "thread_id": "parent", "stage": "completion"},
        SimpleNamespace(cwd=tmp_path, workspace_root=tmp_path),
        "stopped",
    )
    assert (
        json.loads((tmp_path / "visualization.json").read_text())["touched_files"]
        == value["touched_files"]
    )


def test_root_branches_project_turn_and_tool_call_times_without_content(tmp_path):
    """ADR-018 / F115 (M3VL send-back 1): roots branch at each turn and tool call, no content."""
    import json
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart

    from harness.visualization import work_observation

    first, second = datetime(2026, 9, 24, 1, tzinfo=UTC), datetime(2026, 9, 24, 2, tzinfo=UTC)
    messages = [
        ModelRequest.user_text_prompt("PRIVATE-BRIEF"),
        ModelResponse(parts=[ToolCallPart("read", {"path": "SECRET-FILE"})], timestamp=first),
        ModelResponse(parts=[TextPart("PRIVATE-ANSWER")], timestamp=second),
    ]
    output = tmp_path / "symphonies" / "run" / "worker"
    output.mkdir(parents=True)
    location = SimpleNamespace(cwd=tmp_path, workspace_root=tmp_path)
    assignment = {"origin_agent": "run/root.1", "thread_id": "thread", "stage": "completion"}
    observe_worker(output, assignment, location, "running", (), messages)
    worker = json.loads((output / "visualization.json").read_text())
    assert worker["turns"] == [first.isoformat(), second.isoformat()]
    assert worker["tool_calls"] == [first.isoformat()]

    rows = [
        {"captured_at": "t1", "event": {"type": "run.started"}},
        {
            "captured_at": "t2",
            "event": {
                "type": "run.delta",
                "payload": {
                    "event": {
                        "event_kind": "function_tool_call",
                        "part": {"tool_name": "bash", "args": {"command": "PRIVATE-COMMAND"}},
                    }
                },
            },
        },
        {"captured_at": "t3", "event": {"type": "run.done"}},
    ]
    transcript = tmp_path / "thread.jsonl"
    transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
    entry = SimpleNamespace(
        thread_id="thread",
        workspace_root=str(tmp_path),
        current_location=None,
        proposed_response=None,
        archived=False,
        title="Thread",
        created_at="t0",
        updated_at="t3",
    )
    journal = SimpleNamespace(catalog=lambda: [entry], path_for_thread=lambda _id: transcript)
    observed = work_observation(journal, tmp_path, tmp_path)["agents"]
    agents = {agent["id"]: agent for agent in observed}
    assert agents["thread"]["turns"] == ["t1"] and agents["thread"]["tool_calls"] == ["t2"]
    assert agents["run/root.1"]["tool_calls"] == [first.isoformat()]
    feed = json.dumps(agents)
    assert "PRIVATE" not in feed and "SECRET" not in feed


def test_samples_read_only_what_the_journal_appended(tmp_path):
    """M3EX-37 / P2.1: the 2 s sampler re-parsed every journal file each time and held gigabytes;
    unchanged files are not read again and a growing file is read from where it stopped."""
    import json

    from harness.transcript import TranscriptJournal
    from harness.visualization import work_observation

    journal = TranscriptJournal(tmp_path / "transcripts")
    thread_id = "00000000-0000-0000-0000-000000003701"
    journal.append_thread_context(
        thread_id, str(tmp_path), workspace_root=str(tmp_path), current_location=str(tmp_path)
    )
    journal.append_message(
        thread_id,
        {
            "message_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "run_id": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
            "role": "user",
            "content": "first",
            "state": "complete",
        },
        parent_id=None,
    )
    reads = []
    original = journal._read_file_rows
    journal._read_file_rows = lambda filename: reads.append(filename) or original(filename)
    folds: dict = {}
    first = work_observation(journal, tmp_path, tmp_path, folds)["agents"][0]
    assert first["state"] == "stopped" and len(reads) == 1
    offset = folds[thread_id]["offset"]
    work_observation(journal, tmp_path, tmp_path, folds)
    assert len(reads) == 1 and folds[thread_id]["offset"] == offset
    journal._append(
        thread_id,
        {"version": 1, "record_type": "event", "event": {"type": "run.started", "payload": {}}},
    )
    grown = work_observation(journal, tmp_path, tmp_path, folds)["agents"][0]
    assert grown["state"] == "running" and len(grown["turns"]) == 1 and len(reads) == 2
    assert folds[thread_id]["offset"] == journal.path_for_thread(thread_id).stat().st_size
    assert json.dumps(grown) == json.dumps(
        work_observation(journal, tmp_path, tmp_path)["agents"][0]
    )


def test_live_history_reads_fold_only_new_rows(tmp_path):
    """M3EX-37 / P2.1: a live poll decompressed every recorded observation; it now folds new rows
    and returns what a full read returns."""
    path = tmp_path / "history.sqlite3"
    history = VisualizationHistory(path)
    for index, state in enumerate(("running", "running", "stopped")):
        history.append(
            {
                "agents": [{"id": "a", "location": "/x", "cost_usd": index, "state": state}],
                "projects": [],
                "errors": [],
            },
            f"2026-09-28T00:00:0{index}+00:00",
        )
        live = history.read()
        assert live == {**VisualizationHistory(path).read(), "live": True}
    assert live["timeline"] == [f"2026-09-28T00:00:0{index}+00:00" for index in range(3)]
    assert [point["state"] for point in live["trails"]["a"]] == ["running", "running", "stopped"]
    live["errors"].append("caller note")
    assert history.read()["errors"] == []


def test_a_held_tree_is_not_sent_again(tmp_path):
    """P2.1 / M3HW / FL-166: every module re-parsed the whole tree on every 2.5 s poll; a client
    that names a tree's digest receives no nodes for it, and everything else is unchanged."""
    import time
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from harness.visualization import mount_visualization_routes

    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "one.txt").write_text("one")

    async def nothing():
        return None

    app = FastAPI()
    mount_visualization_routes(
        app,
        home=tmp_path / "home",
        journal=SimpleNamespace(catalog=lambda: []),
        root=tmp_path / "work",
        graph_reader=nothing,
        curator_reader=nothing,
        spend_reader=nothing,
        progress_reader=lambda after: nothing(),
    )
    with TestClient(app) as client:
        deadline = time.monotonic() + 10
        while (response := client.get("/v1/visualization")).status_code == 404:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        full = response.json()
        (project,) = full["projects"]
        assert [node["path"] for node in project["nodes"]] == [".", "one.txt"]
        held = client.get("/v1/visualization", params={"known": project["digest"]}).json()
    assert held["projects"] == [{**project, "nodes": None}]
    assert {**held, "projects": None, "observed_at": None} == {
        **full,
        "projects": None,
        "observed_at": None,
    }


@pytest.fixture
def stage(tmp_path, monkeypatch):
    """A-068 / SD-157: explicit recorder ticks bracket demand, Palace reset and idle history."""
    import asyncio
    from queue import Queue
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from harness import visualization

    state = SimpleNamespace(clock=0, receipt_revision=0)
    calls = []
    ticks = Queue()
    events = [{"event_id": i, "run_uid": "first"} for i in range(1, 201)]

    async def sleep(_):
        gate = asyncio.Event()
        ticks.put(gate)
        await gate.wait()

    async def read(feed, after=None):
        calls.append((feed, after))
        if feed == "progress":
            rows = [row for row in events if row["event_id"] > after]
            data = {"events": rows, "cursor": rows[-1]["event_id"] if rows else after}
        else:
            data = {"threads": []} if feed == "spend" else {"nodes": [feed]}
        return SimpleNamespace(model_dump=lambda mode: data)

    monkeypatch.setattr(
        visualization, "asyncio", SimpleNamespace(**{**vars(asyncio), "sleep": sleep})
    )
    monkeypatch.setattr(visualization, "time", SimpleNamespace(monotonic=lambda: state.clock))
    app = FastAPI()
    visualization.mount_visualization_routes(
        app,
        home=tmp_path,
        journal=SimpleNamespace(catalog=lambda: []),
        root=tmp_path,
        graph_reader=lambda: read("graph"),
        curator_reader=lambda: read("activity"),
        progress_reader=lambda after: read("progress", after),
        spend_reader=lambda: read("spend"),
        spend_revision=lambda: state.receipt_revision,
    )
    with TestClient(app) as client:
        gate = ticks.get(timeout=5)

        def tick():
            nonlocal gate
            client.portal.call(gate.set)
            gate = ticks.get(timeout=5)  # the requested observation has finished appending

        def view(module=None, **params):
            if module is not None:
                params["module"] = module
            return client.get("/v1/visualization", params=params)

        state.tick, state.view, state.calls, state.events = tick, view, calls, events
        yield state


def test_unknown_module_cannot_start_palace_reads(stage):
    """A-068: misspelled Stage modules cannot wake all Palace feeds."""
    assert stage.view("typo").status_code == 422
    stage.tick()
    assert not stage.calls
    assert stage.view().is_success  # existing unqualified callers retain the full view
    stage.tick()
    assert {field for field, _ in stage.calls} == {"spend", "graph", "activity", "progress"}


def test_stage_demand_controls_palace_reads_and_advances_the_progress_cursor(stage):
    """A-068: live module, clock and local receipt determine which feeds may be read."""
    for module in ["farm", "roots"]:
        assert stage.view(module).is_success
    stage.tick()
    assert stage.calls == [("spend", None)]
    stage.view("palace_nebula")
    stage.tick()
    before = stage.view("palace_nebula").json()
    assert before["palace"] == {"nodes": ["graph"]} and before["curation"] == {
        "nodes": ["activity"]
    }
    assert stage.calls[1:] == [("graph", None), ("activity", None), ("progress", 0)]
    stage.clock = 5
    stage.events.append({"event_id": 201, "run_uid": "first"})
    stage.view("palace_nebula")
    stage.tick()
    assert stage.view("palace_nebula").json()["progress"]["events"] == stage.events[-64:]
    assert stage.calls[-1] == ("progress", 199)
    assert stage.view(as_of=before["as_of"]).json()["progress"] == before["progress"]
    stage.clock = 15
    stage.view("roots", selected_memory=True)
    stage.tick()
    assert stage.calls[-2:] == [("graph", None), ("spend", None)]
    stage.receipt_revision += 1
    stage.view("farm")
    stage.tick()
    assert stage.calls[-1] == ("spend", None)


@pytest.mark.parametrize("replacement_id", [5, 200, 230])
def test_restored_palace_replaces_held_progress(stage, replacement_id):
    """A-068: lower, reused and higher restored IDs must replace the previous Palace's trail."""
    stage.view("palace_nebula")
    stage.tick()
    stage.events[:] = [{"event_id": replacement_id, "run_uid": "restored"}]
    stage.clock = 5
    stage.view("palace_nebula")
    stage.tick()
    assert stage.view("palace_nebula").json()["progress"] == {
        "events": stage.events,
        "cursor": replacement_id,
    }


def test_empty_restored_palace_restarts_at_zero(stage):
    """A-068: clearing a Palace clears its cursor and lets the first new transition through."""
    stage.view("palace_nebula")
    assert stage.view("palace_nebula").json()["progress"]["cursor"] == 200
    stage.events.clear()
    stage.clock = 5
    stage.view("palace_nebula")
    assert stage.view("palace_nebula").json()["progress"] == {"cursor": 0, "events": []}
    stage.events.append({"event_id": 1, "run_uid": "new"})
    stage.clock = 10
    stage.view("palace_nebula")
    assert stage.view("palace_nebula").json()["progress"] == {"cursor": 1, "events": stage.events}


def test_stage_bounds_its_progress_window(stage):
    """A-068: a long-running Palace cannot grow every later history observation."""
    stage.view("palace_nebula")
    stage.tick()
    assert stage.view("palace_nebula").json()["progress"]["events"] == stage.events[-64:]


def test_unmounted_feeds_expire_from_live_and_recorded_history(stage):
    """A-068: an idle recorder must not date a previous Palace observation as current."""
    stage.view("palace_nebula")
    stage.tick()
    before = stage.view("palace_nebula").json()
    stage.clock = 7200
    count = len(stage.calls)
    stage.tick()
    idle = stage.view("farm").json()
    historic = stage.view(as_of=idle["as_of"]).json()
    for field in ["palace", "curation", "progress"]:
        assert historic.get(field) is None and idle.get(field) is None
    assert stage.calls[count:] == [("spend", None)]
    assert stage.view(as_of=before["as_of"]).json()["progress"] == before["progress"]
    stage.view("palace_nebula")
    stage.tick()
    assert stage.calls[-1] == ("progress", 0)


def test_live_progress_arrives_without_a_recorder_tick(stage):
    """A-068: a committed transition reaches live readers while the history sampler is paused."""
    before = stage.view("palace_nebula").json()
    stage.clock = 5
    stage.events.append({"event_id": 201, "run_uid": "first"})
    stage.view("palace_nebula")
    current = stage.view("palace_nebula").json()
    assert current["as_of"] == before["as_of"]
    assert current["feed_revision"] > before["feed_revision"]
    assert current["progress"]["events"][-1] == stage.events[-1]


def test_history_expires_at_each_feed_deadline(stage):
    """A-068: closed-page history drops progress at ten seconds and other feeds at twenty."""
    stage.view("palace_nebula")
    for clock, progress, graph in [(9, True, True), (10, False, True), (20, False, False)]:
        stage.clock = clock
        stage.tick()
        current = stage.view("farm").json()
        historic = stage.view(as_of=current["as_of"]).json()
        assert bool(historic["progress"]) == progress
        assert bool(historic["palace"]) == bool(historic["curation"]) == graph


def test_a_slow_palace_read_never_holds_the_local_observation(tmp_path):
    """F159 / M3HW (found by M3LV): four Palace reads awaited in a row froze the Farm and Roots for
    90 s on a slow Palace; a read still running leaves the sample on its 2 s cadence, and its
    value arrives with a later sample."""
    import asyncio
    import threading
    import time
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from harness.visualization import mount_visualization_routes

    (tmp_path / "work").mkdir()
    release = threading.Event()

    def value(payload):
        return SimpleNamespace(model_dump=lambda mode: dict(payload))

    async def slow_graph():
        await asyncio.to_thread(release.wait, 30)
        return value({"nodes": ["arrived"]})

    async def curation():
        return value({"admitted_writes": 1})

    async def nothing():
        return None

    app = FastAPI()
    mount_visualization_routes(
        app,
        home=tmp_path / "home",
        journal=SimpleNamespace(catalog=lambda: []),
        root=tmp_path / "work",
        graph_reader=slow_graph,
        curator_reader=curation,
        spend_reader=nothing,
        progress_reader=lambda after: nothing(),
    )
    with TestClient(app) as client:
        started = time.monotonic()
        while (response := client.get("/v1/visualization")).status_code == 404 or response.json()[
            "curation"
        ] is None:
            assert time.monotonic() - started < 5
            time.sleep(0.05)
        first = response.json()
        assert time.monotonic() - started < 4
        assert first["palace"] is None and first["curation"] == {"admitted_writes": 1}
        assert first["errors"] == []
        release.set()
        deadline = time.monotonic() + 10
        while client.get("/v1/visualization").json()["palace"] is None:
            assert time.monotonic() < deadline
            time.sleep(0.1)
        assert client.get("/v1/visualization").json()["palace"] == {"nodes": ["arrived"]}


def test_a_run_profiles_as_its_agents_with_timed_steps(tmp_path):
    """SD-098 / A-093 / ADR-018: a run is its kickoff agent with its sub-agents beneath; a tool
    or skill call is a step as long as it took, calls that overlap stay separate, and where no
    call runs the agent waits on its model. An open end is still running."""
    import json
    from types import SimpleNamespace

    from harness.visualization import agent_profile

    def at(second):
        return f"2026-11-22T09:00:{second:06.3f}+00:00"

    def delta(second, **event):
        payload = {"run_id": "run-1", "kind": "event", "event": event}
        return {"captured_at": at(second), "record_type": "event", "thread_id": "thread",
                "event": {"type": "run.delta", "payload": payload}}  # fmt: skip

    def envelope(second, kind, **payload):
        return {"captured_at": at(second), "record_type": "event", "thread_id": "thread",
                "event": {"type": kind, "payload": {"run_id": "run-1", **payload}}}  # fmt: skip

    def tool(second, kind, call_id, name, args=None):
        part = {"tool_name": name, "tool_call_id": call_id, "args": args}
        return delta(second, event_kind=kind, part=part)

    card = {"memory_id": "m-1", "label": "Tally", "body": "Count lines.", "score": 0.9, "x": 1}
    rows = [
        {
            "captured_at": at(0),
            "record_type": "message",
            "thread_id": "thread",
            "message": {"role": "user", "run_id": "run-1", "content": "Tally the project."},
        },  # fmt: skip
        envelope(0, "run.started", resolved_model="model-a"),
        envelope(0.2, "gate.open", injected=[card], near_misses=[]),
        envelope(1, "gate.dismiss"),
        tool(2, "function_tool_call", "c1", "load_capability", '{"id":"tally-report"}'),
        tool(2.5, "function_tool_result", "c1", "load_capability"),
        tool(4, "function_tool_call", "c2", "ls"),
        tool(4.5, "function_tool_call", "c3", "read"),
        tool(5, "function_tool_result", "c2", "ls"),
        tool(6, "function_tool_result", "c3", "read"),
        tool(7, "function_tool_call", "c4", "delegate_task"),
        delta(
            7.1,
            event_kind="worker_started",
            worker_id="w-1",
            task="Count notes.",
            instructions="Complete only the delegated task.",
            tools=["read", "bash"],
        ),  # fmt: skip
        delta(
            8, event_kind="worker_step", worker_id="w-1", tool="bash", call_id="b1", state="started"
        ),  # fmt: skip
    ]
    transcript = tmp_path / "thread.jsonl"
    transcript.write_text("".join(json.dumps(row) + "\n" for row in rows))
    journal = SimpleNamespace(
        path_for_thread=lambda _id: transcript, require_available=lambda _id: None
    )
    folds: dict = {}

    def spans(agent, start):
        return [
            (step["kind"], step["name"], round(step["start"] - start, 3),
             None if step["end"] is None else round(step["end"] - start, 3))
            for step in agent["steps"]
        ]  # fmt: skip

    live = agent_profile(journal, tmp_path, folds, "thread")
    run = live["run"]
    start = run["start"]
    assert run["end"] is None and live["runs"][0]["task"] == "Tally the project."
    assert run["given"]["memories"] == [
        {"memory_id": "m-1", "label": "Tally", "body": "Count lines.", "score": 0.9}
    ]
    assert spans(run, start) == [
        ("memory", "memory check", 0, 1),
        ("model", "model", 1, 2),
        ("skill", "tally-report", 2, 2.5),
        ("model", "model", 2.5, 4),
        ("tool", "ls", 4, 5),
        ("tool", "read", 4.5, 6),
        ("model", "model", 6, 7),
    ]
    (worker,) = run["children"]
    assert worker["end"] is None and worker["given"] == {
        "task": "Count notes.",
        "instructions": "Complete only the delegated task.",
        "tools": ["read", "bash"],
        "memories": None,
    }
    assert spans(worker, start) == [("model", "model", 7.1, 8), ("tool", "bash", 8, None)]

    more = [
        delta(
            9,
            event_kind="worker_step",
            worker_id="w-1",
            tool="bash",
            call_id="b1",
            state="finished",
        ),  # fmt: skip
        delta(10, event_kind="worker_return", worker_id="w-1"),
        tool(10, "function_tool_result", "c4", "delegate_task"),
        delta(12, kind="text"),
        envelope(12.5, "run.done", stop_reason="end_turn"),
    ]
    with transcript.open("a") as handle:
        handle.writelines(json.dumps(row) + "\n" for row in more)
    finished = agent_profile(journal, tmp_path, folds, "thread")["run"]
    assert finished["end"] - start == 12.5
    assert spans(finished, start)[-1] == ("model", "model", 10, 12)
    assert spans(finished["children"][0], start) == [
        ("model", "model", 7.1, 8),
        ("tool", "bash", 8, 9),
        ("model", "model", 9, 10),
    ]


def test_a_failed_sub_agent_ends_its_bar(tmp_path):
    """SD-098 / A-090 / A-093: a sub-agent that fails announces worker_failed and returns
    nothing, so without this its bar in the profile would run on for ever."""
    import json
    from types import SimpleNamespace

    from harness.visualization import agent_profile

    def row(second, envelope, **payload):
        return {
            "captured_at": f"2026-11-22T09:00:{second:06.3f}+00:00",
            "record_type": "event",
            "thread_id": "thread",
            "event": {"type": envelope, "payload": {"run_id": "run-1", **payload}},
        }

    def delta(second, **event):
        return row(second, "run.delta", kind="event", event=event)

    rows = [
        row(0, "run.started", resolved_model="model-a"),
        delta(1, event_kind="worker_started", worker_id="w-1", task="Count.", tools=[]),
        delta(3, event_kind="worker_failed", worker_id="w-1", reason="The provider refused."),
    ]
    transcript = tmp_path / "thread.jsonl"
    transcript.write_text("".join(json.dumps(item) + "\n" for item in rows))
    journal = SimpleNamespace(
        path_for_thread=lambda _id: transcript, require_available=lambda _id: None
    )

    run = agent_profile(journal, tmp_path, {}, "thread")["run"]
    (worker,) = run["children"]
    assert worker["end"] - run["start"] == 3


def test_profiler_replays_each_turns_delivered_memories(tmp_path):
    """SD-191 / A-036: a new score can change the delivered block without opening a gate."""
    import json
    from types import SimpleNamespace

    from harness.visualization import agent_profile

    path = tmp_path / "thread.jsonl"
    journal = SimpleNamespace(path_for_thread=lambda _: path, require_available=lambda _: None)
    card = {"memory_id": "m", "label": "Coffee", "body": "Light roast."}
    other = {**card, "memory_id": "near"}
    folds = {}

    def append(**row):
        with path.open("a") as handle:
            record = {"thread_id": "thread", "captured_at": "2026-12-10T12:00:00Z", **row}
            handle.write(json.dumps(record) + "\n")

    def event(kind, **payload):
        append(record_type="event", event={"type": kind, "payload": payload})

    def delivered(run_id, ids):
        append(
            record_type="message",
            message={"role": "assistant", "run_id": run_id, "injection_sources": {"batch": ids}},
        )

    def memories(run_id):
        return agent_profile(journal, tmp_path, folds, "thread", run_id)["run"]["given"]["memories"]

    event("run.started", run_id="first")
    delivered("first", [])
    event("run.done", run_id="first")
    event("run.started", run_id="second")
    event(
        "memory.panel.update",
        action="state",
        result="rescored",
        items=[
            {"memory": other, "in_context": False, "score": 0.4},
            {"memory": card, "in_context": True, "score": 0.8},
        ],
    )
    delivered("second", ["m"])
    event("run.done", run_id="second")
    assert memories("second") == [{**card, "score": 0.8}]
    assert memories("first") == []
    event("run.started", run_id="third")
    delivered("third", ["m"])
    assert memories("third") == [{**card, "score": None}]
