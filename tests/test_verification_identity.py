"""PLAN M3VI / F069: verification owns both its Palace scope and local files."""

import io
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pydantic_ai.models.function import FunctionModel
from test_daemon import GateSpine, fixture_resolver, frame, receive_until
from test_memory_panel import memory_unit
from test_queue_provenance import BATCH_UID, ITEM_UID, DecisionSpine

from harness import onboarding
from harness.agent import HarnessAgent
from harness.config import HarnessSettings
from harness.daemon import create_dev_app
from harness.spine_client import QueueDecisionRequest, SpineClient, SpineClientError


def initialize(home, monkeypatch, *, verification=True):
    monkeypatch.setattr(onboarding, "ensure_browser_runtime", lambda home: home / "tools")
    monkeypatch.setattr(onboarding, "browser_runtime_is_ready", lambda home: True)
    pytest.importorskip("spine", reason="Initializes a remote Palace")
    onboarding.init_osimos(
        home=home,
        verification=verification,
        environ={"OPENROUTER_API_KEY": "test-key", "SPINE_TOKEN": "test-token"},
        remote="https://palace.example.test",
        prompt=lambda _: "test-token",
        stdout=io.StringIO(),
    )
    return onboarding.load_config(home=home)


def test_verification_daemon_cannot_list_owner_memories(tmp_path, monkeypatch):
    """PLAN M3VI / SPEC C.4: the daemon, never the browser, supplies principal scope."""
    config = initialize(tmp_path / "verification", monkeypatch)
    assert config.principal_id.startswith("osimos-verification-")
    environment = config.process_environment({"PRINCIPAL_ID": "local"})
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    settings = HarnessSettings(
        _env_file=None, chat_model="openrouter:fixture/chat", model_context_tokens=32_000
    )
    owner_memory = memory_unit(uuid4(), principal_id="local", body="Owner-only sentinel")
    corpus = [owner_memory]
    requested = []
    thread_id = str(uuid4())

    def palace(request):
        if request.url.path == "/v1/conversation-extractions/idle-cutoff":
            assert request.method == "GET"
            return httpx.Response(200, json={"cutoff": None})
        assert request.url.path in {"/v1/memory-graph/query", "/v1/memories/scores"}, (
            "unscoped Palace read"
        )
        query = json.loads(request.content)
        requested.append(query["principal_id"])
        if request.url.path == "/v1/memories/scores":
            assert str(owner_memory.memory_id) not in query["memory_ids"]
            return httpx.Response(
                200,
                json={
                    str(memory.memory_id): 0.75
                    for memory in corpus
                    if memory.principal_id == query["principal_id"]
                },
            )
        return httpx.Response(
            200,
            json={
                "as_of": datetime.now(UTC).isoformat(),
                "graph_edge_sim": 0.8,
                "nodes": [
                    {"memory": memory.model_dump(mode="json"), "revisions": []}
                    for memory in corpus
                    if memory.principal_id == query["principal_id"]
                ],
                "edges": [],
                "omitted_memory_ids": [],
            },
        )

    monkeypatch.setattr(
        "harness.daemon.SpineClient",
        lambda url, token, **kwargs: SpineClient(
            url,
            token,
            transport=httpx.MockTransport(palace),
            **kwargs,
        ),
    )

    async def unused(_messages, _info):
        yield "unused"

    app = create_dev_app(
        tmp_path,
        model_resolver_override=fixture_resolver(settings),
        settings=settings,
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=unused)),
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as socket:
        socket.send_json(frame("memory.panel.update", {"action": "refresh"}, thread_id=thread_id))
        panel, _ = receive_until(socket, "memory.panel.update")
        assert panel["payload"]["items"] == []
        graph = client.get("/v1/rack/query?resource=memory_graph&principal_id=local")
        assert graph.status_code == 200
        assert graph.json()["data"]["nodes"] == []
        assert client.get("/v1/identity").json()["principal_id"] == config.principal_id
        own_memory = memory_unit(uuid4(), principal_id=config.principal_id, body="Disposable fact")
        corpus.append(own_memory)
        socket.send_json(frame("memory.panel.update", {"action": "refresh"}, thread_id=thread_id))
        panel, _ = receive_until(socket, "memory.panel.update")
        assert [item["memory"]["memory_id"] for item in panel["payload"]["items"]] == [
            str(own_memory.memory_id),
        ]
        assert panel["payload"]["items"][0]["score"] == 0.75
        socket.send_json(
            frame(
                "memory.panel.update",
                {
                    "action": "pin",
                    "memory_id": str(owner_memory.memory_id),
                    "expected_revision": 1,
                    "pin": True,
                },
                thread_id=thread_id,
            )
        )
        refusal, _ = receive_until(socket, "memory.panel.update")
        assert refusal["payload"]["action"] == "error"
    assert requested and set(requested) == {config.principal_id}


