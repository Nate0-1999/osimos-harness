"""The separate, private T3 conversation server and its scoped browser pairing."""

import asyncio
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from uuid import NAMESPACE_URL, uuid5

import httpx

from harness.envelope import StopReason
from harness.phone_front import FRAME_PORT
from harness.t3_client import TERMINAL, T3Client, T3Error, new_id
from harness.t3_front_session import FrontSession
from harness.t3_passthrough import T3PassThrough
from harness.t3_server import T3Preparing, T3Server

BROWSER_SCOPES = (
    "orchestration:read orchestration:operate terminal:read terminal:operate "
    "filesystem:read filesystem:write source-control:write"
).split()
OUT_OF_STEP = "Out of step · open in Osimos · "


class FrontServer(T3Server):
    def _home_environment(self):
        return {"HOME": str(self.root), "OSIMOS_HOME": str(self.home)}

    def __init__(self, home, loop, journal, default_root):
        super().__init__(home)
        self.root = self.root / "front"
        self.home = home
        self.loop = loop
        self.journal = journal
        self.default_root = default_root.resolve()
        self.listener = None
        self.directory = None
        self.connections = set()
        self.sync = None
        self.syncing = asyncio.Lock()
        self.through = T3PassThrough()
        self.last_prompt = None
        self.native_threads = {}

    def _settings(self):
        # The entire inventory at the pin. No native binary discovery on this server.
        drivers = "codex claudeAgent cursor grok fx kiro muse pi opencode antigravity".split()
        instances = {
            name: {"driver": name, "enabled": False, "config": {"enabled": False}}
            for name in drivers
        }
        instances["osimos"] = {
            "driver": "acpRegistry",
            "displayName": "Osimos",
            "enabled": True,
            "config": {
                "source": "local",
                "commandPath": sys.executable,
                "commandArgs": ["-m", "harness.t3_acp", str(self.socket_path)],
            },
        }
        return {
            "providerInstances": instances,
            "defaultModelSelection": {"instanceId": "osimos", "model": "default"},
            "enableProviderUpdateChecks": False,
            "continueThreadsAfterServerUpdate": False,
            "defaultAutoPull": False,
            "promptSuggestionsEnabled": False,
            "observability": {},
        }

    async def _start(self):
        if self.sync is not None:
            self.sync.cancel()
            await asyncio.gather(self.sync, return_exceptions=True)
            self.sync = None
        self.native_threads.clear()
        if self.listener is None:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            # macOS sockaddr_un has a 104-byte path, including the terminator.
            parent = self.root if len(os.fsencode(self.root)) < 78 else None
            self.directory = tempfile.TemporaryDirectory(prefix="nt3-", dir=parent)
            self.socket_path = Path(self.directory.name) / "agent"
            self.listener = await asyncio.start_unix_server(self._session, path=self.socket_path)
        return await super()._start()

    async def _session(self, reader, writer):
        task = asyncio.current_task()
        self.connections.add(task)
        try:
            native = json.loads(await reader.readline())
            await FrontSession(self, native, reader, writer).serve()
        except (ValueError, OSError, EOFError):
            pass
        finally:
            writer.close()
            self.connections.discard(task)

    async def _authenticate(self, port, settings, env, code):
        client = T3Client(port)
        await client.authenticate(code, scopes=" ".join([*BROWSER_SCOPES, "access:write"]))
        return client

    async def browser_url(self, origin=None, route="/", *, private=False):
        client = await self.client()
        config = await client.call("server.getConfig", {})
        enabled = [row["instanceId"] for row in config["providers"] if row["enabled"]]
        if enabled != ["osimos"]:
            # WALL tool calls / SD-114: a front composer must offer only our agent.
            raise T3Error("The front server did not offer Osimos as its only agent.")
        if self.sync is None or self.sync.done():
            self.sync = asyncio.create_task(self.follow_catalog(client))
        async with httpx.AsyncClient(trust_env=False) as http:
            response = await http.post(
                client.origin + "/api/auth/pairing-token",
                headers={"Authorization": f"Bearer {client.session}"},
                json={
                    "scopes": ["orchestration:read", "orchestration:operate"]
                    if private
                    else BROWSER_SCOPES,
                    "label": "Osimos phone" if private else "Osimos conversation window",
                },
            )
        if response.status_code != 200:
            raise T3Error("T3 could not pair the conversation window.")
        return (
            (origin or client.origin)
            + route
            + "#"
            + urlencode({"token": response.json()["credential"]})
        )

    async def frame(self, page, thread, paired, picked=False, generation=None, *, private=False):
        cursor = self.last_prompt
        try:
            client = await self.client()
        except T3Preparing:
            return {"preparing": True}
        paired = paired and generation == client.generation
        async with self.syncing:
            if not private:
                await self.through.start(
                    urlsplit(client.origin).port, page, self.root / "frame-port"
                )
            row = next(
                (
                    r
                    for r in self.journal.catalog()
                    if r.thread_id == thread and not r.archived and not r.damage
                ),
                None,
            )
            if row:
                await self.sync_thread(client, row, opened=True)
            native = self.journal.front_thread(thread, client.environment_id) if row else None
        route = f"/{client.environment_id}/{quote(native, safe='')}" if native else "/"
        # Keep native T3's session cookie on the same site as its embedding page.
        origin = (
            f"https://{urlsplit(page).hostname}:{FRAME_PORT}"
            if private
            else f"http://{urlsplit(page).hostname}:{self.through.port}"
        )
        url = origin + route if paired and native else None
        if not paired:
            url = await self.browser_url(origin, route, private=private)
        return {
            "url": url,
            "bound": bool(native),
            "prompt": cursor,
            "generation": client.generation,
        }

    async def dictate(self, thread, message_id, text):
        row = next((r for r in self.journal.catalog() if r.thread_id == thread), None)
        if not row or row.archived or row.damage:
            raise T3Error("Send a message in T3 or pick a thread in Threads first.")
        client = await self.client()
        native = self.journal.front_thread(thread, client.environment_id)
        if not native:
            raise T3Error("Send a message in T3 or pick a thread in Threads first.")
        projection = await client.call("orchestration.getThreadProjection", {"threadId": native})
        prior = next((m for m in projection["messages"] if m["id"] == message_id), None)
        if prior is not None:
            if prior["role"] == "user" and prior["text"] == text:
                return
            raise T3Error("The voice message could not be confirmed.")
        await client.message(native, message_id, text, {"instanceId": "osimos", "model": "default"})

    def selected_journal(self, environment, native):
        if not self._client or self._client.environment_id != environment:
            return None
        for row in self.journal.catalog():
            if (
                not row.archived
                and not row.damage
                and self.native_threads.get(row.thread_id) == native
            ):
                return row.thread_id
        return None

    async def follow_catalog(self, client):
        """Use T3's published project and session imports while its window is available."""
        seen = {}
        while self.running:
            titles = {}
            if self.native_threads:
                try:
                    shell = await client.orchestration_get("shell")
                    titles = {t["id"]: t["title"] for t in shell["threads"]}
                except (OSError, T3Error, httpx.HTTPError, TimeoutError):
                    await asyncio.sleep(3)
                    continue
            for row in self.journal.catalog():
                stamp = (row.updated_at, titles.get(self.native_threads.get(row.thread_id)))
                if row.damage or row.archived or seen.get(row.thread_id) == stamp:
                    continue
                try:
                    async with self.syncing:
                        settled = await self.sync_thread(client, row)
                    if settled:
                        seen[row.thread_id] = stamp
                except (OSError, T3Error, httpx.HTTPError, TimeoutError) as exc:
                    logging.getLogger(__name__).warning(
                        "T3 conversation sync: %s", type(exc).__name__
                    )
            await asyncio.sleep(3)

    async def sync_thread(self, client, row, opened=False):
        history = self.journal.current_thread(row.thread_id)
        if not history:
            return True
        native = self.journal.front_thread(row.thread_id, client.environment_id)
        users = [m for m in history.messages if m["role"] == "user"]
        if not users and native is None and not opened:
            return True
        busy = bool(users) and (
            users[-1].get("state") not in StopReason or history.messages[-1]["role"] != "assistant"
        )
        if busy and native is None:
            return False
        if native is None:
            root = row.workspace_root or str(self.default_root)
            if not Path(root).is_dir():
                return True
            projects = (await client.orchestration_get("shell"))["projects"]
            project = next(
                (
                    p["id"]
                    for p in projects
                    if p["workspaceRoot"] == root and not p.get("archivedAt")
                ),
                None,
            )
            if project is None:
                project = new_id()
                await client.call(
                    "projects.mutate",
                    dict(
                        type="project.create",
                        commandId=new_id(),
                        projectId=project,
                        title=row.project_label or Path(root).name or root,
                        workspaceRoot=root,
                    ),
                )
            native = row.thread_id
            await client.call(
                "orchestration.launchThread",
                dict(
                    commandId=str(uuid5(NAMESPACE_URL, f"osimos:window:{native}")),
                    projectId=project,
                    threadId=native,
                    title=row.title,
                    generateTitle=False,
                    modelSelection={"instanceId": "osimos", "model": "default"},
                    runtimeMode="approval-required",
                    interactionMode="default",
                    workspaceStrategy={"type": "root"},
                ),
            )
            self.journal.bind_front_window(row.thread_id, client.environment_id)
        self.native_threads[row.thread_id] = native
        projection = await client.call("orchestration.getThreadProjection", {"threadId": native})
        thread = projection["thread"]
        title = thread["title"]
        old_marker = "Out of step · open in Nocturne · "
        plain_title = title.removeprefix(OUT_OF_STEP).removeprefix(old_marker)
        if thread.get("titleRenamed") and title == plain_title and title != row.title:
            self.journal.rename_thread(row.thread_id, title)
        if busy or any(r["status"] not in TERMINAL for r in projection["runs"]):
            return False
        transcript = await client.orchestration_get(f"threads/{quote(native, safe='')}/transcript")
        visible = [
            row["item"]["text"]
            for row in transcript["items"]
            if row["item"]["type"] == "user_message"
        ]
        if visible != [m["content"] for m in users[: len(visible)]]:
            if not title.startswith(OUT_OF_STEP):
                await client.dispatch(
                    native, "thread.metadata.update", title=OUT_OF_STEP + plain_title
                )
            return True  # follow_catalog waits for the next journal change.
        if title != plain_title:
            await client.dispatch(native, "thread.metadata.update", title=plain_title)
        if len(visible) < len(users):
            prompt = users[len(visible)]
            if prompt.get("state") not in StopReason:
                return False
            # ACP sees the original journal ID and replays the settled answer without a run.
            await client.message(
                native,
                "osimos-journal-" + prompt["message_id"],
                prompt["content"],
                {"instanceId": "osimos", "model": "default"},
            )
            return False
        return True

    async def close(self):
        await self.through.close()
        if self.sync is not None:
            self.sync.cancel()
            await asyncio.gather(self.sync, return_exceptions=True)
            self.sync = None
        try:
            await super().close()
        finally:
            if self.listener is not None:
                self.listener.close()
                await self.listener.wait_closed()
                self.listener = None
            tasks = list(self.connections)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.directory is not None:
                self.directory.cleanup()
                self.directory = None
