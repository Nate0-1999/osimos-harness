"""Adapt one local ACP connection to the daemon's ordinary, journaled run."""

import asyncio
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from harness.envelope import StopReason
from harness.project_path import repository_root
from harness.t3_client import TERMINAL, T3Error
from harness.transcript import DamagedConversation

MODELS = {
    "models": {
        "currentModelId": "default",
        "availableModels": [{"modelId": "default", "name": "Osimos picks the model"}],
    }
}


MEMORY_REVIEW = "Review the memories in Osimos"


class FrontSession:
    def __init__(self, front, native, reader, writer):
        self.front, self.reader, self.writer = front, reader, writer
        self.native = native
        self.session = None
        self.cwd = None
        self.workspace_root = None
        self.turn = None
        self.thread = None
        self.run = None
        self.stopping = False
        self.cancel_sent = False
        self.card = None
        self.card_answered = False
        self.review_run = None
        self.node = None
        self.worktree_refused = False

    async def send(self, **message):
        self.writer.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        await self.writer.drain()

    async def update(self, **fields):
        await self.send(
            method="session/update", params={"sessionId": self.session, "update": fields}
        )

    async def cancel(self):
        self.stopping = True
        if self.run and not self.cancel_sent:
            self.cancel_sent = True
            await self.front.loop.cancel(thread_id=self.thread, run_id=self.run)

    def workspace_for(self, cwd):
        # Native T3 gives every "No project" conversation a different disposable cwd.
        if cwd.parent == self.front.root / "state" / "scratch":
            return self.front.root / "workspace"
        return cwd

    async def serve(self):
        try:
            while raw := await self.reader.readline():
                request = json.loads(raw)
                method = request.get("method")
                if method is None:
                    # A T3 acknowledgement never decides a Deck card.
                    if self.card and request.get("id") == self.card:
                        if (
                            not self.card_answered
                            and self.review_run
                            and request.get("result", {}).get("action") == "accept"
                        ):
                            self.front.last_prompt = {
                                "id": self.card,
                                "thread": self.thread,
                                "review": self.review_run,
                            }
                        self.card_answered = True
                    continue
                params = request.get("params", {})
                rid = request.get("id")
                if method == "initialize":
                    result = {
                        "protocolVersion": 1,
                        "agentCapabilities": {
                            "loadSession": True,
                            "sessionCapabilities": {"list": {}},
                        },
                        "authMethods": [],
                        "agentInfo": {"name": "Osimos", "version": "1"},
                    }
                elif method == "session/list":
                    cwd = params.get("cwd")
                    roots = {cwd, str(self.workspace_for(Path(cwd).resolve()))} if cwd else set()
                    sessions = [
                        {
                            "sessionId": row.thread_id,
                            "cwd": row.workspace_root or str(self.front.default_root),
                            "title": row.title,
                            "updatedAt": row.updated_at,
                        }
                        for row in self.front.journal.catalog()
                        if not row.archived
                        and not row.damage
                        and (
                            not roots
                            or (row.workspace_root or str(self.front.default_root)) in roots
                        )
                    ]
                    start = int(params.get("cursor") or 0)
                    result = {"sessions": sessions[start : start + 256]}
                    if start + 256 < len(sessions):
                        result["nextCursor"] = str(start + 256)
                elif method in {"session/new", "session/load"}:
                    cwd = Path(params["cwd"]).resolve()
                    self.worktree_refused = cwd.is_relative_to(
                        (self.front.root / "state/worktrees").resolve()
                    )
                    if self.worktree_refused:
                        self.cwd = self.workspace_root = self.thread = None
                        self.session = (
                            params["sessionId"] if method == "session/load" else str(uuid4())
                        )
                        result = dict(MODELS)
                        if method == "session/new":
                            result["sessionId"] = self.session
                        await self.send(id=rid, result=result)
                        continue
                    if not cwd.is_dir():
                        self.session = self.cwd = self.workspace_root = self.thread = None
                        await self.send(
                            id=rid,
                            error={
                                "code": -32602,
                                "message": "This project folder is unavailable.",
                            },
                        )
                        continue
                    # Native and imported windows can name the same journal two ways.
                    imported = None
                    try:
                        if self.native and (
                            method == "session/new" or params["sessionId"] == self.native
                        ):
                            self.front.journal.require_available(self.native)
                            client = await self.front.client()
                            binding = f"t3:{client.environment_id}/{self.native}"
                            imported = str(uuid5(NAMESPACE_URL, "osimos:" + binding))
                            previous = str(uuid5(NAMESPACE_URL, "nocturne:" + binding))
                            journal = self.front.journal
                            journal.require_available(previous)
                            if (
                                journal.path_for_thread(previous).is_file()
                                and journal.front_thread(previous, client.environment_id)
                                == self.native
                            ):
                                imported = previous
                            self.front.journal.require_available(imported)
                        if method == "session/load":
                            self.front.journal.require_available(params["sessionId"])
                    except DamagedConversation as exc:
                        await self.send(id=rid, error={"code": -32602, "message": str(exc)})
                        continue
                    self.cwd = cwd
                    workspace = self.workspace_for(self.cwd)
                    self.workspace_root = str(workspace)
                    if method == "session/new":
                        if self.native:
                            self.session = imported
                            prior = self.front.journal.current_thread(imported)
                            if prior and prior.workspace_root == str(self.cwd):
                                self.workspace_root = prior.workspace_root
                            existing = self.front.journal.current_thread(self.native)
                            if (
                                existing
                                and self.front.journal.front_thread(
                                    self.native, client.environment_id
                                )
                                == self.native
                            ):
                                self.session = self.native
                                self.workspace_root = existing.workspace_root
                        else:
                            self.session = str(uuid4())
                        result = {**MODELS, "sessionId": self.session}
                    else:
                        transcript = self.front.journal.current_thread(params["sessionId"])
                        if (
                            transcript is None
                            and self.native
                            and params["sessionId"] == self.native
                        ):
                            transcript = self.front.journal.current_thread(imported)
                        if transcript is not None and (
                            not transcript.workspace_root
                            or Path(transcript.workspace_root)
                            in {self.cwd, workspace, repository_root(workspace)}
                        ):
                            self.thread = transcript.thread_id
                            self.session = params["sessionId"]
                            self.workspace_root = transcript.workspace_root
                            for item in transcript.messages:
                                role = item["role"]
                                if role in {"user", "assistant"} and item.get("content"):
                                    await self.update(
                                        sessionUpdate="user_message_chunk"
                                        if role == "user"
                                        else "agent_message_chunk",
                                        messageId=item["message_id"],
                                        content={"type": "text", "text": item["content"]},
                                    )
                            result = dict(MODELS)
                        else:
                            await self.send(
                                id=rid,
                                error={
                                    "code": -32602,
                                    "message": "Unknown conversation in this project.",
                                },
                            )
                            continue
                elif self.session is None or params.get("sessionId") != self.session:
                    if rid is not None:
                        await self.send(
                            id=rid, error={"code": -32602, "message": "Unknown conversation."}
                        )
                    continue
                elif method == "session/cancel":
                    await self.cancel()
                    continue
                elif method == "session/prompt":
                    if self.worktree_refused:
                        await self.text(
                            "A worktree conversation is unavailable here. "
                            "Use the project's own folder."
                        )
                        await self.send(id=rid, result={"stopReason": "refusal"})
                    elif self.turn is not None and not self.turn.done():
                        await self.send(
                            id=rid, error={"code": -32600, "message": "A turn is already running."}
                        )
                    else:
                        self.stopping = self.cancel_sent = False
                        self.turn = asyncio.create_task(self.prompt(rid, params.get("prompt", [])))
                    continue
                elif method == "session/set_model" and params.get("modelId") == "default":
                    result = {}
                else:
                    if rid is not None:
                        await self.send(
                            id=rid, error={"code": -32601, "message": "Unsupported method."}
                        )
                    continue
                await self.send(id=rid, result=result)
        finally:
            if self.turn is not None:
                if not self.turn.done():
                    await self.cancel()
                await asyncio.gather(self.turn, return_exceptions=True)

    async def prompt(self, rid, blocks):
        loop = self.front.loop
        events = asyncio.Queue()
        sink = events.put
        try:
            if (
                not self.native
                or self.cwd is None
                or not blocks
                or any(block.get("type") != "text" for block in blocks)
            ):
                raise T3Error("Open a project conversation and send a text prompt.")
            client = await self.front.client()
            projection = await client.call(
                "orchestration.getThreadProjection", {"threadId": self.native}
            )
            runs = [run for run in projection["runs"] if run["status"] not in TERMINAL]
            if len(runs) != 1 or runs[0]["providerInstanceId"] not in {"osimos", "nocturne"}:
                raise T3Error("T3 could not identify one active Osimos turn.")
            message_id = runs[0]["userMessageId"]
            self.node = runs[0].get("rootNodeId")
            message = next(m for m in projection["messages"] if m["id"] == message_id)
            if message["role"] != "user" or message.get("attachments"):
                raise T3Error("This Osimos conversation accepts text prompts.")
            self.thread = self.thread or self.session
            replay = message_id.startswith(("osimos-journal-", "nocturne-journal-"))
            if replay:
                # Display an existing answer without selecting a thread or creating a model run.
                history = self.front.journal.current_thread(self.thread)
                messages = history.messages if history else ()
                prompt_id = message_id.split("-journal-", 1)[1]
            else:
                await loop.request_snapshot(self.thread, sink, workspace_root=self.workspace_root)
                messages = (await events.get()).payload.messages
                prompt_id = self.front.journal.bind_front_prompt(
                    self.thread, client.environment_id, self.native, message_id
                )
            prior = next(
                (m for m in messages if m["message_id"] == prompt_id and m["role"] == "user"), None
            )
            if replay and (prior is None or prior["content"] != message["text"]):
                raise T3Error("The journal entry changed before T3 could display it.")
            if prior is not None:
                answer = next(
                    (
                        m
                        for m in messages
                        if m["role"] == "assistant" and m.get("run_id") == prior["run_id"]
                    ),
                    None,
                )
                state = prior.get("state")
                if answer and state in StopReason:
                    await self.text(answer.get("content", ""))
                    if state in {"end_turn", "cancelled"}:
                        await self.send(id=rid, result={"stopReason": state})
                        return
                    raise T3Error(f"The Osimos journal records this turn as {state}.")
                raise T3Error("Osimos already accepted this turn. Open its journal to review it.")
            self.run = await loop.submit(
                thread_id=self.thread, prompt_id=prompt_id, prompt=message["text"], sink=sink
            )
            self.front.last_prompt = {"id": message_id, "thread": self.thread}
            if self.stopping:
                await self.cancel()
            while True:
                envelope = await events.get()
                payload = envelope.payload
                if getattr(payload, "run_id", None) != self.run:
                    continue
                if envelope.type == "run.delta":
                    if payload.kind == "text":
                        await self.text(payload.text)
                    elif (
                        payload.kind == "event"
                        and payload.event.get("event_kind") == "boundary_card"
                    ):
                        if payload.event.get("decision") == "owner_action":
                            await self.show_card("Review the crossing in Osimos")
                        else:
                            await self.dismiss_card(client)
                elif envelope.type == "gate.open":
                    await self.show_card(MEMORY_REVIEW)
                elif envelope.type == "gate.dismiss":
                    await self.dismiss_card(client)
                elif envelope.type == "run.done":
                    await self.dismiss_card(client)
                    self.run = None
                    if payload.stop_reason not in {"cancelled", "end_turn"}:
                        raise T3Error(payload.error_message or "Osimos stopped the turn.")
                    await self.send(id=rid, result={"stopReason": payload.stop_reason})
                    break
        except (ConnectionError, asyncio.CancelledError):
            await self.cancel()
            raise
        except Exception as exc:
            await self.cancel()
            await self.send(
                id=rid,
                error={
                    "code": -32603,
                    "message": str(exc)
                    if isinstance(exc, T3Error)
                    else "Osimos could not confirm the conversation turn.",
                },
            )
        finally:
            self.run = None
            await loop.detach(sink)

    async def text(self, value):
        if value:
            await self.update(
                sessionUpdate="agent_message_chunk", content={"type": "text", "text": value}
            )

    async def show_card(self, title):
        if self.card is not None:
            return
        call_id = str(uuid4())
        self.card = call_id
        self.review_run = self.run if title == MEMORY_REVIEW else None
        self.card_answered = False
        call = {"toolCallId": call_id, "title": title, "kind": "other"}
        await self.update(sessionUpdate="tool_call", **call, status="pending")
        await self.send(
            id=call_id,
            method="elicitation/create",
            params={
                "sessionId": self.session,
                "mode": "form",
                "message": title,
                "requestedSchema": {
                    "type": "object",
                    "properties": {
                        "review": {
                            "type": "string",
                            "title": "Osimos",
                            "description": title,
                            "enum": ["Review in Osimos"],
                        }
                    },
                    "required": ["review"],
                },
            },
        )

    async def dismiss_card(self, client):
        if self.card is None:
            return
        call_id = self.card
        for _ in range(12):
            if self.card_answered:
                break
            projection = await client.call(
                "orchestration.getThreadProjection", {"threadId": self.native}
            )
            card = next(
                (
                    request
                    for request in projection["runtimeRequests"]
                    if request["kind"] == "user_input"
                    and request["nodeId"] == self.node
                    and request["status"] == "pending"
                ),
                None,
            )
            if card is not None:
                # No answers: cancel only this run's informational form after the Deck decides.
                await client.dispatch(self.native, "runtime-request.respond", requestId=card["id"])
                break
            await asyncio.sleep(0.1)
        await self.update(sessionUpdate="tool_call_update", toolCallId=call_id, status="completed")
        self.card = None
