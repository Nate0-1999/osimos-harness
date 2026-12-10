"""M3VZ / ADR-018: recorded observations for the three read-only 3D modules."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import zlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from stat import S_ISDIR, S_ISLNK
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from harness import swarm_trace
from harness.spine_client import SpineClientError
from harness.transcript import DamagedConversation

# M3HW: re-walking project trees may use at most this share of one core.
_WALK_SHARE = 0.02
# M3HW: a stored tree is a delta on its root's previous one, with a whole tree after this many.
_TREE_KEYFRAME_AFTER = 64


STAGE_PROGRESS_WINDOW = 64


def directory_tree(root: Path) -> dict:
    """Enumerate every entry, including empty/hidden folders; never follow links.

    M3HW: one lstat per entry through scandir; the pathlib walk took ~1 s per 30,000 entries.
    """
    nodes = []
    errors = []
    pending = [(str(root), ".", None)]
    while pending:
        path, relative, entry = pending.pop()
        try:
            status = os.lstat(path) if entry is None else entry.stat(follow_symlinks=False)
            mode = status.st_mode
            kind = "link" if S_ISLNK(mode) else "directory" if S_ISDIR(mode) else "file"
            nodes.append({"path": relative, "kind": kind, "bytes": status.st_size})
            if kind == "directory":
                prefix = "" if relative == "." else f"{relative}/"
                with os.scandir(path) as entries:
                    pending.extend((item.path, prefix + item.name, item) for item in entries)
        except OSError as exc:
            errors.append({"path": relative, "error": str(exc)})
    tree = {"root": str(root), "nodes": sorted(nodes, key=lambda n: n["path"]), "errors": errors}
    return {**tree, "digest": _tree_digest(tree)}


def _tree_digest(tree: dict) -> str:
    """M3HW: a tree's identity is its content, so one stored copy serves every row that has it."""
    content = json.dumps([tree["nodes"], tree["errors"]], separators=(",", ":")).encode()
    return hashlib.sha256(content).hexdigest()


def _project_trees(roots: set[str], cache: dict) -> list[dict]:
    """M3HW: a tree is walked when its root first appears, then again only within the budget.

    Walking every root on every 2 s sample held a core at ~30% for one 30,000-entry repository
    and at 100% once seven Symphonies' worktrees (290,000 entries) outlasted the interval.
    """
    roots = {root for root in roots if os.path.isdir(root)}  # a removed worktree is no project
    trees = cache.setdefault("trees", {})
    for root in set(trees) - roots:
        del trees[root]
    due = time.monotonic() >= cache.get("next_walk", 0.0)
    spent = 0.0
    for root in sorted(roots):
        if due or root not in trees:
            started = time.monotonic()
            trees[root] = directory_tree(Path(root))
            spent += time.monotonic() - started
    if spent:
        cache["next_walk"] = time.monotonic() + spent / _WALK_SHARE
    return [trees[root] for root in sorted(roots)]


def observe_worker(
    output: Path, assignment: dict, location, state: str, presence=(), messages=()
) -> None:
    """Observe the worker's actual feet, without changing its tools or decisions."""
    path = output / "visualization.json"
    try:
        previous = json.loads(path.read_text()) if path.exists() else {}
    except (OSError, ValueError):
        previous = {}
    files = {item["path"]: item["ts"] for item in previous.get("touched_files", [])}
    for event in presence:
        if event.event in {"read", "write"} and event.path.is_file():
            files.setdefault(str(event.path), event.ts.isoformat())
    # A worker's turns are its model responses; each tool call happens at its response.
    responses = [message for message in messages if message.kind == "response"]
    calls: dict = {}  # SD-098: each tool call with the time it took, for the profiler
    for message in messages:
        for part in message.parts:
            if part.part_kind == "tool-call":
                step = {"tool_name": part.tool_name, "args": part.args}
                calls[part.tool_call_id] = _call(step, message.timestamp.timestamp())
            elif part.part_kind == "tool-return" and part.tool_call_id in calls:
                calls[part.tool_call_id]["end"] = part.timestamp.timestamp()
    value = {
        "id": assignment["origin_agent"],
        "thread_id": assignment["thread_id"],
        "parent_id": assignment["thread_id"],
        "root": str(location.workspace_root),
        "location": str(location.cwd),
        "workspace_root": str(location.workspace_root),
        "stage": assignment["stage"],
        "state": state,
        "touched_files": [{"path": path, "ts": ts} for path, ts in sorted(files.items())],
        "turns": [response.timestamp.isoformat() for response in responses],
        "tool_calls": [
            response.timestamp.isoformat()
            for response in responses
            for part in response.parts
            if part.part_kind == "tool-call"
        ],
        "calls": calls,
    }
    if all(previous.get(key) == value[key] for key in value):
        return
    value["ts"] = datetime.now(UTC).isoformat()
    value["started_at"] = previous.get("started_at", value["ts"])
    try:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value))
        temporary.chmod(0o600)
        temporary.replace(path)
    except OSError:
        pass  # Observation failure must not interrupt the worker's actual work.


