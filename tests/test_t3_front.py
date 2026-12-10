import asyncio
import json
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
import pytest

from harness.t3_client import T3Error
from harness.t3_front import FrontServer
from harness.t3_front_session import FrontSession
from harness.transcript import TranscriptJournal


@pytest.mark.asyncio
async def test_first_frame_opens_the_empty_workspace_thread(tmp_path):
    """ADR-018 / SD-191: first launch must pair directly into a usable native conversation."""
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context("first", "project")
    front = FrontServer(tmp_path, None, journal, tmp_path)
    client = SimpleNamespace(
        generation="one",
        environment_id="local",
        origin="http://localhost:19001",
        orchestration_get=AsyncMock(side_effect=[{"projects": []}, {"items": []}]),
        call=AsyncMock(side_effect=[{}, {}, {"thread": {"title": "New thread"}, "runs": []}]),
    )
    front.client = AsyncMock(return_value=client)
    front.through.start = AsyncMock()
    front.browser_url = AsyncMock()
    frame = await front.frame("http://localhost:19000", "first", False)
    assert frame["bound"] and front.browser_url.await_args.args[1] == "/local/first"
    assert not journal.read_messages("first")


@pytest.mark.asyncio
async def test_memory_card_acknowledgement_requests_the_same_threads_review(tmp_path):
    """SPEC C.6 / SD-191: the native button brings the waiting review forward without consenting."""
    front = FrontServer(tmp_path, AsyncMock(), TranscriptJournal(tmp_path / "journal"), tmp_path)
    reader = asyncio.StreamReader()
    session = FrontSession(front, "native", reader, None)
    session.thread, session.run = "thread", "run"
    session.send = AsyncMock()
    await session.show_card("Review the memories in Osimos")
    reply = {
        "id": session.card,
        "result": {"action": "accept", "content": {"review": "Review in Osimos"}},
    }
    reader.feed_data(json.dumps(reply).encode() + b"\n")
    reader.feed_eof()
    await session.serve()
    assert front.last_prompt == {"id": session.card, "thread": "thread", "review": "run"}
    assert not front.loop.mock_calls


@pytest.mark.asyncio
async def test_only_a_native_rename_replaces_the_catalog_title(tmp_path):
    """P4 / SD-191: a sidebar rename survives restart without copying a native placeholder."""
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_thread_context("thread", "project")
    journal.bind_front_window("thread", "env")
    projection = {"thread": {"title": "Native placeholder"}, "runs": []}
    client = SimpleNamespace(
        environment_id="env",
        call=AsyncMock(return_value=projection),
        orchestration_get=AsyncMock(return_value={"items": []}),
    )
    front = FrontServer(tmp_path, None, journal, tmp_path)
    await front.sync_thread(client, journal.catalog()[0])
    assert journal.catalog()[0].title == "New thread"
    projection["thread"] = {"title": "Marble notebook", "titleRenamed": True}
    await front.sync_thread(client, journal.catalog()[0])
    assert TranscriptJournal(tmp_path / "journal").catalog()[0].title == "Marble notebook"


@pytest.mark.asyncio
async def test_private_frame_uses_a_separate_chat_grant(tmp_path, monkeypatch):
    """ADR-018 / SD-171: a phone can ask Harness to edit, never operate the filesystem directly."""
    from harness.t3_client import T3Client

    front = FrontServer(tmp_path, None, TranscriptJournal(tmp_path / "journal"), tmp_path)
    client = T3Client(19801)
    client.call = AsyncMock(return_value={"providers": [{"enabled": True, "instanceId": "osimos"}]})
    front.client = AsyncMock(return_value=client)
    issue = AsyncMock(return_value=httpx.Response(200, json={"credential": "fixture"}))
    monkeypatch.setattr(httpx.AsyncClient, "post", issue)
    try:
        frame = await front.frame("https://studio.example.test", None, False, private=True)
        assert frame["url"].startswith("https://studio.example.test:8443/#")
        assert set(issue.await_args.kwargs["json"]["scopes"]) == {
            "orchestration:read",
            "orchestration:operate",
        }
        await front.browser_url()
        assert "filesystem:write" in issue.await_args.kwargs["json"]["scopes"]
    finally:
        await front.close()