def test_nondefault_home_env_keeps_all_daemon_files_out_of_owner_home(tmp_path, monkeypatch):
    """PLAN M3VI / ADR-016: a sourced or dotenv-loaded home must not fall back to ~/.nocturne."""
    fake_user = tmp_path / "user"
    fake_user.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_user))
    monkeypatch.delenv("OSIMOS_HOME", raising=False)
    monkeypatch.delenv("PRINCIPAL_ID", raising=False)
    config = initialize(tmp_path / "verification", monkeypatch)
    settings = HarnessSettings(
        _env_file=config.path, chat_model="openrouter:fixture/chat", model_context_tokens=32_000
    )
    assert settings.osimos_home == config.home
    assert onboarding._parse_config(config.path)["OSIMOS_HOME"] == str(config.home)

    async def unused(_messages, _info):
        yield "unused"

    app = create_dev_app(
        tmp_path,
        model_resolver_override=fixture_resolver(settings),
        settings=settings,
        spine=GateSpine(),
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=unused)),
    )
    with TestClient(app) as client:
        identity = client.get("/v1/identity").json()
        assert identity["home"] == str(config.home)
        assert "chat_key_file" not in identity
        with client.websocket_connect("/ws") as socket:
            socket.send_json(frame("prompt.submit", {"prompt": "/model openrouter:test/model"}))
            receive_until(socket, "run.done")
    assert list((config.home / "transcripts").glob("*.jsonl"))
    assert not (fake_user / ".nocturne").exists()


def test_single_key_refuses_unavailable_pins_and_explains_saved_pin_fallback(tmp_path):
    """P4 / M4MS: missing provider access is surfaced before a new conversation runs."""
    policy_file = tmp_path / "model-policies.json"
    saved = {"chat": "pinned:openrouter:vendor/model"}
    policy_file.write_text(json.dumps(saved))
    settings = HarnessSettings(
        _env_file=None,
        osimos_home=tmp_path,
        chat_model="openai:gpt-4o-mini",
        openai_api_key=SecretStr("test-key"),
        openrouter_api_key=None,
        model_policy_chat=None,
    )

    class Palace(GateSpine):
        async def restore_injection(self, thread_id, principal_id):
            return None

        async def extractor_model_policy(self, principal_id):
            return "pinned:openrouter:extractor"

        async def curator_model_policy(self, principal_id):
            return "pinned:openai:gpt-4o-mini"

    async def unused(_messages, _info):
        yield "unused"

    app = create_dev_app(
        tmp_path,
        settings=settings,
        spine=Palace(),
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=unused)),
    )
    with TestClient(app) as client:
        policies = client.get("/v1/model-policies").json()
        assert policies["policies"]["extractor"] == "pinned:openrouter:extractor"
        assert policies["policies"]["chat"] == "pinned:openai:gpt-4o-mini"
        assert "OPENROUTER_API_KEY" in policies["policy_errors"]["chat"]
        rejected = client.put("/v1/model-policies/chat", json={"policy": saved["chat"]})
        assert rejected.status_code == 422
        assert "OPENROUTER_API_KEY" in rejected.json()["detail"]
        assert json.loads(policy_file.read_text()) == saved
        accepted = client.put(
            "/v1/model-policies/chat", json={"policy": "pinned:openai:gpt-4o-mini"}
        )
        assert accepted.status_code == 200
        assert client.get("/v1/model-policies").json()["policy_errors"] == {}


def test_verification_init_refuses_existing_owner_home(tmp_path, monkeypatch):
    """SPEC D.2 113b: verification setup cannot replace an owner's identity."""
    owner = initialize(tmp_path / "owner", monkeypatch, verification=False)
    before = owner.path.read_bytes()
    with pytest.raises(onboarding.OnboardingError, match="fresh folder"):
        initialize(owner.home, monkeypatch)
    assert owner.path.read_bytes() == before