def _journal_file_touch(event: dict, cwd: str, ts: str, pending: dict, files: dict) -> None:
    """Project successful explicit file tools; never infer file I/O from shell text."""
    part = event.get("part", {})
    name, call_id = part.get("tool_name"), part.get("tool_call_id")
    if name not in {"read", "write", "edit"}:
        return
    if event.get("event_kind") == "function_tool_call":
        args = part.get("args", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                return
        path = args.get("path") if isinstance(args, dict) else None
        if isinstance(path, str) and path:
            pending[call_id] = os.path.normpath(os.path.join(cwd, path))
    elif event.get("event_kind") == "function_tool_result":
        path = pending.pop(call_id, None)
        content = part.get("content", "")
        if (
            path is not None
            and part.get("part_kind") == "tool-return"
            and part.get("outcome", "success") == "success"
            and not str(content).startswith(f"{name} refused:")
        ):
            files.setdefault(path, ts)


def work_observation(
    journal, home: Path, default_root: Path, folds: dict | None = None, trees: dict | None = None
) -> dict:
    """Project durable thread events and the worker's own observations, never prompts.

    M3EX-37: with `folds`, each append-only thread file is read from where the last
    sample stopped; re-parsing every journal every 2 s held gigabytes.
    """
    agents = []
    roots = {str(default_root.resolve())}
    folds = {} if folds is None else folds
    for entry in journal.catalog():
        # F202: an archived thread is closed, as on the Deck; listed as a waiting agent, time order
        # sent people to it.
        if entry.workspace_root is None or entry.archived:
            continue
        roots.add(entry.workspace_root)
        path = journal.path_for_thread(entry.thread_id)
        fold = folds.get(entry.thread_id)
        if fold is None or fold["offset"] > path.stat().st_size:
            fold = {
                "offset": 0,
                "cwd": entry.workspace_root,
                "state": "stopped",
                "waiting_since": None,
                "pending": {},
                "files": {},
                "turns": [],
                "tool_calls": [],
            }
        with path.open("rb") as handle:
            handle.seek(fold["offset"])
            chunk = handle.read()
        complete = chunk[: chunk.rfind(b"\n") + 1]
        fold["offset"] += len(complete)
        folds[entry.thread_id] = fold
        pending, files, turns, tool_calls = (
            fold["pending"],
            fold["files"],
            fold["turns"],
            fold["tool_calls"],
        )
        for line in complete.splitlines():
            row = json.loads(line)
            fold["cwd"] = row.get("current_location") or fold["cwd"]
            event = row.get("event", {})
            stream = event.get("payload", {}).get("event", {})
            _journal_file_touch(stream, fold["cwd"], row["captured_at"], pending, files)
            if stream.get("event_kind") == "function_tool_call":
                tool_calls.append(row["captured_at"])
            if event.get("type") == "run.started":
                turns.append(row["captured_at"])
                fold["state"], fold["waiting_since"] = "running", None
            elif event.get("type") == "gate.open":
                fold["state"], fold["waiting_since"] = "waiting", row["captured_at"]
            elif event.get("type") == "gate.dismiss":
                fold["state"], fold["waiting_since"] = "running", None
            elif event.get("type") == "run.done":
                fold["state"], fold["waiting_since"] = "stopped", None
        state, waiting_since = fold["state"], fold["waiting_since"]
        if entry.proposed_response is not None:
            state, waiting_since = "waiting", entry.updated_at
        agents.append(
            {
                "id": entry.thread_id,
                "thread_id": entry.thread_id,
                "parent_id": None,
                "label": entry.title,
                "root": entry.workspace_root,
                "location": entry.current_location or entry.workspace_root,
                "state": state,
                "started_at": entry.created_at,
                "updated_at": entry.updated_at,
                "waiting_since": waiting_since,
                "cost_usd": None,
                "touched_files": [{"path": path, "ts": ts} for path, ts in sorted(files.items())],
                "turns": list(turns),
                "tool_calls": list(tool_calls),
            }
        )
    workers = {}
    for path in sorted((home / "symphonies").glob("**/visualization.json")):
        try:
            value = json.loads(path.read_text())
            value.pop("calls", None)  # the profiler's; the farm's feed and its history stay small
            meter_path = path.parent / "meter.json"
            meter = json.loads(meter_path.read_text()) if meter_path.exists() else {}
            # Judge seats share spend lineage but are distinct concurrent processes.
            key = f"{value['id']}/{path.parent.name}" if value["stage"] == "judge" else value["id"]
            value["id"] = key
            previous = workers.get(key)
            cost = None if meter.get("unpriced", True) else float(meter["cost_usd"])
            if previous is None:
                workers[key] = {
                    **value,
                    "started_at": value.get("started_at", value["ts"]),
                    "cost_usd": cost,
                }
            else:
                started = min(previous["started_at"], value.get("started_at", value["ts"]))
                total = (
                    None
                    if cost is None or previous["cost_usd"] is None
                    else (previous["cost_usd"] + cost)
                )
                files = {
                    item["path"]: item
                    for item in previous.get("touched_files", []) + value.get("touched_files", [])
                }
                history = {
                    field: sorted(previous.get(field, []) + value.get(field, []))
                    for field in ("turns", "tool_calls")
                }
                if value["ts"] > previous["ts"]:
                    workers[key].update(value)
                workers[key].update(
                    started_at=started,
                    cost_usd=total,
                    touched_files=list(files.values()),
                    **history,
                )
        except (OSError, ValueError, KeyError):
            continue  # A worker is atomically replacing its observation; next sample retries.
    for value in workers.values():
        roots.add(value["root"])
        agents.append(
            {
                **value,
                "label": value["id"].split("/")[-1],
                "updated_at": value["ts"],
                "waiting_since": None,
            }
        )
    return {"agents": agents, "projects": _project_trees(roots, {} if trees is None else trees)}


def _seconds(ts: str) -> float:
    return datetime.fromisoformat(ts).timestamp()


def _call(part: dict, at: float) -> dict:
    """A tool call as a step: a skill load is named by its skill, a hand-off is its sub-agent."""
    name, kind = part.get("tool_name") or "tool", "tool"
    if name == "delegate_task":
        kind = "agent"
    elif name == "load_capability":
        kind = "skill"
        try:
            args = part.get("args")
            name = (json.loads(args) if isinstance(args, str) else args)["id"]
        except (ValueError, TypeError, KeyError):
            pass
    return {"kind": kind, "name": name, "start": at, "end": None}


def _history_worker(history: list, returned: float) -> dict:
    """A sub-agent journaled before its steps were announced (A-093): its returned message list
    carries a time on every request part and response."""
    worker = {"start": returned, "end": returned, "task": "", "instructions": None, "tools": None}
    calls = worker["calls"] = {}
    for message in history:
        for part in message.get("parts", []):
            kind = part.get("part_kind")
            if kind == "tool-call":
                calls[part["tool_call_id"]] = _call(part, _seconds(message["timestamp"]))
            elif kind == "tool-return" and part.get("tool_call_id") in calls:
                calls[part["tool_call_id"]]["end"] = _seconds(part["timestamp"])
            elif kind == "user-prompt" and not worker["task"]:
                worker["task"] = str(part.get("content", ""))
                worker["start"] = _seconds(part["timestamp"])
                worker["instructions"] = message.get("instructions")
    return worker


def _profile_run(at, model=None):
    return {
        "start": at,
        "end": None,
        "last": at,
        "model": model,
        "memory_end": None,
        "memories": None,
        "calls": {},
        "workers": {},
        "symphonies": {},
    }


def _profile_row(fold: dict, row: dict) -> None:
    """SD-098: fold one journal row into the thread's runs. Every record carries its time."""
    at = _seconds(row["captured_at"])
    record = row.get("record_type")
    if record == "swarm_action":
        edge = row["edge"]
        fold.setdefault("swarm", []).append(edge)
        detail = row["details"]
        if edge["kind"] == "cut":
            detail = {"pieces": [p["id"] for p in detail.get("pieces", [])]}
        if detail:
            fold.setdefault("swarm_details", {})[edge["action_id"]] = detail
        return
    if record == "message":
        message = row.get("message") or {}
        if message.get("role") == "user" and message.get("run_id"):
            fold["tasks"][message["run_id"]] = str(message.get("content", ""))
            edges = fold.get("swarm")
            if (
                edges
                and not edges[0]["loop_run_id"]
                and not (edges[-1]["kind"] == "request" and edges[-1]["phase"] == "end")
            ):
                fold.setdefault("request_turn", message["run_id"])
        run = fold["runs"].get(message.get("run_id"))
        sources = message.get("injection_sources")
        if (
            run is not None
            and run["end"] is None
            and message.get("role") == "assistant"
            and isinstance(sources, dict)
        ):
            # The answer records the IDs actually delivered, including gate edits and turns
            # whose re-score left the block unchanged and emitted no new panel state.
            cards = {card["memory_id"]: card for card in run["memories"] or ()}
            run["memories"] = [
                cards.get(mid)
                or fold["cards"].get(mid)
                or {"memory_id": mid, "label": mid, "body": ""}
                for ids in sources.values()
                for mid in ids
            ]
        for step in message.get("events") or () if run is not None else ():
            if step.get("event_kind") in {"symphony_started", "symphony_state"}:
                # A Symphony works after its launch turn has returned; its state is rewritten
                # into that turn's message, so its start and end are when the journal saw them.
                mark = run["symphonies"].setdefault(step["symphony_id"], {"start": at, "end": None})
                if mark["end"] is None and step.get("state", "running") != "running":
                    mark["end"] = at
        return
    if record in {"worker_return", "worker_failure"}:  # A-090: a failed sub-agent also ends
        run = fold["runs"].get(fold["open"])
        if run is not None and row["worker_id"] not in run["workers"]:
            run["workers"][row["worker_id"]] = _history_worker(row.get("history") or [], at)
        return
    event = row.get("event") or {}
    payload = event.get("payload")
    if record != "event" or not isinstance(payload, dict):
        return
    kind = event.get("type")
    if kind == "run.started":
        fold["open"] = payload["run_id"]
        fold["runs"][payload["run_id"]] = _profile_run(at, payload.get("resolved_model"))
        return
    if kind == "memory.panel.update" and payload.get("action") == "state":
        selected = []
        for item in payload["items"]:
            memory = item["memory"]
            card = {key: memory[key] for key in ("memory_id", "label", "body")}
            card["score"] = item.get("score")
            # Only this reading proves its score. Reused details on another turn have no score.
            fold["cards"][card["memory_id"]] = {**card, "score": None}
            if item["in_context"]:
                selected.append(card)
        run = fold["runs"].get(fold["open"])
        if run is not None and run["end"] is None and payload["result"] == "rescored":
            run["memories"] = selected
        return
    run = fold["runs"].get(payload.get("run_id"))
    if run is None:
        return
    if kind == "gate.open" and payload.get("stage", "review") == "review":
        for card in (*payload.get("injected", []), *payload.get("near_misses", [])):
            fold["cards"][card["memory_id"]] = {
                key: card[key] for key in ("memory_id", "label", "body")
            }
        run["memories"] = [
            {**fold["cards"][card["memory_id"]], "score": card.get("score")}
            for card in payload.get("injected", [])
        ]
    elif kind == "gate.dismiss":
        run["memory_end"] = at
    elif kind == "run.done":
        run["end"] = at
    elif kind == "run.delta":
        run["last"] = at
        step = payload.get("event") or {}
        part = step.get("part") or {}
        worker = run["workers"].get(step.get("worker_id"))
        if step.get("event_kind") == "function_tool_call":
            run["calls"][part.get("tool_call_id")] = _call(part, at)
        elif step.get("event_kind") == "function_tool_result":
            if part.get("tool_call_id") in run["calls"]:
                run["calls"][part["tool_call_id"]]["end"] = at
        elif step.get("event_kind") == "worker_started":
            run["workers"][step["worker_id"]] = {
                "start": at,
                "end": None,
                "task": step.get("task", ""),
                "instructions": step.get("instructions"),
                "tools": step.get("tools"),
                "calls": {},
            }
        elif worker is not None and step.get("event_kind") == "worker_step":
            if step.get("state") == "started":
                worker["calls"][step.get("call_id")] = _call({"tool_name": step.get("tool")}, at)
            elif step.get("call_id") in worker["calls"]:
                worker["calls"][step["call_id"]]["end"] = at
        elif worker is not None and step.get("event_kind") in {"worker_return", "worker_failed"}:
            worker["end"] = at


def _steps(calls: dict, start: float, end: float | None, now: float) -> list[dict]:
    """An agent's steps in time order: each tool or skill call as recorded, and wherever none
    of its calls runs between its start and end, waiting on the model. An open end is still
    running."""
    steps, cursor = [], start
    for call in sorted(calls.values(), key=lambda call: call["start"]):
        finish = call["end"] if call["end"] is not None else end
        if call["start"] > cursor:
            steps.append({"kind": "model", "name": "model", "start": cursor, "end": call["start"]})
        if call["kind"] != "agent":  # a hand-off is drawn as the sub-agent's own row
            steps.append({**call, "end": finish})
        cursor = max(cursor, now if finish is None else finish)
    if (now if end is None else end) > cursor:
        steps.append({"kind": "model", "name": "model", "start": cursor, "end": end})
    return steps


def _symphony_agent(home: Path, symphony_id: str, mark: dict, now: float) -> dict:
    """A Symphony's workers and judges under each of its rounds, each from its own observation,
    assignment, context and (once it has finished) message list under the home."""
    root = home / "symphonies" / symphony_id
    rounds: dict[str, list] = {}
    for path in sorted(root.rglob("visualization.json")):
        try:
            seen = json.loads(path.read_text())
            assignment = json.loads(path.with_name("assignment.json").read_text())
            context = json.loads(path.with_name("context.json").read_text())
            messages = path.with_name("messages.json")
            history = json.loads(messages.read_text()) if messages.exists() else []
        except (OSError, ValueError):
            continue  # a worker is replacing a file; the next read has it
        start = _seconds(seen["started_at"])
        end = _seconds(seen["ts"]) if seen["state"] == "stopped" or mark["end"] else None
        calls = seen.get("calls")
        if calls is None:  # observed before its steps were kept: its message list has them
            calls = _history_worker(history, start)["calls"]
        injection = context.get("injection")
        folder = path.parent.relative_to(root)
        name = re.sub(r"^round-\d+-", "", assignment["attempt_id"]).replace("-", " ")
        rounds.setdefault(folder.parts[0], []).append(
            {
                "id": str(folder),
                "kind": "judge" if seen["stage"] == "judge" else "worker",
                "label": name if seen["stage"] == "judge" else f"{name} · {seen['stage']}",
                "start": start,
                "end": end,
                "steps": _steps(calls, start, end, now),
                "given": {
                    "task": assignment["brief"],
                    "instructions": history[0].get("instructions") if history else None,
                    "tools": None,
                    "memories": None
                    if injection is None
                    else [
                        {key: card.get(key) for key in ("memory_id", "label", "body", "score")}
                        for card in injection["injected"]
                    ],
                },
                "children": [],
            }
        )
    return {
        "id": symphony_id,
        "kind": "symphony",
        "label": "Symphony",
        "start": mark["start"],
        "end": mark["end"],
        "steps": [],
        "given": None,
        "children": [
            {
                "id": f"{symphony_id}/{name}",
                "kind": "round",
                "label": name.replace("-", " "),
                "start": min(child["start"] for child in children),
                "end": None
                if any(child["end"] is None for child in children)
                else max(child["end"] for child in children),
                "steps": [],
                "given": None,
                "children": sorted(children, key=lambda child: child["start"]),
            }
            for name, children in rounds.items()
        ],
    }


def _profile_agent(home: Path, run_id: str, run: dict, task: str, now: float) -> dict:
    """One run as its kickoff agent with its sub-agents and Symphonies beneath, for the
    profiler."""
    works = run["memory_end"] or run["start"]
    steps = _steps(run["calls"], works, run["last"] if run["end"] is not None else None, now)
    if run["memory_end"] is not None:
        gate = {"kind": "memory", "name": "memory check", "start": run["start"], "end": works}
        steps.insert(0, gate)
    children = []
    for number, (worker_id, worker) in enumerate(run["workers"].items(), 1):
        end = worker["end"] if worker["end"] is not None else run["end"]
        children.append(
            {
                "id": worker_id,
                "kind": "sub_agent",
                "label": f"Sub-agent {number}",
                "start": worker["start"],
                "end": end,
                "steps": _steps(worker["calls"], worker["start"], end, now),
                "given": {
                    "task": worker["task"],
                    "instructions": worker["instructions"],
                    "tools": worker["tools"],
                    "memories": None,
                },
                "children": [],
            }
        )
    for symphony_id, mark in run["symphonies"].items():
        children.append(_symphony_agent(home, symphony_id, mark, now))
    return {
        "id": run_id,
        "kind": "kickoff",
        "label": "Kickoff agent",
        "model": run["model"],
        "start": run["start"],
        "end": run["end"],
        "steps": steps,
        "given": {"task": task, "instructions": None, "tools": None, "memories": run["memories"]},
        "children": children,
    }


def agent_profile(
    journal, home: Path, folds: dict, thread_id: str, run_id: str | None = None
) -> dict:
    """SD-098: one thread's runs for the profiler, read from its journal as work_observation
    reads it: each append-only file from where the last read stopped."""
    path = journal.path_for_thread(thread_id)
    fold = folds.get(thread_id)
    try:
        journal.require_available(thread_id)
    except DamagedConversation:
        folds.pop(thread_id, None)
        return {"now": time.time(), "runs": [], "run": None, "unavailable": True}
    size = path.stat().st_size if path.exists() else 0
    if fold is None or fold["offset"] > size:
        fold = folds[thread_id] = {"offset": 0, "open": None, "runs": {}, "tasks": {}, "cards": {}}
    if size > fold["offset"]:
        with path.open("rb") as handle:
            handle.seek(fold["offset"])
            chunk = handle.read()
        complete = chunk[: chunk.rfind(b"\n") + 1]
        fold["offset"] += len(complete)
        for line in complete.splitlines():
            row = json.loads(line)
            if row.get("thread_id") == thread_id:
                _profile_row(fold, row)
    now = time.time()
    runs, tasks = fold["runs"], fold["tasks"]
    edges = fold.get("swarm", [])
    request_run = next((edge["loop_run_id"] for edge in edges if edge["loop_run_id"]), None)
    if edges and not request_run:
        request_run = fold.get("request_turn", edges[0]["request_id"])
    standalone = bool(edges) and request_run not in runs
    if standalone:
        request = _profile_run(edges[0]["at_us"] / 1e6)
        runs = dict(
            sorted({**runs, request_run: request}.items(), key=lambda item: item[1]["start"])
        )
        tasks = {request_run: "Workflow request", **tasks}
    if edges and edges[-1]["kind"] == "request" and edges[-1]["phase"] == "end":
        runs = {**runs, request_run: {**runs[request_run], "end": edges[-1]["at_us"] / 1e6}}
    chosen = run_id if run_id in runs else next(reversed(runs), None)
    return {
        **(
            {
                "swarm": {
                    **swarm_trace.display(fold["swarm"], fold["offset"]),
                    "details": fold.get("swarm_details", {}),
                    "standalone": standalone,
                }
            }
            if edges and chosen == request_run
            else {}
        ),
        "now": now,
        "runs": [
            {
                "id": key,
                "start": run["start"],
                "end": max([run["end"], *(mark["end"] for mark in run["symphonies"].values())])
                if run["end"] and all(mark["end"] for mark in run["symphonies"].values())
                else None,
                "task": tasks.get(key, "")[:160],
            }
            for key, run in runs.items()
        ],
        "run": None
        if chosen is None
        else _profile_agent(home, chosen, runs[chosen], tasks.get(chosen, ""), now),
    }


def _encode(value) -> bytes:
    return zlib.compress(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def _decode(blob: bytes):
    return json.loads(zlib.decompress(blob))


def _tree_delta(before: list[dict], after: list[dict]) -> dict:
    old = {node["path"]: node for node in before}
    kept = {node["path"] for node in after}
    return {
        "set": [node for node in after if old.get(node["path"]) != node],
        "drop": [path for path in old if path not in kept],
    }


class VisualizationHistory:
    """Append-only observations; history before the first sample is explicitly absent.

    M3HW: every changed sample stored every whole tree (1 GB in a day). A row now names its
    trees by digest; a tree is written once, then as the entries that changed against its
    root's previous tree (a keyframe every 64), and each row keeps its trail points beside
    its payload, so a scrub folds trails without decompressing every earlier row. Rows older
    than the retention window leave with the trees only they needed. Rows written before
    M3HW carry whole trees and no trail; they are read as they are and age out the same way.
    """

    def __init__(self, path: Path, retention: timedelta | None = None):
        self.path = path
        self.retention = retention
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.execute("PRAGMA auto_vacuum = INCREMENTAL")  # a new file only; see _prune
            db.execute(
                "CREATE TABLE IF NOT EXISTS observation "
                "(ts TEXT PRIMARY KEY, digest TEXT NOT NULL, payload BLOB NOT NULL)"
            )
            columns = {row[1] for row in db.execute("PRAGMA table_info(observation)")}
            for column in ("trail", "trees"):
                if column not in columns:
                    db.execute(f"ALTER TABLE observation ADD COLUMN {column}")
            db.execute(
                "CREATE TABLE IF NOT EXISTS tree (digest TEXT PRIMARY KEY, base TEXT, "
                "depth INTEGER NOT NULL, payload BLOB NOT NULL)"
            )
        path.chmod(0o600)
        # M3EX-37: a live read folds only rows newer than the last one; decompressing
        # every recorded observation on each 2.5 s poll held gigabytes.
        self._live_lock = threading.Lock()
        self._live: dict = {"after": None, "timeline": [], "trails": {}, "last": None}
        self._bases: dict[str, tuple[str, dict, int]] = {}  # root -> its last stored tree
        self._trees: dict[str, dict] = {}  # digest -> tree, the few most recently rebuilt
        self._tree_lock = threading.Lock()  # the sampler writes trees while polls read them
        self._pruned_at: datetime | None = None

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=30)  # a one-time VACUUM may hold the file

    def append(self, value: dict, ts: str) -> None:
        refs = [
            {"root": project["root"], "tree": project.get("digest") or _tree_digest(project)}
            for project in value["projects"]
        ]
        encoded = json.dumps(
            {**value, "projects": refs}, sort_keys=True, separators=(",", ":")
        ).encode()
        digest = hashlib.sha256(encoded).hexdigest()
        with self._connect() as db:
            last = db.execute("SELECT digest FROM observation ORDER BY ts DESC LIMIT 1").fetchone()
            if last is not None and last[0] == digest:
                return
            with self._tree_lock:
                for project, ref in zip(value["projects"], refs, strict=True):
                    self._store_tree(db, project, ref["tree"])
                # A root that left keeps no tree in memory (M3HW: a leak guard).
                self._bases = {ref["root"]: self._bases[ref["root"]] for ref in refs}
            trail = [
                [agent["id"], agent["location"], agent["cost_usd"], agent["state"]]
                for agent in value["agents"]
            ]
            db.execute(
                "INSERT INTO observation (ts, digest, payload, trail, trees) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    ts,
                    digest,
                    zlib.compress(encoded),
                    _encode(trail),
                    ",".join(sorted({ref["tree"] for ref in refs})),
                ),
            )
        self._prune(ts)

    def _store_tree(self, db: sqlite3.Connection, tree: dict, digest: str) -> None:
        stored = db.execute("SELECT depth FROM tree WHERE digest = ?", (digest,)).fetchone()
        if stored is None:
            payload, base, depth = {"nodes": tree["nodes"], "errors": tree["errors"]}, None, 0
            previous = self._bases.get(tree["root"])
            if previous is not None and previous[2] < _TREE_KEYFRAME_AFTER:
                delta = _tree_delta(previous[1]["nodes"], tree["nodes"])
                if len(delta["set"]) + len(delta["drop"]) < len(tree["nodes"]) // 4:
                    payload = {**delta, "errors": tree["errors"]}
                    base, depth = previous[0], previous[2] + 1
            db.execute(
                "INSERT INTO tree VALUES (?, ?, ?, ?)", (digest, base, depth, _encode(payload))
            )
        else:
            depth = stored[0]
        self._bases[tree["root"]] = (digest, tree, depth)

    def _tree(self, db: sqlite3.Connection, digest: str) -> dict:
        for stored, tree, _depth in self._bases.values():
            if stored == digest:  # the tree this process just wrote: no second copy
                return {"nodes": tree["nodes"], "errors": tree["errors"]}
        chain = []
        cursor = digest
        while cursor is not None and cursor not in self._trees:
            base, payload = db.execute(
                "SELECT base, payload FROM tree WHERE digest = ?", (cursor,)
            ).fetchone()
            chain.append(_decode(payload))
            cursor = base
        tree = self._trees.get(cursor, {"nodes": [], "errors": []})
        if chain:
            nodes = {node["path"]: node for node in tree["nodes"]}
            for part in reversed(chain):
                if "nodes" in part:
                    nodes = {node["path"]: node for node in part["nodes"]}
                    continue
                for path in part["drop"]:
                    nodes.pop(path, None)
                nodes.update((node["path"], node) for node in part["set"])
            tree = {
                "nodes": sorted(nodes.values(), key=lambda n: n["path"]),
                "errors": part["errors"],
            }
            self._trees[digest] = tree
            while len(self._trees) > 4:
                self._trees.pop(next(iter(self._trees)))
        return tree

    def _observation(self, db: sqlite3.Connection, blob: bytes) -> dict:
        value = _decode(blob)
        with self._tree_lock:
            value["projects"] = [
                project
                if "nodes" in project
                else {
                    "root": project["root"],
                    "digest": project["tree"],
                    **self._tree(db, project["tree"]),
                }
                for project in value["projects"]
            ]
        return value

    def _trails(self, db: sqlite3.Connection, trails: dict, after: str | None, until: str | None):
        rows = db.execute(
            "SELECT ts, trail, CASE WHEN trail IS NULL THEN payload END FROM observation "
            "WHERE (? IS NULL OR ts > ?) AND (? IS NULL OR ts <= ?) ORDER BY ts",
            (after, after, until, until),
        )
        timeline = []
        for ts, trail, payload in rows:
            points = (
                _decode(trail)
                if trail is not None
                else [
                    [agent["id"], agent["location"], agent["cost_usd"], agent["state"]]
                    for agent in _decode(payload)["agents"]
                ]
            )
            _fold_trails(trails, ts, points)
            timeline.append(ts)
        return timeline

    def read(self, as_of: str | None = None) -> dict:
        if as_of is None:
            return self._read_live()
        with self._connect() as db:
            timeline = [r[0] for r in db.execute("SELECT ts FROM observation ORDER BY ts")]
            last = db.execute(
                "SELECT ts, payload FROM observation WHERE ts <= ? ORDER BY ts DESC LIMIT 1",
                (as_of,),
            ).fetchone()
            if last is None:
                raise HTTPException(404, "No recorded visualization state at this time.")
            trails: dict = {}
            self._trails(db, trails, None, as_of)
            value = self._observation(db, last[1])
        return {
            **value,
            "as_of": last[0],
            "live": False,
            "timeline": timeline,
            "recorded_since": timeline[0],
            "trails": trails,
        }

    def _read_live(self) -> dict:
        with self._live_lock:
            live = self._live
            with self._connect() as db:
                timeline = self._trails(db, live["trails"], live["after"], None)
                if timeline:
                    live["timeline"].extend(timeline)
                    live["after"] = timeline[-1]
                    (blob,) = db.execute(
                        "SELECT payload FROM observation WHERE ts = ?", (live["after"],)
                    ).fetchone()
                    live["last"] = (live["after"], self._observation(db, blob))
            if live["last"] is None:
                raise HTTPException(404, "No recorded visualization state at this time.")
            return {
                **live["last"][1],
                "errors": list(live["last"][1].get("errors", [])),  # callers append to it
                "as_of": live["last"][0],
                "live": True,
                "timeline": list(live["timeline"]),
                "recorded_since": live["timeline"][0],
                "trails": {key: list(points) for key, points in live["trails"].items()},
            }

    def _prune(self, ts: str) -> None:
        """Keep the retention window: at most every ten minutes, drop older rows and the trees
        only they needed, then return the space (a store from before M3HW is vacuumed once)."""
        now = datetime.fromisoformat(ts)
        if self.retention is None or (
            self._pruned_at is not None and now - self._pruned_at < timedelta(minutes=10)
        ):
            return
        self._pruned_at = now
        with self._connect() as db:
            cutoff = (now - self.retention).isoformat()
            if not db.execute("DELETE FROM observation WHERE ts < ?", (cutoff,)).rowcount:
                return
            needed = set()
            for (trees,) in db.execute("SELECT trees FROM observation WHERE trees IS NOT NULL"):
                needed.update(filter(None, trees.split(",")))
            bases = dict(db.execute("SELECT digest, base FROM tree"))
            kept = set()
            for digest in needed:
                while digest is not None and digest not in kept:
                    kept.add(digest)
                    digest = bases.get(digest)
            db.executemany(
                "DELETE FROM tree WHERE digest = ?", [(d,) for d in bases if d not in kept]
            )
            db.commit()
            if db.execute("PRAGMA auto_vacuum").fetchone()[0] == 2:
                db.execute("PRAGMA incremental_vacuum").fetchall()  # one page per step
            else:
                db.execute("PRAGMA auto_vacuum = INCREMENTAL")
                db.execute("VACUUM")
        with self._live_lock:
            self._live = {"after": None, "timeline": [], "trails": {}, "last": None}