@pytest.mark.asyncio
async def test_private_thread_reuses_pairing_within_the_native_generation(tmp_path):
    """ADR-018: reopening a bound thread must reuse the phone's current chat grant."""
    from harness.t3_client import T3Client

    journal = TranscriptJournal(tmp_path / "journal")
    front = FrontServer(tmp_path, None, journal, tmp_path)
    client = T3Client(19801)
    client.environment_id = "environment"
    front.client = AsyncMock(return_value=client)
    front.browser_url = AsyncMock(return_value="new-private-pair")
    front.sync_thread = AsyncMock()
    journal.append_message("one", {"message_id": "first"}, parent_id=None)
    journal.bind_front_window("one", "environment")
    for paired, generation in ((False, None), (True, "previous-generation")):
        result = await front.frame(
            "https://studio.example.test", "one", paired, generation=generation, private=True
        )
        assert result["url"] == "new-private-pair"
    for _ in range(2):
        result = await front.frame(
            "https://studio.example.test", "one", True, generation=client.generation, private=True
        )
        assert result["url"] == "https://studio.example.test:8443/environment/one"
    assert front.browser_url.await_count == 2


@pytest.mark.asyncio
async def test_phone_page_continues_a_bound_thread_with_the_harness_file_tool(
    tmp_path, monkeypatch
):
    """ADR-018 / SD-133: a phone chat edits the computer's project through Harness."""
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from harness.agent import HarnessAgent
    from harness.config import HarnessSettings
    from harness.daemon import create_dev_app
    from harness.model_policy import ModelPolicyResolver
    from harness.private_link import PrivateEntry
    from harness.t3_client import T3Client

    home, project = tmp_path / "home", tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("OSIMOS_HOME", str(home))
    file = project / "status.txt"
    file.write_text("Pending.\n")
    (tmp_path / "index.html").write_text("<html></html>")
    thread = str(uuid4())
    question = "Change Pending. in status.txt to Cedar."
    calls = []

    async def recorded(messages, info):
        if not calls:
            assert question in str(messages)
            assert "edit" in [tool.name for tool in info.function_tools]
            calls.append("edit")
            args = {"path": "status.txt", "edits": [{"old_text": "Pending.", "new_text": "Cedar."}]}
            yield {
                0: DeltaToolCall(name="edit", json_args=json.dumps(args), tool_call_id="edit-one")
            }
        else:
            yield "Changed status.txt."

    settings = HarnessSettings(
        _env_file=None,
        osimos_palace_mode="standalone",
        machine_id="phone-test",
        chat_model="local:recorded",
        model_policy_chat="pinned:local:recorded",
    )
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=recorded)),
        model_resolver_override=ModelPolicyResolver(
            policy=settings.effective_model_policy_chat,
            static_model=settings.chat_model,
            static_context_tokens=32768,
            catalog=None,
        ),
    )
    front = app.state.t3_front
    client = T3Client(19001)
    client.environment_id = "local"
    projection = {
        "runs": [
            {"status": "running", "providerInstanceId": "osimos", "userMessageId": "from-phone"}
        ],
        "messages": [{"id": "from-phone", "role": "user", "text": question}],
    }
    client.call = AsyncMock(return_value=projection)
    front.client = AsyncMock(return_value=client)
    front.sync_thread = AsyncMock()
    front.browser_url = AsyncMock(return_value="unexpected-new-pairing")
    await front.loop.request_snapshot(thread, AsyncMock(), workspace_root=str(project))
    front.journal.bind_front_window(thread, client.environment_id)
    origin = "https://phone.example.test"
    proof = "p" * 48
    (home / "private-origin").write_text(origin)
    (home / "private-device-proof.sha256").write_text(sha256(proof.encode()).hexdigest())
    transport = httpx.ASGITransport(app=PrivateEntry(app, home), client=("127.0.0.1", 51001))
    async with httpx.AsyncClient(
        transport=transport, base_url=origin, headers={"x-osimos-device-proof": proof}
    ) as phone:
        assert 'data-private-phone="on"' in (await phone.get("/")).text
        route = "/v1/t3/front/frame"
        assert (
            await phone.post(route, headers={"origin": "https://elsewhere.example"})
        ).status_code == 403
        frame = await phone.post(
            route,
            params={"thread": thread, "paired": "true", "generation": client.generation},
            headers={"origin": origin},
        )
        native = urlsplit(frame.json()["url"])
        assert (native.port, native.path, native.fragment) == (8443, "/local/" + thread, "")
    # T3 delivers the prompt on the selected native thread over its local agent protocol.
    session = FrontSession(front, native.path.split("/")[-1], None, None)
    session.session, session.cwd, session.workspace_root = thread, project, str(project)
    session.send = AsyncMock()
    await asyncio.wait_for(session.prompt(1, [{"type": "text", "text": question}]), 10)
    assert session.send.await_args.kwargs == {"id": 1, "result": {"stopReason": "end_turn"}}
    assert calls == ["edit"] and file.read_text() == "Cedar.\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["session/new", "session/load"])