@pytest.mark.parametrize("default_name", [".nocturne", ".osimos"])
@pytest.mark.parametrize(
    "scope",
    [
        "nocturne-verification-",
        "osimos-verification-",
        "nocturne-deploy-verify-",
        "osimos-deploy-verify-",
    ],
)
def test_verification_scope_stays_out_of_default_homes(tmp_path, monkeypatch, default_name, scope):
    """SPEC D.2 113b: historical and current deploy probes belong in disposable homes."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(onboarding.OnboardingError, match="disposable folder"):
        onboarding.init_osimos(home=tmp_path / default_name, verification=True, environ={})
    settings = HarnessSettings(
        _env_file=None,
        principal_id=scope + "test",
        osimos_home=tmp_path / default_name,
    )
    with pytest.raises(ValueError, match="disposable folder"):
        create_dev_app(tmp_path, settings=settings)
    assert not (tmp_path / default_name).exists()


def test_up_and_doctor_refuse_to_adopt_a_different_running_identity(tmp_path, monkeypatch):
    """PLAN M3VI / SPEC D.2 099: port reuse must not silently open the owner's rack."""
    config = initialize(tmp_path / "verification", monkeypatch)
    monkeypatch.setattr(onboarding, "_existing_osimos", lambda _url: True)
    monkeypatch.setattr(
        onboarding.urllib.request,
        "urlopen",
        lambda *args, **kwargs: io.BytesIO(
            json.dumps(
                {
                    "principal_id": "local",
                    "home": str(tmp_path / "owner"),
                }
            ).encode()
        ),
    )
    assert onboarding._daemon_preflight(config).failures
    with pytest.raises(onboarding.OnboardingError, match="Another Osimos identity"):
        onboarding.up_osimos(home=config.home, open_browser=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", [False, True])
async def test_bound_client_refuses_foreign_queue_decisions_and_retries_own(batch):
    """PLAN M3VI / F069: a supplied queue ID cannot bypass the daemon's principal boundary."""
    principal = "nocturne-verification-queue"
    request = QueueDecisionRequest(
        decision="approve",
        approval_mode="explicit",
        actor_class="human",
        machine_id="m3vi-verification",
    )
    decisions = DecisionSpine()
    result = (
        await decisions.decide_queue_batch(BATCH_UID, request)
        if batch
        else await decisions.decide_queue_item(ITEM_UID, request)
    )
    card = result.cards[0] if batch else result.card
    card.candidate.principal_id = principal
    pending = [card.model_copy(update={"state": "pending"}).model_dump(mode="json")]
    writes = []

    def palace(http_request):
        if http_request.method == "GET":
            assert http_request.url.params["principal_id"] == principal
            return httpx.Response(200, json={"cards": pending})
        writes.append(http_request.url.path)
        pending.clear()
        return httpx.Response(200, json=result.model_dump(mode="json"))

    async with SpineClient(
        "https://palace.example.test",
        "test-token",
        principal_id=principal,
        transport=httpx.MockTransport(palace),
    ) as client:
        with pytest.raises(SpineClientError, match="does not belong"):
            if batch:
                await client.decide_queue_batch(uuid4(), request)
            else:
                await client.decide_queue_item("01ARZ3NDEKTSV4RRFFQ69G5FA0", request)
        assert writes == []
        for _ in range(2):
            received = (
                await client.decide_queue_batch(BATCH_UID, request)
                if batch
                else await client.decide_queue_item(ITEM_UID, request)
            )
            assert received == result
        assert len(writes) == 2
    async with SpineClient(
        "https://palace.example.test",
        "test-token",
        principal_id=principal,
        transport=httpx.MockTransport(palace),
    ) as restarted:
        with pytest.raises(SpineClientError, match="does not belong"):
            if batch:
                await restarted.decide_queue_batch(BATCH_UID, request)
            else:
                await restarted.decide_queue_item(ITEM_UID, request)
    assert len(writes) == 2


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.usefixtures("memory_package")
def test_foreign_queue_http_decision_is_plain_ownership_refusal(tmp_path, monkeypatch, batch):
    """F076: the principal wall refuses item and batch writes with useful copy, never a 500. M3GD
    / SPEC B.6 r14: exercised refusal: "This queue decision does not belong to this identity.
    Refresh the queue.".
    """

    def palace(request):
        assert request.method == "GET", "foreign queue decision reached the Palace write"
        return httpx.Response(200, json={"cards": []})

    monkeypatch.setattr(
        "harness.daemon.SpineClient",
        lambda url, token, **kwargs: SpineClient(
            url,
            token,
            transport=httpx.MockTransport(palace),
            **kwargs,
        ),
    )
    settings = HarnessSettings(
        _env_file=None,
        principal_id="nocturne-verification-m3st",
        osimos_home=tmp_path,
        spine_url="https://palace.example.test",
        spine_token="test-token",
    )
    app = create_dev_app(tmp_path, settings=settings)
    path = f"batches/{BATCH_UID}" if batch else ITEM_UID
    with TestClient(app) as client:
        response = client.post(
            f"/v1/approval-queue/{path}/decisions",
            json={
                "decision": "approve",
                "approval_mode": "explicit",
                "actor_class": "human",
            },
        )
    assert response.status_code == 403
    assert response.json() == {
        "detail": "This queue decision does not belong to this identity. Refresh the queue.",
    }


def test_conversation_routes_keep_history_and_owner_scope(tmp_path):
    """A-035 / A-036 require the selected conversation's evidence and principal on every route."""
    thread, empty, member, added, missed, batch = (uuid4() for _ in range(6))
    pending, delivered_then_removed = uuid4(), uuid4()
    params = {"principal_id": "another-owner"}
    owner = "viewer"
    rows = [{"thread_id": str(thread)}]

    def card(mid, band, outcome, delivered):
        return dict(memory_id=str(mid), shown_as=band, outcome=outcome, delivered=delivered)

    turns = [
        {
            "injections": [
                {
                    "cards": [
                        card(member, "injected", "cited", True),
                        card(missed, "near_miss", None, False),
                    ]
                }
            ]
        },
        {
            "injections": [
                {
                    "cards": [
                        card(added, "near_miss", "mid_thread_added", False),
                        card(pending, "pinned", None, None),
                        card(delivered_then_removed, "injected", "mid_thread_removed", True),
                        card(uuid4(), "injected", "removed:never", None),
                        card(uuid4(), "pinned", "mid_thread_removed", None),
                        card(uuid4(), "injected", "auto_exited", None),
                    ]
                }
            ]
        },
        {"injections": []},
    ]

    class Palace(GateSpine):
        async def conversations(self, principal_id, thread_id=None):
            assert principal_id == owner
            return rows if thread_id is None else turns if thread_id == thread else []

        async def memory_graph(self, request):
            assert request.principal_id == owner and request.memory_ids is not None
            return [str(mid) for mid in request.memory_ids]

        async def submit_feedback(self, request):
            assert request.principal_id == owner and request.memory_id == member
            assert request.injection_id == batch and request.signal == "mid_thread_removed"
            assert request.historical is True
            return {"ok": True}

    settings = HarnessSettings(
        _env_file=None,
        osimos_home=tmp_path,
        principal_id=owner,
        osimos_palace_mode="remote",
        openrouter_api_key=None,
        model_context_tokens=32000,
    )
    with TestClient(
        create_dev_app(
            tmp_path,
            settings=settings,
            spine=Palace(),
            model_resolver_override=fixture_resolver(settings),
        )
    ) as client:
        assert client.get("/v1/identity").json()["chat_key_file"] == str(tmp_path / "env")
        assert client.get("/v1/conversations", params=params).json() == rows
        assert client.get(f"/v1/conversations/{thread}/turns", params=params).json() == turns
        assert client.post(
            "/v1/feedback",
            json=dict(
                **params,
                memory_id=str(member),
                injection_id=str(batch),
                signal="mid_thread_removed",
            ),
        ).json() == {"ok": True}
        assert client.get(f"/v1/conversations/{thread}/graph", params=params).json() == [
            str(member),
            str(added),
            str(pending),
            str(delivered_then_removed),
        ]
        assert client.get(f"/v1/conversations/{empty}/graph", params=params).json() == []