def _fold_trails(trails: dict, ts: str, points: list) -> None:
    for agent_id, location, cost_usd, state in points:
        point = {"ts": ts, "location": location, "cost_usd": cost_usd, "state": state}
        trail = trails.setdefault(agent_id, [])
        if not trail or any(
            trail[-1][key] != point[key] for key in ("location", "cost_usd", "state")
        ):
            trail.append(point)


class DrawnRequest(BaseModel):
    position: int
    marks: list[dict[str, str | int | None]]


def mount_visualization_routes(
    app: FastAPI,
    *,
    home,
    journal,
    root,
    graph_reader,
    curator_reader,
    spend_reader,
    jobs_reader=None,
    request_in_flight=lambda run_id: False,
    progress_reader,
    spend_revision=lambda: 0,
    retention: timedelta | None = None,
) -> None:
    """New M3VZ route family; existing rack/rewind/tool functions stay independent."""
    history = VisualizationHistory(home / "visualization.sqlite3", retention)
    task = None
    observed_at = None
    sampling_error = None
    folds: dict = {}
    trees: dict = {}

    feeds = (
        ("palace", graph_reader),
        ("curation", curator_reader),
        ("spend", spend_reader),
        ("progress", progress_reader),
    )
    reads: dict[str, asyncio.Task] = {}
    held: dict = {}
    expires: dict[str, float] = {}
    errors: dict[str, str] = {}
    due: dict[str, float] = {}
    generation = 0
    last_spend_revision = None

    def expire():
        nonlocal generation
        now = time.monotonic()
        for field, deadline in tuple(expires.items()):
            if now >= deadline:
                held.pop(field, None)
                errors.pop(field, None)
                del expires[field]
                generation += 1

    async def recent_progress(reader):
        previous = (held.get("progress") or {}).get("events", [])
        # Include one exclusive-cursor predecessor to check continuity. A restore
        # can reuse an ID or advance past it with an entirely different run.
        after = max(0, previous[-1]["event_id"] - 1) if previous else 0
        batch = await reader(after)
        if batch is None:
            return None
        data = batch.model_dump(mode="json")
        events = data["events"]
        if previous and events and previous[-1] == events[0]:
            events = previous + events[1:]
        elif after and len(events) < STAGE_PROGRESS_WINDOW:
            batch = await reader(0)
            if batch is None:
                return None
            data = batch.model_dump(mode="json")
            events = data["events"]
        return {**data, "events": events[-STAGE_PROGRESS_WINDOW:]}

    async def refresh(field, reader, deadline):
        nonlocal generation
        try:
            if field == "progress":
                value = await recent_progress(reader)
            else:
                result = await reader()
                value = None if result is None else result.model_dump(mode="json")
                if value is not None:
                    value.pop("as_of", None)
                if field == "spend" and value is not None:
                    value = {
                        str(row["thread_id"]): row.get("total_usd") for row in value["threads"]
                    }
            held[field] = value
            errors.pop(field, None)
        except Exception as exc:
            held.pop(field, None)
            errors[field] = type(exc).__name__
        finally:
            reads.pop(field, None)
        # Allow two browser ticks beyond the normal refresh interval, then mark
        # unavailable even when the next read hangs or the module has unmounted.
        expires[field] = deadline
        generation += 1

    def request_feeds(module, selected_memory):
        nonlocal last_spend_revision
        if module == "palace_nebula":
            wanted = {"palace", "curation", "progress"}
        elif module in {"farm", "roots"}:
            wanted = {"spend", "palace"} if selected_memory else {"spend"}
        else:  # only the legacy request without a module reaches here
            wanted = {field for field, _ in feeds}
        now = time.monotonic()
        if "spend" in wanted and "spend" not in reads and spend_revision() != last_spend_revision:
            last_spend_revision = spend_revision()
            due.pop("spend", None)
        for field, reader in feeds:
            if (
                reader is not None
                and field in wanted
                and field not in reads
                and now >= due.get(field, 0)
            ):
                interval = 5 if field == "progress" else 15
                due[field] = now + interval
                reads[field] = asyncio.create_task(refresh(field, reader, due[field] + 5))

    def apply_feeds(observation):
        expire()
        for field in ("palace", "curation", "progress"):
            observation[field] = held.get(field)
        observation["errors"] = [{"feed": field, "error": error} for field, error in errors.items()]
        costs = held.get("spend") or {}
        observation["agents"] = [
            {**agent, "cost_usd": costs.get(agent["thread_id"])}
            if agent["parent_id"] is None
            else agent
            for agent in observation["agents"]
        ]

    async def sample():
        observation = await asyncio.to_thread(work_observation, journal, home, root, folds, trees)
        apply_feeds(observation)
        await asyncio.to_thread(history.append, observation, datetime.now(UTC).isoformat())

    async def observe():
        nonlocal observed_at, sampling_error
        while True:
            try:
                await sample()
                observed_at, sampling_error = datetime.now(UTC).isoformat(), None
            except (OSError, ValueError, sqlite3.Error) as exc:
                sampling_error = type(exc).__name__
            await asyncio.sleep(2)

    async def start():
        nonlocal task
        task = asyncio.create_task(observe())

    async def stop():
        for pending in (task, *reads.values()):
            if pending is not None:
                pending.cancel()
        await asyncio.gather(*(t for t in (task, *reads.values()) if t), return_exceptions=True)

    @app.get("/v1/visualization")
    async def visualization_snapshot(
        as_of: str | None = None,
        known: str | None = None,
        module: Literal["farm", "roots", "palace_nebula"] | None = None,
        selected_memory: bool = False,
    ):
        if as_of not in {None, "now"}:
            try:
                instant = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
                if instant.tzinfo is None:
                    raise ValueError("timezone required")
                as_of = instant.astimezone(UTC).isoformat()
            except ValueError:
                raise HTTPException(422, "Choose a recorded time with a timezone.") from None
        else:
            as_of = None
            expire()
            request_feeds(module, selected_memory)
        result = await asyncio.to_thread(history.read, as_of)
        if as_of is None:
            apply_feeds(result)
            result["feed_revision"] = generation
            result["observed_at"] = observed_at
            if sampling_error:
                result["errors"].append({"feed": "observation", "error": sampling_error})
        # M3HW: a client that already holds a tree names its digest and receives no nodes for
        # it; three modules re-parsing a 3 MB tree every 2.5 s swung the tab's heap by 500 MB.
        held = set(known.split(",")) if known else set()
        result["projects"] = [
            {**project, "nodes": None} if project.get("digest") in held else project
            for project in result["projects"]
        ]
        return JSONResponse(result)  # already JSON: skip the per-node encoder on the loop

    profiles: dict = {}
    profile_lock = threading.Lock()

    @app.get("/v1/profile")
    async def profile_snapshot(thread_id: str, run_id: str | None = None):
        def open_request(profile):
            shown = profile["run"]
            if shown is None or (run_id is not None and shown["id"] != run_id):
                return None
            marks = profile.get("swarm", {}).get("marks", ())
            return next(
                (m["request_id"] for m in marks if m["kind"] == "request" and m["end_us"] is None),
                None,
            )

        def read(ended=None):
            with profile_lock:
                profile = agent_profile(journal, home, profiles, thread_id, run_id)
                if ended and open_request(profile) == ended["run_id"]:
                    trace = profile["swarm"]
                    trace["incomplete_state"] = ended["state"]
                    last = max(
                        max(m["start_us"], m["end_us"] or m["start_us"]) for m in trace["marks"]
                    )
                    shown = profile["run"]
                    shown["end"] = max(shown["start"], last / 1e6)
                    for entry in profile["runs"]:
                        if entry["id"] == shown["id"]:
                            entry["end"] = shown["end"]
                return profile

        profile = await asyncio.to_thread(read)
        request_id = open_request(profile)
        missing = not profile["runs"] and not journal.path_for_thread(thread_id).exists()
        if jobs_reader and (missing or request_id is not None):
            try:
                jobs = await jobs_reader()
            except SpineClientError:
                pass
            else:
                run = next(
                    (r for r in jobs["runs"] if r["thread_id"] == thread_id and r.get("request")),
                    None,
                )
                if missing:
                    profile["unavailable"] = run is not None
                elif (
                    run
                    and run["run_id"] == request_id
                    and run["state"] in ("interrupted", "completed", "cancelled", "failed")
                ):
                    # Jobs may have settled the journal while the Palace call was in flight.
                    ended = None if request_in_flight(request_id) else run
                    profile = await asyncio.to_thread(read, ended)
        return JSONResponse(profile)

    @app.post("/v1/profile/{thread_id}/proof")
    async def check_marks(thread_id: str, body: DrawnRequest):
        if jobs_reader is None:
            raise HTTPException(503, "Request records are unavailable.")
        try:
            jobs = await jobs_reader()
        except SpineClientError as exc:
            raise HTTPException(503, "Request records are unavailable.") from exc
        run = next(
            (r for r in jobs["runs"] if r["thread_id"] == thread_id and r.get("request")), None
        )
        if not run:
            raise HTTPException(404, "Request unavailable.")
        try:
            return await asyncio.to_thread(
                swarm_trace.compare,
                history._connect,
                journal,
                thread_id,
                run,
                body.position,
                body.marks,
            )
        except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
            raise HTTPException(409, "Journal unavailable or changed.") from exc

    app.router.add_event_handler("startup", start)
    app.router.add_event_handler("shutdown", stop)