@pytest.mark.parametrize("exists", [False, True])
async def test_native_worktree_cannot_create_a_journal_or_start_a_turn(tmp_path, method, exists):
    """ADR-018: a T3-managed worktree, even after removal, cannot take over the project edit."""
    journal = TranscriptJournal(tmp_path / "journal")
    front = SimpleNamespace(
        root=tmp_path,
        journal=journal,
        loop=AsyncMock(),
        client=AsyncMock(return_value=SimpleNamespace(environment_id="local")),
    )
    path = tmp_path / "state/worktrees/temporary"
    if exists:
        path.mkdir(parents=True)
    reader = asyncio.StreamReader()
    reader.feed_data(
        json.dumps(
            {"id": 1, "method": method, "params": {"cwd": str(path), "sessionId": "native"}}
        ).encode()
        + b"\n"
    )
    session = FrontSession(front, "native", reader, None)

    async def reply(**fields):
        if fields.get("id") == 1:
            sid = fields["result"].get("sessionId", "native")
            reader.feed_data(
                json.dumps(
                    {
                        "id": 2,
                        "method": "session/prompt",
                        "params": {"sessionId": sid, "prompt": []},
                    }
                ).encode()
                + b"\n"
            )
            reader.feed_eof()

    session.send = AsyncMock(side_effect=reply)
    await session.serve()
    assert session.send.await_args.kwargs["result"]["stopReason"] == "refusal"
    front.loop.submit.assert_not_awaited()
    assert not journal.catalog()


@pytest.mark.asyncio
async def test_voice_refuses_an_unknown_journal_before_opening_the_front(tmp_path):
    """ADR-018: dictation needs a known thread so speech reaches the selected conversation."""
    front = FrontServer(tmp_path, None, TranscriptJournal(tmp_path / "journal"), tmp_path)
    front.client = AsyncMock()
    with pytest.raises(T3Error, match="pick a thread in Threads first"):
        await front.dictate("missing", "speech-id", "A spoken prompt")
    front.client.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("imported", [False, True])
async def test_t3_cannot_recreate_or_load_damaged_session(tmp_path, imported, monkeypatch):
    """A-121: a native or imported T3 identity cannot open new work over damaged history."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    native = "orchard"
    damaged = str(uuid5(NAMESPACE_URL, f"nocturne:t3:environment/{native}")) if imported else native
    journal.append_message(damaged, {"message_id": "leaf"}, parent_id="missing")
    journal.append_message("healthy", {"message_id": "first"}, parent_id=None)
    assert journal.has_local_history()
    path = journal.path_for_thread(damaged)
    before = path.read_bytes()
    params = {"sessionId": native, "cwd": str(tmp_path)}
    requests = [
        json.dumps({"id": i, "method": method, "params": params}).encode()
        for i, method in enumerate(
            ("session/list", "session/new", "session/load", "session/prompt")
        )
    ]
    front = SimpleNamespace(
        journal=journal,
        root=tmp_path / "t3" / "front",
        default_root=tmp_path,
        loop=AsyncMock(),
        client=AsyncMock(return_value=SimpleNamespace(environment_id="environment")),
    )
    session = FrontSession(
        front, native, SimpleNamespace(readline=AsyncMock(side_effect=[*requests, b""])), None
    )
    session.send = AsyncMock()
    await session.serve()
    listing, new, load, prompt = [call.kwargs for call in session.send.await_args_list]
    assert [row["sessionId"] for row in listing["result"]["sessions"]] == ["healthy"]
    assert all("verified backup" in reply["error"]["message"] for reply in (new, load))
    assert "error" in prompt
    front.loop.submit.assert_not_awaited()
    front.running = True
    front.native_threads = {}
    front.syncing = asyncio.Lock()
    front.sync_thread = AsyncMock(return_value=True)

    async def finish_pass(_interval):
        front.running = False

    monkeypatch.setattr("harness.t3_front.asyncio.sleep", finish_pass)
    await FrontServer.follow_catalog(front, None)
    assert [args.args[1].thread_id for args in front.sync_thread.await_args_list] == ["healthy"]
    assert path.read_bytes() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("brand", ["osimos", "nocturne"])
@pytest.mark.parametrize("text,expected", [("Earlier", "end_turn"), ("Changed", "error")])
async def test_retry_of_mirrored_message_never_runs_or_bills_the_prompt_again(
    tmp_path, text, expected, brand
):
    """P4 / SD-114: a retried cross-window history copy cannot submit a second paid turn."""
    journal = TranscriptJournal(tmp_path)
    journal.append_message(
        "thread",
        {
            "role": "user",
            "message_id": "prompt",
            "content": "Earlier",
            "state": "end_turn",
            "run_id": "run",
        },
        parent_id=None,
    )
    journal.append_message(
        "thread",
        {
            "role": "assistant",
            "message_id": "answer",
            "content": "Settled",
            "partial": False,
            "run_id": "run",
        },
        parent_id="prompt",
    )
    message_id = f"{brand}-journal-prompt"
    client = SimpleNamespace(
        call=AsyncMock(
            return_value={
                "runs": [
                    {
                        "status": "running",
                        "providerInstanceId": brand,
                        "userMessageId": message_id,
                    }
                ],
                "messages": [{"id": message_id, "role": "user", "text": text}],
            }
        )
    )
    loop = AsyncMock()
    session = FrontSession(
        SimpleNamespace(client=AsyncMock(return_value=client), loop=loop, journal=journal),
        "thread",
        None,
        None,
    )
    session.session, session.cwd = "thread", tmp_path
    session.send, session.text = AsyncMock(), AsyncMock()
    await session.prompt(7, [{"type": "text", "text": text}])
    loop.submit.assert_not_awaited()
    loop.request_snapshot.assert_not_awaited()
    if expected == "end_turn":
        session.text.assert_awaited_once_with("Settled")
        session.send.assert_awaited_once_with(id=7, result={"stopReason": "end_turn"})
    else:
        assert "error" in session.send.await_args.kwargs
        session.text.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("keep", [0, 1])
async def test_rewind_marks_front_list_once_and_waits_for_a_journal_change(tmp_path, keep):
    """P4 / SD-114: a stale window must identify itself and stop fetching an abandoned branch."""
    from harness.t3_front import OUT_OF_STEP, FrontServer

    journal = TranscriptJournal(tmp_path)
    parent = None
    for index in range(2):
        for role in ("user", "assistant"):
            message_id = f"{role}-{index}"
            journal.append_message(
                "thread",
                dict(
                    role=role,
                    message_id=message_id,
                    content=message_id,
                    state="end_turn",
                    run_id=f"run-{index}",
                ),
                parent_id=parent,
            )
            parent = message_id
    journal.bind_front_window("thread", "env")
    journal.rewind("thread", "assistant-0" if keep else None)
    projection = dict(
        thread={"title": "My conversation"},
        runs=[],
        messages=[{"role": "user", "text": f"user-{i}"} for i in range(2)],
    )
    client = SimpleNamespace(
        environment_id="env",
        call=AsyncMock(return_value=projection),
        orchestration_get=AsyncMock(
            return_value={
                "items": [{"item": {"type": "user_message", "text": f"user-{i}"}} for i in range(2)]
            }
        ),
        dispatch=AsyncMock(),
    )
    front = FrontServer(tmp_path, None, journal, tmp_path)
    row = journal.catalog()[0]
    assert await front.sync_thread(client, row)
    client.dispatch.assert_awaited_once_with(
        "thread", "thread.metadata.update", title=OUT_OF_STEP + "My conversation"
    )
    projection["thread"]["title"] = OUT_OF_STEP + "My conversation"
    assert await front.sync_thread(client, row)
    client.dispatch.assert_awaited_once()


@pytest.mark.asyncio
async def test_sync_continues_from_full_transcript_when_projection_drops_old_turns(tmp_path):
    """P4 / SD-114: a short projection must not skip or duplicate a journal prompt."""
    from harness.t3_front import FrontServer

    users = [
        dict(role="user", message_id=str(i), content=f"Prompt {i}", state="end_turn")
        for i in range(12)
    ]
    history = SimpleNamespace(messages=[*users, {"role": "assistant"}])
    journal = SimpleNamespace(current_thread=lambda _: history, front_thread=lambda *_: "thread")
    previous = [dict(role="user", text=m["content"]) for m in users[:-1]]
    client = SimpleNamespace(
        environment_id="env",
        call=AsyncMock(
            return_value=dict(thread={"title": "Long conversation"}, runs=[], messages=previous[1:])
        ),
        orchestration_get=AsyncMock(
            return_value={
                "items": [{"item": {"type": "user_message", "text": m["text"]}} for m in previous]
            }
        ),
        message=AsyncMock(),
        dispatch=AsyncMock(),
    )
    front = FrontServer(tmp_path, None, journal, tmp_path)
    assert not await front.sync_thread(client, SimpleNamespace(thread_id="thread"))
    client.dispatch.assert_not_awaited()
    client.message.assert_awaited_once_with(
        "thread", "osimos-journal-11", "Prompt 11", {"instanceId": "osimos", "model": "default"}
    )


@pytest.mark.asyncio
async def test_healthy_load_in_damaged_native_window(tmp_path):
    """A-121: loading a different healthy session only consults the requested journal."""
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message("orchard", {"message_id": "bad"}, parent_id="lost")
    journal.append_message(
        "garden", {"message_id": "u", "role": "user", "content": "Garden"}, parent_id=None
    )
    journal.has_local_history()
    request = json.dumps(
        {"id": 3, "method": "session/load", "params": {"sessionId": "garden", "cwd": str(tmp_path)}}
    ).encode()
    front = FrontServer(tmp_path, AsyncMock(), journal, tmp_path)
    front.client = AsyncMock()
    session = FrontSession(
        front, "orchard", SimpleNamespace(readline=AsyncMock(side_effect=[request, b""])), None
    )
    session.send = AsyncMock()
    await session.serve()
    assert session.thread == "garden"
    assert session.send.await_args_list[0].kwargs["params"]["update"]["content"]["text"] == "Garden"
    front.client.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("settled", [False, True])
async def test_native_window_reopens_its_recorded_binding_or_mints_an_osimos_id(tmp_path, settled):
    """M8ON / A-095: a renamed front must keep an imported native window on its own journal."""
    journal = TranscriptJournal(tmp_path / "journal")
    native = "native-thread"
    suffix = f"t3:environment/{native}"
    previous = str(uuid5(NAMESPACE_URL, "nocturne:" + suffix))
    if settled:
        journal.bind_front_prompt(previous, "environment", native, "native-message")
        journal.append_message(
            previous, {"message_id": "u", "role": "user", "content": "Saved"}, parent_id=None
        )
    method = "session/load" if settled else "session/new"
    request = json.dumps(
        {"id": 1, "method": method, "params": {"sessionId": native, "cwd": str(tmp_path)}}
    ).encode()
    front = FrontServer(tmp_path, None, journal, tmp_path)
    front.client = AsyncMock(return_value=SimpleNamespace(environment_id="environment"))
    session = FrontSession(
        front, native, SimpleNamespace(readline=AsyncMock(side_effect=[request, b""])), None
    )
    session.send = AsyncMock()
    await session.serve()
    model = session.send.await_args.kwargs["result"]["models"]
    assert model["availableModels"] == [{"modelId": "default", "name": "Osimos picks the model"}]
    if settled:
        assert session.thread == previous
        assert (
            session.send.await_args_list[0].kwargs["params"]["update"]["content"]["text"] == "Saved"
        )
    else:
        assert session.session == str(uuid5(NAMESPACE_URL, "osimos:" + suffix))


@pytest.mark.asyncio
async def test_no_project_native_sessions_share_a_workspace_but_named_folders_keep_theirs(tmp_path):
    """SPEC C.3: projectless chats share memories while named projects keep their own scope."""
    front = FrontServer(tmp_path, None, TranscriptJournal(tmp_path / "journal"), tmp_path)
    front.client = AsyncMock(return_value=SimpleNamespace(environment_id="environment"))
    shared = front.root / "workspace"
    scratch = front.root / "state" / "scratch"
    named = tmp_path / "elsewhere" / "scratch" / "named"
    for cwd, workspace in [
        (scratch / "2026-12-05-first", shared),
        (scratch / "2026-12-05-next", shared),
        (named, named),
    ]:
        cwd.mkdir(parents=True)
        request = {"id": 1, "method": "session/new", "params": {"cwd": str(cwd)}}
        session = FrontSession(
            front,
            cwd.name,
            SimpleNamespace(readline=AsyncMock(side_effect=[json.dumps(request).encode(), b""])),
            None,
        )
        session.send = AsyncMock()
        await session.serve()
        assert session.workspace_root == str(workspace)


@pytest.mark.asyncio
async def test_frame_pairs_again_after_the_local_front_restarts(tmp_path):
    """ADR-018: the chat frame needs a fresh pairing when its local T3 server restarts."""
    front = FrontServer(tmp_path, None, TranscriptJournal(tmp_path / "journal"), tmp_path)
    from harness.t3_client import T3Client

    first, second = T3Client(19101), T3Client(19101)
    front.client = AsyncMock(side_effect=[first, second, second, second])
    front.through.port = 19102
    front.through.start = AsyncMock()
    front.browser_url = AsyncMock(return_value="local-pairing-url")
    before = await front.frame("http://localhost:19100", None, False)
    assert front.browser_url.await_args.args[0] == "http://localhost:19102"
    legacy = await front.frame("http://localhost:19100", None, True)
    assert legacy["url"] == "local-pairing-url"
    restarted = await front.frame(
        "http://localhost:19100", None, True, generation=before["generation"]
    )
    assert restarted["url"] == "local-pairing-url"
    assert restarted["generation"] != before["generation"]
    current = await front.frame(
        "http://localhost:19100", None, True, generation=restarted["generation"]
    )
    assert current["url"] is None
    assert front.browser_url.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "answer", "expected"),
    [
        ("GET", b"403 Forbidden\r\nContent-Length: 4\r\n\r\nStop", b"Stop"),
        (
            "GET",
            b"200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\nX-End: ok\r\n\r\n",
            b"3\r\nabc\r\n0\r\nX-End: ok\r\n\r\n",
        ),
        ("HEAD", b"200 OK\r\nContent-Length: 70\r\n\r\n", b""),
        ("GET", b"204 No Content\r\n\r\n", b""),
        ("GET", b"304 Not Modified\r\nContent-Length: 70\r\n\r\n", b""),
        ("GET", b"103 Early Hints\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nend", b"end"),
    ],
)
async def test_front_relays_framed_responses_on_localhost(monkeypatch, method, answer, expected):
    """ADR-018: the chat frame needs complete HTTP replies even when T3 keeps the socket open."""
    from unittest.mock import Mock

    from harness.t3_passthrough import T3PassThrough

    relay = T3PassThrough()
    relay.port = 19100
    relay.page = "http://localhost:19101"
    request = asyncio.StreamReader()
    request.feed_data(
        f"{method} / HTTP/1.1\r\nHost: localhost:19100\r\nConnection: Upgrade\r\n\r\n".encode()
    )
    response = asyncio.StreamReader()
    response.feed_data(b"HTTP/1.1 " + answer)
    upstream = Mock(drain=AsyncMock())
    downstream = Mock(drain=AsyncMock())
    monkeypatch.setattr(asyncio, "open_connection", AsyncMock(return_value=(response, upstream)))
    await asyncio.wait_for(relay._relay(request, downstream), 1)
    wire = b"".join(call.args[0] for call in downstream.write.call_args_list)
    assert wire.startswith(b"HTTP/1.1 " + answer.split(b"\r\n")[0])
    if answer.startswith(b"103"):
        wire = wire.split(b"\r\n\r\n", 1)[1]
        assert wire.startswith(b"HTTP/1.1 200 OK\r\n")
    assert wire.split(b"\r\n\r\n", 1)[1] == expected


def test_frame_allows_both_local_spellings_when_the_daemon_has_two_windows():
    """ADR-015: both local names on the daemon's port must be able to host the T3 frame."""
    from harness.t3_passthrough import hosting_answer

    for page in ("http://127.0.0.1:19101", "http://localhost:19101"):
        headers = dict(hosting_answer([], page))
        ancestors, connections = headers[b"Content-Security-Policy"].split(b"; ")
        assert set(ancestors.split()) == {
            b"frame-ancestors",
            b"http://127.0.0.1:19101",
            b"http://localhost:19101",
        }
        assert connections == b"connect-src 'self'"
