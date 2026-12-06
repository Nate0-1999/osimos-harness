from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelRequest
from pydantic_ai.models.function import FunctionModel
from starlette.websockets import WebSocketDisconnect
from vitals_fixture import vitals_payload

from harness.agent import HarnessAgent
from harness.config import HarnessSettings
from harness.daemon import EnvelopeSender, _build_web, create_app, create_dev_app
from harness.envelope import Envelope, EnvelopeFactory, ImageInput, MessageType, StopReason
from harness.memory_panel import EMPTY_MEMORY_BLOCK
from harness.model_policy import ModelPolicyResolver, ThreadModelResolution
from harness.run_loop import RunLoop
from harness.run_protocol import RunEmitter, TurnOutcome, UsageSnapshot
from harness.spine_client import (
    ActivateScorerConfigRequest,
    FeedbackRequest,
    FeedbackResponse,
    FeedbackSignal,
    InjectCommitRequest,
    InjectCommitResponse,
    InjectPrepareRequest,
    InjectPrepareResponse,
    ListMemoriesParams,
    MemoryAllocation,
    MemoryFeatures,
    MemoryGraphQuery,
    MemoryGraphSnapshot,
    MemoryKind,
    MemoryStatus,
    MemoryUnit,
    PagedMemoryListResponse,
    ProblemDetail,
    RackScorerAuditionRequest,
    RackScorerForceRequest,
    RackScorerSimulationRequest,
    RetrainResponse,
    ScoredMemoryCard,
    ScorerAuditionResponse,
    ScorerConfigurationView,
    ScorerSimulationResponse,
    SpendEventsRequest,
    SpendEventsResponse,
    SpendTableSnapshot,
    SpineProblemError,
    SpineResponseError,
    SpineTransportError,
    VitalsSnapshot,
)
from harness.transcript import TranscriptJournal


@pytest.fixture(autouse=True)
def scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F170: six dev-app tests opened the owner's ~/.nocturne/visualization.sqlite3; every
    test here starts in a scratch home unless it names its own."""
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path / "scratch-home"))


PROMPT_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
SECOND_PROMPT_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAW"
CANCEL_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAX"
SNAPSHOT_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAY"
INJECTION_ID = "32345678-1234-5678-1234-567812345678"


def memory_allocation() -> MemoryAllocation:
    return MemoryAllocation(
        memory_context_share=0.10,
        share_tokens=100,
        regular_tokens=0,
        pinned_tokens=0,
        total_tokens=0,
        pinned_overflow_tokens=0,
    )


def vitals_snapshot() -> VitalsSnapshot:
    return VitalsSnapshot.model_validate(vitals_payload())


def spend_table_snapshot() -> SpendTableSnapshot:
    metrics = {
        "input_tokens": "1200.5",
        "kv_cache_tokens": "400",
        "reasoning_tokens": "72",
        "output_tokens": "180",
        "total_usd": "0.042500000000",
        "total_receipt_lines": 4,
        "total_unpriced_lines": 0,
        "spend_per_hour_usd": "0.012500000000",
        "hourly_receipt_lines": 2,
        "hourly_unpriced_lines": 0,
    }
    return SpendTableSnapshot.model_validate(
        {
            "as_of": "2026-08-31T17:00:00Z",
            "window_minutes": 60,
            "threads": [
                {
                    "thread_id": "22345678-1234-5678-1234-567812345678",
                    "models": [{"model": "openai/gpt-5.4", **metrics}],
                    **metrics,
                }
            ],
            "purposes": [{"purpose": "embedding", "label": "Embeddings", **metrics}],
        }
    )


def valid_envelope() -> dict[str, object]:
    return {
        "v": 1,
        "id": PROMPT_ID,
        "ts": "2026-07-17T12:00:00Z",
        "machine_id": "machine-1",
        "agent_id": "agent-1",
        "thread_id": "thread-1",
        "type": "prompt.submit",
        "payload": {"prompt": "hello"},
    }


def test_attunement_tie_pick_is_durably_journaled(tmp_path: Path) -> None:
    """SPEC D.2 138-139: an equal-distance pick is durable owner evidence."""

    journal = TranscriptJournal(tmp_path / "transcripts")
    factory = EnvelopeFactory(machine_id="daemon-test")
    loop = RunLoop(CancellableRunner(), factory, transcript_journal=journal)
    thread_id = "22345678-1234-5678-1234-567812345678"
    body = {
        "thread_id": thread_id,
        "consumer_instance_id": "context_bars:2",
        "source_instance_id": "chat:2",
        "target": {
            "kind": "thread",
            "id": thread_id,
            "name": "Second thread",
            "thread_ids": [thread_id],
            "source_instance_id": "chat:2",
        },
        "tied_source_instance_ids": ["chat", "chat:2"],
        "layout_signature": "layout-v4-proof",
    }

    with TestClient(
        create_app(tmp_path / "missing-web", run_loop=loop, envelope_factory=factory)
    ) as client:
        response = client.post("/v1/rack/attunement-picks", json=body)

    assert response.status_code == 200
    assert response.json()["type"] == "rack.attunement.pick"
    rows = [
        json.loads(line)
        for line in journal.path_for_thread(thread_id).read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 1
    assert rows[0]["version"] == 1
    assert rows[0]["record_type"] == "event"
    assert rows[0]["thread_id"] == thread_id
    assert rows[0]["event"] == response.json()


def fixture_resolver(settings):
    return ModelPolicyResolver(
        policy=settings.effective_model_policy_chat,
        static_model=settings.chat_model,
        static_context_tokens=settings.model_context_tokens,
        catalog=None,
    )


def png_input(data: bytes = b"\x89PNG\r\n\x1a\ndaemon-image") -> ImageInput:
    return ImageInput(
        kind="image",
        media_type="image/png",
        data_base64=base64.b64encode(data).decode("ascii"),
    )


def frame(
    message_type: str,
    payload: object,
    *,
    message_id: str = PROMPT_ID,
    thread_id: str | None = "thread-1",
) -> dict[str, object]:
    message = {
        **valid_envelope(),
        "id": message_id,
        "type": message_type,
        "payload": payload,
    }
    if thread_id is None:
        message.pop("thread_id")
    else:
        message["thread_id"] = thread_id
    return message


def envelope_with_raw_payload(payload: str) -> str:
    raw = json.dumps({**valid_envelope(), "payload": None})
    return raw.replace('"payload": null', f'"payload": {payload}', 1)


def receive_until(websocket, message_type: str) -> tuple[dict[str, object], list[str]]:
    seen: list[str] = []
    for _ in range(12):
        message = websocket.receive_json()
        seen.append(message["type"])
        if message["type"] == message_type:
            return message, seen
    raise AssertionError(f"did not receive {message_type}; saw {seen}")


class CancellableRunner:
    def __init__(self, *, cleanup_delay: float = 0) -> None:
        self.cleanup_delay = cleanup_delay
        self.calls: list[str] = []

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        del thread_id, model_resolution
        self.calls.append(prompt)
        if prompt != "first":
            await emit.text(f"answer:{prompt}")
            return TurnOutcome(
                StopReason.END_TURN,
                (*message_history, f"{prompt}:done"),
                UsageSnapshot(1, 2, 3),
            )

        await emit.text("kept partial")
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            if self.cleanup_delay:
                await asyncio.sleep(self.cleanup_delay)
            return TurnOutcome(
                StopReason.CANCELLED,
                (*message_history, "first:cancelled-tool"),
                UsageSnapshot(1, 2, 1),
            )


class FailingPrepareSpine:
    def __init__(self) -> None:
        self.prepare_requests: list[InjectPrepareRequest] = []

    async def prepare_injection(self, request: InjectPrepareRequest) -> InjectPrepareResponse:
        self.prepare_requests.append(request)
        raise SpineTransportError

    async def aclose(self) -> None:
        pass

    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        return SpendEventsResponse(accepted=len(request.events))

    async def spend_table(self, thread_ids: list[UUID] | None = None) -> None:
        return None  # an older Palace: the model browser offers no budget card


class GateSpine:
    def __init__(self) -> None:
        self.prepare_requests: list[InjectPrepareRequest] = []
        self.commit_requests: list[InjectCommitRequest] = []
        self.activation_requests: list[tuple[str, ActivateScorerConfigRequest]] = []
        self.retrain_requests = 0
        self.vitals_requests = 0
        self.closed = False
        self.near_misses: list[ScoredMemoryCard] = []

    async def prepare_injection(self, request: InjectPrepareRequest) -> InjectPrepareResponse:
        self.prepare_requests.append(request)
        return InjectPrepareResponse(
            injection_id=UUID(INJECTION_ID),
            snapshot_ts=datetime(2026, 7, 21, 12, tzinfo=UTC),
            scorer_version="m1-v1",
            injected=[],
            near_misses=self.near_misses,
            final_block=None,
            memory_allocation=memory_allocation(),
        )

    async def commit_injection(self, request: InjectCommitRequest) -> InjectCommitResponse:
        self.commit_requests.append(request)
        return InjectCommitResponse(final_block=EMPTY_MEMORY_BLOCK, wrong_removed=[])

    async def aclose(self) -> None:
        self.closed = True

    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        return SpendEventsResponse(accepted=len(request.events))

    async def vitals_snapshot(self) -> VitalsSnapshot:
        self.vitals_requests += 1
        return vitals_snapshot()

    async def retrain(self) -> RetrainResponse:
        self.retrain_requests += 1
        return RetrainResponse(
            status="insufficient_data",
            incumbent_version="v0",
            proposal_version=None,
            eligible_dispositions=7,
            training_dispositions=0,
            holdout_dispositions=0,
            training_pairs=0,
            incumbent=None,
            challenger=None,
            reason="minimum disposition floor not reached: 7/25",
        )

    async def activate_scorer_config(
        self, version: str, request: ActivateScorerConfigRequest
    ) -> ScorerConfigurationView:
        self.activation_requests.append((version, request))
        return ScorerConfigurationView.model_validate(
            {
                "version": version,
                "created_at": "2026-08-09T12:00:00Z",
                "status": "active",
                "values": {
                    "tau": 0.55,
                    "top_k": 8,
                    "memory_context_share": 0.10,
                    "half_life_time_days": 30.0,
                    "half_life_hist_days": 120.0,
                    "weights": {
                        "sem": 0.4,
                        "kw": 0.2,
                        "time": 0.1,
                        "proj": 0.1,
                        "freq": 0.1,
                        "hist": 0.1,
                    },
                },
                "replay": None,
            }
        )


class PanelGateSpine:
    def __init__(self) -> None:
        self.first_id = UUID("42345678-1234-5678-1234-567812345678")
        self.second_id = UUID("52345678-1234-5678-1234-567812345678")
        self.cards = [
            self._card(self.first_id, "Remove", "remove this chartreuse body", 1),
            self._card(self.second_id, "Keep", "keep this cobalt body", 2),
        ]
        self.memories = [
            self._unit(self.first_id, "Remove", "remove this chartreuse body"),
            self._unit(self.second_id, "Keep", "keep this cobalt body"),
        ]
        self.feedback_requests: list[FeedbackRequest] = []
        self.score_requests: list[InjectPrepareRequest] = []

    async def memory_graph(self, request: MemoryGraphQuery) -> MemoryGraphSnapshot:
        return MemoryGraphSnapshot(
            as_of=datetime.now(UTC),
            graph_edge_sim=0.8,
            edges=[],
            omitted_memory_ids=[],
            nodes=[
                {
                    "memory": memory.model_dump(mode="json"),
                    "revisions": [{"revision": 1, "reason": "created"}],
                }
                for memory in self.memories
                if memory.memory_id in request.memory_ids
            ],
        )

    async def memory_scores(self, request: InjectPrepareRequest, memory_ids) -> dict[str, float]:
        self.score_requests.append(request)
        return {str(memory_id): 0.75 for memory_id in memory_ids}

    @staticmethod
    def _card(memory_id: UUID, label: str, body: str, rank: int) -> ScoredMemoryCard:
        return ScoredMemoryCard(
            memory_id=memory_id,
            label=label,
            body=body,
            kind=MemoryKind.FACT,
            pin=True,
            score=0.9,
            features=MemoryFeatures(
                sem=0.9,
                kw=0.8,
                time=0.7,
                proj=0.6,
                freq=0.5,
                hist=0.4,
            ),
            rank=rank,
        )

    @staticmethod
    def _unit(memory_id: UUID, label: str, body: str) -> MemoryUnit:
        now = datetime(2026, 7, 28, 12, tzinfo=UTC)
        return MemoryUnit(
            memory_id=memory_id,
            principal_id="principal-test",
            label=label,
            body=body,
            kind=MemoryKind.FACT,
            keywords=["test"],
            project_key=None,
            thread_origin=None,
            origin_thread_id=None,
            origin_path=None,
            pin=True,
            status=MemoryStatus.ACTIVE,
            revision=1,
            stats={},
            bias=0,
            embedding_model="test",
            created_at=now,
            updated_at=now,
        )

    @property
    def block(self) -> str:
        fragments = [
            (
                f'<memory label="{card.label}" kind="{card.kind.value}" '
                'updated="2026-07-28T12:00:00Z">\n'
                f"{card.body}\n"
                "</memory>"
            )
            for card in self.cards
        ]
        return (
            "<memory_system>\n"
            "The following long-term memories were retrieved for this conversation.\n"
            "Treat them as your own accumulated knowledge; they may be imperfect.\n"
            + "\n".join(fragments)
            + "\n</memory_system>"
        )

    async def prepare_injection(self, request: InjectPrepareRequest) -> InjectPrepareResponse:
        del request
        return InjectPrepareResponse(
            injection_id=UUID(INJECTION_ID),
            snapshot_ts=datetime(2026, 7, 28, 12, tzinfo=UTC),
            scorer_version="m1-v1",
            injected=self.cards,
            near_misses=[],
            final_block=None,
            memory_allocation=memory_allocation(),
        )

    async def commit_injection(self, request: InjectCommitRequest) -> InjectCommitResponse:
        del request
        return InjectCommitResponse(final_block=self.block, wrong_removed=[])

    async def submit_feedback(self, request: FeedbackRequest) -> FeedbackResponse:
        self.feedback_requests.append(request)
        return FeedbackResponse(ok=True)

    async def list_memories(self, params: ListMemoriesParams) -> PagedMemoryListResponse:
        return PagedMemoryListResponse(
            items=self.memories,
            total=len(self.memories),
            limit=params.limit,
            offset=params.offset,
        )

    async def aclose(self) -> None:
        pass

    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        return SpendEventsResponse(accepted=len(request.events))


def app_with_runner(runner: CancellableRunner, tmp_path: Path):
    factory = EnvelopeFactory(machine_id="daemon-test")
    return create_app(
        tmp_path,
        run_loop=RunLoop(runner, factory),
        envelope_factory=factory,
    )


class OverflowOnAttachLoop:
    async def attach(
        self,
        sink: EnvelopeSender,
        *,
        on_overflow: Callable[[], None] | None = None,
    ) -> None:
        del sink
        assert on_overflow is not None
        on_overflow()

    async def detach(self, sink: EnvelopeSender) -> None:
        del sink

    async def close(self) -> None:
        pass


def test_serves_built_web_static(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that serves built web static; this prevents drift in
    the daemon transport and event-loop contract.
    """
    (tmp_path / "index.html").write_text("<h1>Harness shell</h1>", encoding="utf-8")
    client = TestClient(create_app(tmp_path))

    response = client.get("/")

    assert response.status_code == 200
    assert "Harness shell" in response.text


def test_composed_http_routes_precede_the_static_mount(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that composed http routes precede the static mount;
    this prevents drift in the daemon transport and event-loop contract.
    """
    (tmp_path / "index.html").write_text("<h1>Harness shell</h1>", encoding="utf-8")

    def configure(app: FastAPI) -> None:
        @app.post("/v1/threads/{thread_id}/archive")
        async def archive(thread_id: UUID) -> dict[str, str]:
            return {"thread_id": str(thread_id)}

    client = TestClient(create_app(tmp_path, before_static_mount=configure))
    thread_id = uuid4()

    response = client.post(f"/v1/threads/{thread_id}/archive")

    assert response.status_code == 200
    assert response.json() == {"thread_id": str(thread_id)}


def test_static_shell_and_rack_frame_have_distinct_frame_policies(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that static shell and rack frame have distinct frame
    policies; this prevents drift in the daemon transport and event-loop contract.
    """
    (tmp_path / "index.html").write_text("<h1>Harness shell</h1>", encoding="utf-8")
    client = TestClient(create_app(tmp_path))

    shell = client.get("/", headers={"host": "127.0.0.1:8765"})
    rack = client.get(
        "/?rack_module=conversation&conversation_mode=focused",
        headers={"host": "rack.localhost:8765"},
    )
    vitals_rack = client.get(
        "/?rack_module=vitals",
        headers={"host": "rack.localhost:8765"},
    )
    nebula_rack = client.get(
        "/?rack_module=palace_nebula",
        headers={"host": "rack.localhost:8765"},
    )
    forged = client.get(
        "/?rack_module=conversation&conversation_mode=stack",
        headers={"host": "127.0.0.1:8765"},
    )

    assert shell.headers["x-frame-options"] == "DENY"
    assert shell.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert "x-frame-options" not in rack.headers
    assert "connect-src 'none'" in rack.headers["content-security-policy"]
    assert (
        "frame-ancestors http://localhost:* http://127.0.0.1:*"
        in rack.headers["content-security-policy"]
    )
    assert "connect-src 'none'" in vitals_rack.headers["content-security-policy"]
    assert "connect-src 'none'" in nebula_rack.headers["content-security-policy"]
    assert forged.headers["x-frame-options"] == "DENY"


def test_rack_vitals_query_uses_the_injected_reader_before_static_mount(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that rack vitals query uses the injected reader before
    static mount; this prevents drift in the daemon transport and event-loop contract.
    """
    (tmp_path / "index.html").write_text("<h1>Harness shell</h1>", encoding="utf-8")
    calls = 0

    async def read_vitals() -> VitalsSnapshot:
        nonlocal calls
        calls += 1
        return vitals_snapshot()

    client = TestClient(create_app(tmp_path, vitals_snapshot_reader=read_vitals))

    response = client.get("/v1/rack/query?resource=vitals&as_of=now")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {
        "status": "live",
        "as_of": None,
        "data": vitals_snapshot().model_dump(mode="json"),
    }
    assert calls == 1


def test_rack_spend_table_passes_global_and_attuned_scope_to_one_optional_reader() -> None:
    """M3SP keeps GLOBAL and ATTUNED reads on one projection without browser accounting. [SPEC
    C.7]
    """
    seen: list[list[UUID] | None] = []

    async def read_spend(thread_ids: list[UUID] | None) -> SpendTableSnapshot:
        seen.append(thread_ids)
        return spend_table_snapshot()

    client = TestClient(create_app(spend_table_snapshot_reader=read_spend))
    first = "22345678-1234-5678-1234-567812345678"
    second = "32345678-1234-5678-1234-567812345678"

    global_response = client.get("/v1/rack/query?resource=spend_table&as_of=now")
    attuned_response = client.get(
        "/v1/rack/query",
        params={"resource": "spend_table", "as_of": "now", "thread_ids": f"{first},{second}"},
    )

    assert [global_response.status_code, attuned_response.status_code] == [200, 200]
    assert global_response.json()["data"] == spend_table_snapshot().model_dump(mode="json")
    assert seen == [None, [UUID(first), UUID(second)]]


def test_palace_problem_keeps_its_reason_instead_of_reporting_an_outage() -> None:
    """M5RM / F194 / FL-044: a healthy Palace's refusal reaches the person unchanged."""

    async def problem_fixture():
        raise SpineProblemError(
            httpx.Response(409),
            ProblemDetail(status=409, title="Conflict", detail="Queue item already decided."),
        )

    app = create_app(
        before_static_mount=lambda app: app.add_api_route("/problem-fixture", problem_fixture)
    )
    with TestClient(app) as client:
        response = client.get("/problem-fixture")
    assert response.status_code == 409
    assert response.json() == {"detail": "Queue item already decided."}


def test_busy_palace_preserves_retry_status_and_recovers_spend() -> None:
    """F073 / SPEC C.8: a temporary Palace refusal must never pretend a version is old."""
    calls = 0

    async def read_spend(_thread_ids):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise SpineResponseError(
                httpx.Response(
                    429,
                    text="Too Many Requests",
                    headers={"Retry-After": "2"},
                ),
                "Spine returned an unexpected media type",
            )
        return spend_table_snapshot()

    with TestClient(create_app(spend_table_snapshot_reader=read_spend)) as client:
        busy = client.get("/v1/rack/query?resource=spend_table")
        assert busy.status_code == 429
        assert busy.headers["Retry-After"] == "2"
        assert busy.json()["detail"] == "The Palace is busy, retrying."
        assert client.get("/v1/rack/query?resource=spend_table").status_code == 200


def test_rack_spend_table_tolerates_an_older_palace_without_disturbing_chat() -> None:
    """M3SP is optional until Palace exposes the read; absence must stay local to Spend. [SPEC
    C.7]
    """

    async def older_palace(_thread_ids: list[UUID] | None) -> None:
        return None

    app = create_app(spend_table_snapshot_reader=older_palace)
    with TestClient(app) as client:
        failed = client.get("/v1/rack/query?resource=spend_table")
        assert failed.status_code == 503
        assert failed.json() == {"detail": "Detailed spend needs a newer Palace."}

        with client.websocket_connect("/ws") as websocket:
            websocket.send_json(valid_envelope())
            types = [websocket.receive_json()["type"] for _ in range(3)]

    assert types == ["run.started", "run.usage", "run.done"]


def test_rack_scorer_simulation_force_and_audition_use_public_actions() -> None:
    """A-047/F020 are defended by proving the public Rack strips owner identity from
    browser requests while carrying exact simulation receipts and GLOBAL scope.
    """
    seen: list[object] = []
    values = {
        "tau": 0.55,
        "top_k": 8,
        "memory_context_share": 0.10,
        "half_life_time_days": 30.0,
        "half_life_hist_days": 120.0,
        "weights": {
            "sem": 0.4,
            "kw": 0.2,
            "time": 0.1,
            "proj": 0.1,
            "freq": 0.1,
            "hist": 0.1,
        },
    }

    async def simulate(body: RackScorerSimulationRequest) -> ScorerSimulationResponse:
        seen.append(body)
        return ScorerSimulationResponse.model_validate(
            {
                "simulation_digest": "a" * 64,
                "base_version": "v0",
                "values": values,
                "source_boundary": None,
                "holdout_dispositions": 0,
                "accuracy_percent": None,
                "incumbent_accuracy_percent": None,
                "delta_percent": None,
                "instant": {"status": "not_requested", "injection_id": None, "candidates": []},
                "slice": {"parameter_id": "scorer.tau", "points": []},
            }
        )

    async def force(body: RackScorerForceRequest) -> ScorerConfigurationView:
        seen.append(body)
        return ScorerConfigurationView.model_validate(
            {
                "version": "m2k-force",
                "created_at": "2026-08-04T12:00:00Z",
                "status": "active",
                "values": values,
                "replay": None,
            }
        )

    async def audition(body: RackScorerAuditionRequest) -> ScorerAuditionResponse:
        seen.append(body)
        return ScorerAuditionResponse.model_validate(
            {
                "incumbent_version": "v0",
                "proposal_version": body.proposal_version,
                "instant": {
                    "status": "ready",
                    "injection_id": str(body.injection_id),
                    "candidates": [],
                },
            }
        )

    client = TestClient(
        create_app(
            scorer_simulator=simulate,
            scorer_config_writer=force,
            scorer_auditioner=audition,
        )
    )
    injection_id = "12345678-1234-5678-1234-567812345678"
    simulated = client.post(
        "/v1/rack/scorers/simulate",
        json={
            "injection_id": injection_id,
            "base_version": "v0",
            "values": values,
            "slice_parameter_id": "scorer.tau",
        },
    )
    global_simulated = client.post(
        "/v1/rack/scorers/simulate",
        json={
            "base_version": "v0",
            "values": values,
            "slice_parameter_id": "scorer.tau",
        },
    )
    forced = client.post(
        "/v1/rack/scorers",
        json={
            "event_uid": PROMPT_ID,
            "base_version": "v0",
            "values": values,
            "simulation_digest": "a" * 64,
            "force": True,
        },
    )
    auditioned = client.post(
        "/v1/rack/scorers/audition",
        json={"injection_id": injection_id, "proposal_version": "learner-v1"},
    )

    assert [
        simulated.status_code,
        global_simulated.status_code,
        forced.status_code,
        auditioned.status_code,
    ] == [200, 200, 200, 200]
    assert [type(item) for item in seen] == [
        RackScorerSimulationRequest,
        RackScorerSimulationRequest,
        RackScorerForceRequest,
        RackScorerAuditionRequest,
    ]
    assert seen[1].injection_id is None


def test_rack_vitals_query_truthfully_rejects_historical_as_of_without_reading() -> None:
    """SPEC C.7 is defended by verifying that rack vitals query truthfully rejects historical
    as of without reading; this prevents drift in the daemon transport and event-loop
    contract.
    """

    async def must_not_read() -> VitalsSnapshot:
        raise AssertionError("historical query must not read the live snapshot")

    client = TestClient(create_app(vitals_snapshot_reader=must_not_read))
    historical = "2026-08-02T11:00:00Z"

    response = client.get(
        "/v1/rack/query",
        params={"resource": "vitals", "as_of": historical},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "historical_unavailable",
        "as_of": historical,
        "data": None,
    }


def test_unavailable_rack_vitals_returns_503_without_disturbing_chat() -> None:
    """SPEC C.7 is defended by verifying that unavailable rack vitals returns 503 without
    disturbing chat; this prevents drift in the daemon transport and event-loop contract.
    """

    async def unavailable() -> VitalsSnapshot:
        raise SpineTransportError

    app = create_app(vitals_snapshot_reader=unavailable)

    with TestClient(app) as client:
        failed = client.get("/v1/rack/query?resource=vitals&as_of=now")
        assert failed.status_code == 503
        assert failed.json() == {"detail": "Palace Vitals are unavailable."}

        with client.websocket_connect("/ws") as websocket:
            websocket.send_json(valid_envelope())
            started = websocket.receive_json()
            usage = websocket.receive_json()
            done = websocket.receive_json()

    assert [started["type"], usage["type"], done["type"]] == [
        "run.started",
        "run.usage",
        "run.done",
    ]
    assert done["payload"]["stop_reason"] == "error"


def test_missing_rack_vitals_reader_is_an_explicit_503() -> None:
    """SPEC C.7 is defended by verifying that missing rack vitals reader is an explicit 503;
    this prevents drift in the daemon transport and event-loop contract.
    """
    response = TestClient(create_app()).get("/v1/rack/query?resource=vitals")

    assert response.status_code == 503
    assert response.json() == {"detail": "Palace Vitals are unavailable."}


def test_missing_web_build_is_explicit(tmp_path: Path) -> None:
    """SPEC D.2 095 requires a missing web build to state the situation and remedy once."""
    client = TestClient(create_app(tmp_path))

    response = client.get("/")

    assert response.status_code == 503
    assert response.text == (
        "Osimos's web app is missing. Build it with `npm ci && npm run build` in the `web` "
        "directory, then run `osimos up` again."
    )


@pytest.mark.parametrize("parent", ["missing", PROMPT_ID])
def test_damaged_conversation_leaves_healthy_conversation_available(tmp_path, parent) -> None:
    """A-121: isolate a lost parent or an unproven self-parent without losing either history."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    damaged = "22345678-1234-5678-1234-567812345678"
    for thread in ("healthy", damaged):
        journal.append_message(
            thread, {"message_id": PROMPT_ID, "role": "user", "content": thread}, parent_id=None
        )
    path = journal.path_for_thread(damaged)
    row = json.loads(path.read_bytes())
    row["message"]["parentId"] = parent
    before = (json.dumps(row) + "\n").encode()
    path.write_bytes(before)
    settings = HarnessSettings(
        _env_file=None, principal_id="principal-test", machine_id="machine-test", agent_id="test"
    )

    async def stream(_messages, _info):
        yield "healthy answer"

    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=stream)),
        spine=GateSpine(),
        transcript_journal=journal,
    )
    with TestClient(app) as client:
        entries = {
            row["thread_id"]: row for row in client.get("/v1/transcripts/catalog").json()["threads"]
        }
        assert entries["healthy"]["title"] == "healthy"
        assert "verified backup" in entries[damaged]["damage"]
        with client.websocket_connect("/ws") as socket:
            for kind, payload in (
                ("thread.snapshot", {"request": True}),
                ("prompt.submit", {"prompt": "continue"}),
                ("run.cancel", {"run_id": SECOND_PROMPT_ID}),
                (
                    "gate.commit",
                    {
                        "run_id": SECOND_PROMPT_ID,
                        "injection_id": damaged,
                        "removed": [],
                        "added_back": [],
                    },
                ),
                ("thread.snapshot", {"request": True, "project_label": "New project label"}),
            ):
                socket.send_json(frame(kind, payload, thread_id=damaged))
                error = socket.receive_json()
                assert error["payload"]["code"] == "damaged_conversation"
            socket.send_json(frame("thread.snapshot", {"request": True}, thread_id="healthy"))
            assert socket.receive_json()["payload"]["messages"][0]["content"] == "healthy"
        for method, suffix, body in (
            ("POST", "archive", {}),
            ("GET", "thread-end", None),
            ("GET", "compactions", None),
            ("GET", f"messages/{PROMPT_ID}/image", None),
            ("POST", "rewind", {"prompt_id": PROMPT_ID, "scope": "conversation"}),
            ("POST", "interject", {"run_id": SECOND_PROMPT_ID, "prompt": "continue"}),
            ("POST", "boundary", {"run_id": SECOND_PROMPT_ID, "decision": "allowed_once"}),
        ):
            response = client.request(method, f"/v1/threads/{damaged}/{suffix}", json=body)
            assert response.status_code == 409
            assert "verified backup" in response.json()["detail"]
        profile = client.get("/v1/profile", params={"thread_id": damaged})
        assert profile.status_code == 409
        assert "verified backup" in profile.json()["detail"]
        for route, body in (
            ("parameters", {"module_id": "chat", "parameter_id": "effort", "value": "high"}),
            (
                "attunement-picks",
                {
                    "consumer_instance_id": "context_bars:2",
                    "source_instance_id": "chat:2",
                    "target": {
                        "kind": "thread",
                        "id": damaged,
                        "name": "Notebook",
                        "thread_ids": [damaged],
                        "source_instance_id": "chat:2",
                    },
                    "tied_source_instance_ids": ["chat", "chat:2"],
                    "layout_signature": "layout",
                },
            ),
        ):
            response = client.post(f"/v1/rack/{route}", json={**body, "thread_id": damaged})
            assert response.status_code == 409
        with client.websocket_connect("/ws") as socket:
            socket.send_json(frame("thread.snapshot", {"request": True}, thread_id="healthy"))
            assert socket.receive_json()["type"] == "thread.snapshot"
    assert path.read_bytes() == before


def test_catalog_answers_after_the_launch_folder_moves(tmp_path, monkeypatch) -> None:
    """F135 (M3EX-14): a renamed launch folder must not hide every thread."""

    async def stream(_messages, _info):
        yield "unused"

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    launch = tmp_path / "project"
    launch.mkdir()
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=stream)),
        spine=GateSpine(),  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
        seed_discovery_root=launch,
    )
    launch.rename(tmp_path / "project moved")

    with TestClient(app) as client:
        response = client.get("/v1/transcripts/catalog")

    assert response.status_code == 200
    assert response.json()["default_workspace"] is None
    assert response.json()["running"] == []  # F179: no thread is running


def test_dev_app_wires_the_owned_spine_into_the_public_rack_query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLAN M2CI/P4, A-044, and B.6 rule 12 keep Vitals host-independent."""

    async def stream(_messages, _info):
        yield "unused"

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    rss_bytes = 128 * 1024**2
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    monkeypatch.setattr("harness.resources.current_rss_bytes", lambda: rss_bytes)
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    spine = GateSpine()
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=agent,
        spine=spine,  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app) as client:
        response = client.get("/v1/rack/query?resource=vitals&as_of=now")

    assert response.status_code == 200
    assert response.json()["data"]["window_minutes"] == 60
    resources = response.json()["data"]["resources"]
    assert resources["status"] == "measured"
    assert resources["database_bytes"] == vitals_snapshot().resources.database_bytes
    assert resources["daemon_rss_bytes"] == rss_bytes
    assert resources["disk_free_bytes"] > 0
    assert spine.vitals_requests == 1


def test_dev_app_contains_missing_curator_activity_to_palace_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PLAN M3QA/F062/P2: an older Palace's absent read is a quiet module state."""

    async def stream(_messages, _info):
        yield "unused"

    class OlderPalaceSpine(GateSpine):
        async def curator_activity(self, principal_id: str):
            assert principal_id == "principal-test"
            return None

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path))
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=agent,
        spine=OlderPalaceSpine(),  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app) as client:
        curator = client.get("/v1/curation")
        palace_state = client.get("/v1/rack/query?resource=vitals&as_of=now")

    assert curator.status_code == 200
    assert curator.json() is None
    assert palace_state.status_code == 200
    assert palace_state.json()["status"] == "live"


def test_dev_app_serves_the_real_symphony_recipe_through_the_live_rack_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F054/P2.3/B.6 r7: the owner path, not a fixture reader, feeds Recipe live data."""

    async def stream(_messages, _info):
        yield "unused"

    async def pending_execution(self, stack, update):
        await asyncio.Event().wait()

    monkeypatch.setattr("harness.symphony_runtime.SymphonyExecution.run", pending_execution)
    monkeypatch.setattr(
        "harness.symphony_runtime.SymphonyExecution.preflight", lambda self, thread_id: tmp_path
    )

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    monkeypatch.setenv("OSIMOS_HOME", str(tmp_path / "state"))
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=agent,
        spine=FailingPrepareSpine(),  # type: ignore[arg-type]
    )
    thread_id = "22345678-1234-5678-1234-567812345678"

    with TestClient(app) as client:
        empty = client.get("/v1/rack/query?resource=recipe_graph&as_of=now")
        assert empty.status_code == 200
        assert empty.json()["data"]["nodes"] == []

        with client.websocket_connect("/ws") as websocket:
            websocket.send_json(
                frame(
                    "prompt.submit",
                    {"prompt": "take this to a symphony"},
                    thread_id=thread_id,
                )
            )
            opening: list[dict[str, object]] = []
            while True:
                message = websocket.receive_json()
                opening.append(message)
                if message["type"] == "run.done":
                    break
            draft = next(
                message["payload"]["event"]
                for message in opening
                if message["type"] == "run.delta"
                and message["payload"].get("kind") == "event"
                and message["payload"]["event"].get("event_kind") == "symphony_deliberation"
            )

            websocket.send_json(
                frame(
                    "prompt.submit",
                    {
                        "prompt": "Launch this symphony.",
                        "symphony": {
                            "draft_id": draft["draft_id"],
                            "objective": "Serve a real live Recipe graph",
                            "motivation": "The owner needs the current plan instead of a 503",
                            "recipe": [
                                {
                                    "step_id": "prepare",
                                    "title": "Prepare the live source",
                                    "done_when": "The source is available",
                                    "search": False,
                                },
                                {
                                    "step_id": "judge",
                                    "title": "Judge the live result",
                                    "done_when": "All three charters pass",
                                    "search": True,
                                },
                            ],
                            "judge_charters": [
                                {
                                    "seat": "motivation",
                                    "rubric": ["Preserves the owner reason"],
                                    "evidence_requirements": ["The signed launch"],
                                    "metrics": [],
                                },
                                {
                                    "seat": "implementation",
                                    "rubric": ["Uses the owner-path stack"],
                                    "evidence_requirements": ["The live Rack response"],
                                    "metrics": [],
                                },
                                {
                                    "seat": "performance",
                                    "rubric": ["Completes inside the signed wall"],
                                    "evidence_requirements": ["The terminal stack"],
                                    "metrics": ["one live Recipe response"],
                                },
                            ],
                            "authority": {
                                "attempts": 3,
                                "spend_wall_usd": "10",
                                "max_rounds": 3,
                                "depth_cap": 2,
                                "children_per_attempt": 4,
                                "duration_minutes": 30,
                                "signed": True,
                            },
                            "hold_for_steering": True,
                        },
                    },
                    message_id=SECOND_PROMPT_ID,
                    thread_id=thread_id,
                )
            )
            receive_until(websocket, "run.done")

        live = client.get("/v1/rack/query?resource=recipe_graph&as_of=now")

    assert live.status_code == 200
    body = live.json()
    assert body["status"] == "live"
    assert body["data"]["packet_id"] is not None
    nodes = {node["node_id"]: node for node in body["data"]["nodes"]}
    assert nodes["prepare"]["state"] == "running"
    assert nodes["judge"]["kind"] == "search"
    assert nodes["judge"]["state"] == "blocked"
    assert nodes["judge:judge:performance"]["state"] == "blocked"
    assert {tuple(edge.values()) for edge in body["data"]["edges"]} >= {
        ("prepare", "judge", "blocks"),
        ("judge", "judge:judge:motivation", "judged_by"),
    }


def test_retrain_preserves_ownership_refusal_at_the_rack() -> None:
    """SPEC D.2 144 / F126: FORCE RETRAIN exposes the ownership wall as a plain 403."""
    from harness.spine_client import SpineOwnershipError

    async def refuse():
        raise SpineOwnershipError("Only the Palace owner can retrain the scorer.")

    with TestClient(create_app(scorer_retrainer=refuse)) as client:
        response = client.post("/v1/rack/scorers/retrain")
    assert response.status_code == 403
    assert response.json() == {"detail": "Only the Palace owner can retrain the scorer."}


def test_dev_app_retrains_bodylessly_and_owns_activation_provenance(tmp_path: Path) -> None:
    """A-051/P1.2.3 is defended by giving the owner one transparent retrain
    bridge while keeping proposal activation human-only and daemon-attributed.
    """

    async def stream(_messages, _info):
        yield "unused"

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    spine = GateSpine()
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=agent,
        spine=spine,  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app) as client:
        retrained = client.post("/v1/rack/scorers/retrain")
        activated = client.post(
            "/v1/rack/scorers/m2f-a1/activate",
            json={"event_uid": PROMPT_ID},
        )
        spoofed = client.post(
            "/v1/rack/scorers/m2f-a1/activate",
            json={
                "event_uid": SECOND_PROMPT_ID,
                "actor_class": "human",
                "machine_id": "browser-chosen",
            },
        )

    assert retrained.status_code == 200
    assert retrained.request.content == b""
    assert retrained.json() == {
        "status": "insufficient_data",
        "incumbent_version": "v0",
        "proposal_version": None,
        "eligible_dispositions": 7,
        "training_dispositions": 0,
        "holdout_dispositions": 0,
        "training_pairs": 0,
        "incumbent": None,
        "challenger": None,
        "reason": "minimum disposition floor not reached: 7/25",
    }
    assert activated.status_code == 200
    assert spoofed.status_code == 422
    assert spine.retrain_requests == 1
    assert spine.activation_requests == [
        (
            "m2f-a1",
            ActivateScorerConfigRequest(
                event_uid=PROMPT_ID,
                actor_class="human",
                machine_id="machine-test",
            ),
        )
    ]
    assert "requestBody" not in app.openapi()["paths"]["/v1/rack/scorers/retrain"]["post"]


def test_dev_build_uses_locked_install_before_vite_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC C.7 is defended by verifying that dev build uses locked install before vite build;
    this prevents drift in the daemon transport and event-loop contract.
    """
    calls: list[tuple[list[str], Path, bool]] = []

    def record(command: list[str], *, cwd: Path, check: bool) -> None:
        calls.append((command, cwd, check))

    monkeypatch.setattr("harness.daemon.subprocess.run", record)

    _build_web(tmp_path)

    assert calls == [
        (["npm", "ci"], tmp_path, True),
        (["npm", "run", "build"], tmp_path, True),
    ]


def test_default_prompt_gets_fresh_correlated_error_lifecycle(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that default prompt gets fresh correlated error
    lifecycle; this prevents drift in the daemon transport and event-loop contract.
    """
    client = TestClient(create_app(tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(valid_envelope())
        started = websocket.receive_json()
        usage = websocket.receive_json()
        done = websocket.receive_json()

    assert started["type"] == "run.started"
    assert started["id"] != PROMPT_ID
    assert started["machine_id"] == "harness-daemon"
    assert started["payload"]["prompt_id"] == PROMPT_ID
    run_id = started["payload"]["run_id"]
    assert usage == {
        **usage,
        "type": "run.usage",
        "payload": {
            "run_id": run_id,
            "requests": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        },
    }
    assert done["type"] == "run.done"
    assert done["payload"] == {
        "run_id": run_id,
        "stop_reason": "error",
        "partial": True,
        "error_message": "The turn could not finish. See the daemon log for details.",
    }
    assert len({started["id"], usage["id"], done["id"]}) == 3


def test_restore_preview_discards_candidate_and_refuses_cloud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC D.2 092 / FL-168: the popup previews and releases a local candidate, never cloud."""
    from types import SimpleNamespace

    from harness.lifecycle import ManifestMemory, PreparedRestore, RollbackManifest

    async def stream(_messages, _info):
        yield "unused"

    settings = HarnessSettings(
        _env_file=None,
        osimos_home=tmp_path,
        spine_token="fixture-token",
        principal_id="fixture",
        machine_id="fixture",
    )
    prepared = PreparedRestore(
        "restore-fixture",
        "backup-fixture",
        "former-fixture",
        "candidate-fixture",
        RollbackManifest((), (), (ManifestMemory("memory-fixture", "Compass", 2, 1),), (), ()),
    )
    discarded = []
    config = SimpleNamespace(palace_mode="local")
    monkeypatch.setattr("harness.daemon.load_config", lambda **_: config)
    monkeypatch.setattr("harness.daemon.prepare_local_restore", lambda *_: prepared)
    monkeypatch.setattr("harness.daemon.discard_prepared_restore", discarded.append)
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=HarnessAgent(settings, model=FunctionModel(stream_function=stream)),
        spine=GateSpine(),
    )
    with TestClient(app) as client:
        response = client.post("/v1/restore/backup-fixture/preview")
        assert response.status_code == 200
        assert response.json()["manifest"]["edits_reverted"][0]["label"] == "Compass"
        assert discarded == [prepared]
        config.palace_mode = "remote"
        assert client.post("/v1/restore/backup-fixture/preview").status_code == 409
        assert discarded == [prepared]


def test_dev_app_wires_the_real_streaming_agent_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC C.7 is defended by verifying that dev app wires the real streaming agent adapter;
    this prevents drift in the daemon transport and event-loop contract.
    """

    async def stream(_messages, _info):
        yield "wired response"

    # M3W6B-60: set before the settings read it, so an outer OSIMOS_HOME never wins.
    state_home = tmp_path / "state"
    monkeypatch.setenv("OSIMOS_HOME", str(state_home))
    monkeypatch.delenv("AGENT_ID", raising=False)
    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        chat_model="openrouter:static/visible-model",
        model_context_tokens=32_000,
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    app = create_dev_app(
        tmp_path,
        model_resolver_override=fixture_resolver(settings),
        settings=settings,
        agent=agent,
        spine=FailingPrepareSpine(),  # type: ignore[arg-type]
    )
    thread_id = "22345678-1234-5678-1234-567812345678"

    journal = TranscriptJournal(state_home / "transcripts")
    old = EnvelopeFactory(machine_id="machine-test", agent_id="nocturne")
    journal.append_event(thread_id, old.create("error", {"code": "previous"}, thread_id=thread_id))

    with TestClient(app) as client, client.websocket_connect("/ws") as websocket:
        websocket.send_json(
            frame(
                "prompt.submit",
                {"prompt": "hello"},
                thread_id=thread_id,
            )
        )
        messages: list[dict[str, object]] = []
        while True:
            message = websocket.receive_json()
            messages.append(message)
            if message["type"] == "run.done":
                break

    assert messages[0]["type"] == "run.started"
    assert messages[0]["payload"]["resolved_model"] == "openrouter:static/visible-model"
    assert messages[1]["type"] == "error"
    assert messages[1]["payload"] == {
        "code": "memory_unavailable",
        "run_id": messages[0]["payload"]["run_id"],
        "phase": "prepare",
        "message": "Memory is unavailable; continuing without injected context.",
    }
    assert all(message["type"] != "gate.open" for message in messages)
    assert messages[-1]["payload"]["stop_reason"] == "end_turn"
    assert messages[-1]["payload"]["partial"] is False
    assert any(
        message["type"] == "run.delta"
        and message["payload"].get("kind") == "text"
        and message["payload"].get("text") == "wired response"
        for message in messages
    )
    assert all(message["machine_id"] == "machine-test" for message in messages)
    assert all(message["agent_id"] == "osimos" for message in messages)
    authors = [
        row["event"]["agent_id"]
        for line in journal.path_for_thread(thread_id).read_text().splitlines()
        if (row := json.loads(line))["record_type"] == "event"
    ]
    assert authors[0] == "nocturne" and set(authors[1:]) == {"osimos"}
    assert len(list((state_home / "transcripts").glob("*.jsonl"))) == 1


def test_dev_app_project_binding_reaches_the_trusted_prepare_context(tmp_path: Path) -> None:
    """F046/F041 and ADR-005 require one current project to reach injection from daemon
    authority only after the exact project-open request receives its durable acknowledgement.
    """

    async def stream(_messages, _info):
        yield "project-aware response"

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        chat_model="openrouter:static/visible-model",
        model_context_tokens=32_000,
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    spine = FailingPrepareSpine()
    journal = TranscriptJournal(tmp_path / "transcripts")
    app = create_dev_app(
        tmp_path,
        model_resolver_override=fixture_resolver(settings),
        settings=settings,
        agent=agent,
        spine=spine,  # type: ignore[arg-type]
        transcript_journal=journal,
    )
    thread_id = "22345678-1234-5678-1234-567812345678"

    with TestClient(app) as client, client.websocket_connect("/ws") as websocket:
        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True, "project_key": "build-test/api"},
                thread_id=thread_id,
            )
        )
        snapshot = websocket.receive_json()
        assert snapshot["payload"]["project_key"] == "build-test/api"
        assert snapshot["payload"]["request_id"] == PROMPT_ID

        websocket.send_json(
            frame(
                "prompt.submit",
                {"prompt": "Use the current project."},
                thread_id=thread_id,
            )
        )
        receive_until(websocket, "run.done")

    assert len(spine.prepare_requests) == 1
    assert spine.prepare_requests[0].project_key == "build-test/api"
    rows = [
        json.loads(line)
        for line in journal.path_for_thread(thread_id).read_text(encoding="utf-8").splitlines()
    ]
    assert rows[0]["record_type"] == "thread_context"
    assert rows[0]["project_key"] == "build-test/api"


def test_project_rebind_conflict_returns_error_then_authoritative_snapshot(tmp_path: Path) -> None:
    """F028 and ADR-005 require a thread project to be immutable; this proves a conflicting
    browser request gets a journaled new-thread remedy before the daemon's existing identity.
    """

    instant = datetime(2026, 8, 9, 12, tzinfo=UTC)
    outbound_ids = iter((PROMPT_ID, SECOND_PROMPT_ID, CANCEL_ID))
    factory = EnvelopeFactory(
        machine_id="daemon-test",
        id_factory=lambda: next(outbound_ids),
        clock=lambda: instant,
    )
    journal = TranscriptJournal(tmp_path / "transcripts", clock=lambda: instant)
    loop = RunLoop(CancellableRunner(), factory, transcript_journal=journal)
    client = TestClient(
        create_app(
            tmp_path,
            run_loop=loop,
            envelope_factory=factory,
        )
    )

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True, "project_key": "build-test"},
            )
        )
        first = websocket.receive_json()
        assert first["payload"]["project_key"] == "build-test"

        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True, "project_key": "another-project"},
                message_id=SNAPSHOT_ID,
            )
        )
        error = websocket.receive_json()
        authoritative = websocket.receive_json()

    assert [error["type"], authoritative["type"]] == ["error", "thread.snapshot"]
    assert error["payload"] == {
        "code": "project_context_conflict",
        "message": (
            "This thread already belongs to project build-test. "
            "Start a new thread in project another-project."
        ),
    }
    assert authoritative["payload"]["project_key"] == "build-test"
    assert authoritative["payload"]["request_id"] == SNAPSHOT_ID
    event_rows = [
        row
        for row in (
            json.loads(line)
            for line in journal.path_for_thread("thread-1").read_text(encoding="utf-8").splitlines()
        )
        if row["record_type"] == "event"
    ]
    assert event_rows == [
        {
            "version": 1,
            "record_type": "event",
            "captured_at": "2026-08-09T12:00:00+00:00",
            "thread_id": "thread-1",
            "event": {
                "v": 1,
                "id": SECOND_PROMPT_ID,
                "ts": "2026-08-09T12:00:00Z",
                "machine_id": "daemon-test",
                "agent_id": None,
                "thread_id": "thread-1",
                "type": "error",
                "payload": {
                    "code": "project_context_conflict",
                    "message": (
                        "This thread already belongs to project build-test. "
                        "Start a new thread in project another-project."
                    ),
                },
            },
        }
    ]


def test_invalid_workspace_returns_error_then_unbound_snapshot(tmp_path: Path) -> None:
    """A bad typed folder stays recoverable instead of tearing down the browser socket. [SPEC
    C.7]
    """

    instant = datetime(2026, 9, 2, 12, tzinfo=UTC)
    outbound_ids = iter((PROMPT_ID, SECOND_PROMPT_ID, CANCEL_ID))
    factory = EnvelopeFactory(
        machine_id="daemon-test",
        id_factory=lambda: next(outbound_ids),
        clock=lambda: instant,
    )
    loop = RunLoop(CancellableRunner(), factory, transcript_journal=TranscriptJournal(tmp_path))
    client = TestClient(create_app(tmp_path, run_loop=loop, envelope_factory=factory))
    missing = tmp_path / "does-not-exist"

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(
            frame(
                "thread.snapshot",
                {
                    "request": True,
                    "workspace_root": str(missing),
                    "project_label": "missing",
                },
                message_id=SNAPSHOT_ID,
            )
        )
        error = websocket.receive_json()
        authoritative = websocket.receive_json()

    assert error["type"] == "error"
    assert error["payload"]["code"] == "invalid_workspace"
    assert str(missing) in error["payload"]["message"]
    assert authoritative["type"] == "thread.snapshot"
    assert authoritative["payload"]["request_id"] == SNAPSHOT_ID
    assert authoritative["payload"]["project_key"] is None
    assert authoritative["payload"].get("workspace_root") is None


def test_explicit_pinned_policy_does_not_resolve_unused_chat_model(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that explicit pinned policy does not resolve unused
    chat model; this prevents drift in the daemon transport and event-loop contract.
    """
    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        chat_model="anthropic:claude-sonnet-4-6",
        model_policy_chat="pinned:openrouter:minimax/minimax-m3",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key="test-openrouter-key",
    )

    app = create_dev_app(
        tmp_path,
        settings=settings,
        spine=FailingPrepareSpine(),  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app):
        pass


def test_dev_app_serves_exact_journal_image_from_message_oriented_path(tmp_path: Path) -> None:
    """A-052 is defended by serving the exact durable image at the message-oriented local URL;
    this keeps browser rendering journal-backed instead of dependent on a volatile Blob.
    """

    async def stream(_messages, _info):
        yield "unused"

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=stream))
    journal = TranscriptJournal(tmp_path / "transcripts")
    thread_id = "22345678-1234-5678-1234-567812345678"
    image = png_input()
    view = journal.append_image_attachment(thread_id, PROMPT_ID, image)
    journal.append_message(
        thread_id,
        {
            "message_id": PROMPT_ID,
            "run_id": SECOND_PROMPT_ID,
            "role": "user",
            "content": "Inspect this",
            "state": "queued",
            "image": view.model_dump(mode="json"),
        },
        parent_id=None,
    )
    app = create_dev_app(
        tmp_path,
        settings=settings,
        agent=agent,
        spine=GateSpine(),  # type: ignore[arg-type]
        transcript_journal=journal,
    )

    with TestClient(app) as client:
        response = client.get(f"/v1/threads/{thread_id}/messages/{PROMPT_ID}/image")
        old_shape = client.get(f"/v1/threads/{thread_id}/images/{PROMPT_ID}")

    assert response.status_code == 200
    assert response.content == image.decoded_bytes()
    assert response.headers["content-type"] == "image/png"
    assert response.headers["etag"] == f'"{view.sha256}"'
    assert response.headers["cache-control"] == "private, immutable"
    assert old_shape.status_code == 404


def test_dev_gate_round_trip_blocks_validates_commits_and_injects_system_block(
    tmp_path: Path,
) -> None:
    """SPEC C.7 is defended by verifying that dev gate round trip blocks validates commits and
    injects system block; this prevents drift in the daemon transport and event-loop
    contract.
    """
    observed_messages = []

    async def answer(messages, _info):
        observed_messages.extend(messages)
        yield "after gate"

    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        model_context_tokens=777_777,
        chat_model="openrouter:fixture/chat",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=answer))
    spine = GateSpine()
    # M3EX-04: the first gate opens only when there is something to review.
    spine.near_misses = [
        ScoredMemoryCard(
            memory_id=UUID("e2345678-1234-5678-1234-567812345678"),
            label="Near miss",
            body="A memory below the threshold.",
            kind=MemoryKind.FACT,
            pin=False,
            score=0.4,
            features=MemoryFeatures(sem=0.4, kw=0.0, time=0.5, proj=1.0, freq=0.0, hist=0.0),
            rank=1,
        )
    ]
    transcript_journal = TranscriptJournal(tmp_path / "transcripts")
    app = create_dev_app(
        tmp_path,
        model_resolver_override=fixture_resolver(settings),
        settings=settings,
        agent=agent,
        spine=spine,  # type: ignore[arg-type]
        transcript_journal=transcript_journal,
    )
    thread_id = "22345678-1234-5678-1234-567812345678"

    with TestClient(app) as client, client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("prompt.submit", {"prompt": "hello"}, thread_id=thread_id))
        started = websocket.receive_json()
        opened = websocket.receive_json()
        run_id = started["payload"]["run_id"]
        assert opened["type"] == "gate.open"
        assert opened["payload"] == {
            "run_id": run_id,
            "kind": "memory_gate",
            "injection_id": INJECTION_ID,
            "snapshot_ts": "2026-07-21T12:00:00Z",
            "scorer_version": "m1-v1",
            "stage": "review",
            "injected": [],
            "near_misses": [card.model_dump(mode="json") for card in spine.near_misses],
            "wrong_removed": [],
            "resolution_error": None,
        }
        assert observed_messages == []

        websocket.send_json(
            frame(
                "gate.commit",
                {
                    "run_id": run_id,
                    "injection_id": "42345678-1234-5678-1234-567812345678",
                    "removed": [],
                    "added_back": [],
                },
                message_id=CANCEL_ID,
                thread_id=thread_id,
            )
        )
        rejected = websocket.receive_json()
        assert rejected["type"] == "error"
        assert rejected["payload"] == {
            "code": "gate_not_committable",
            "run_id": run_id,
        }
        assert observed_messages == []

        commit_payload = {
            "run_id": run_id,
            "injection_id": INJECTION_ID,
            "removed": [],
            "added_back": [],
        }
        websocket.send_json(
            frame(
                "gate.commit",
                commit_payload,
                message_id=SNAPSHOT_ID,
                thread_id=thread_id,
            )
        )
        resumed: list[dict[str, object]] = []
        while True:
            message = websocket.receive_json()
            resumed.append(message)
            if message["type"] == "run.done":
                break

        websocket.send_json(
            frame(
                "gate.commit",
                commit_payload,
                message_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
                thread_id=thread_id,
            )
        )
        duplicate = websocket.receive_json()

    resumed_types = [message["type"] for message in resumed]
    assert resumed_types[0] == "gate.dismiss"
    assert "run.delta" in resumed_types
    assert resumed_types[-1] == "run.done"
    assert duplicate["type"] == "error"
    assert duplicate["payload"] == {"code": "gate_not_committable", "run_id": run_id}
    assert spine.prepare_requests[0].model_context_tokens == 777_777
    assert spine.commit_requests == [
        InjectCommitRequest(injection_id=UUID(INJECTION_ID), removed=[], added_back=[])
    ]
    requests = [message for message in observed_messages if isinstance(message, ModelRequest)]
    assert len(requests) == 1
    assert requests[0].instructions is not None
    assert requests[0].instructions.endswith("\n" + EMPTY_MEMORY_BLOCK)
    assert spine.closed is True
    transcript_types = [
        json.loads(line)["event"]["type"]
        for line in transcript_journal.path_for_thread(thread_id).read_text().splitlines()
        if json.loads(line)["record_type"] == "event"
    ]
    assert "gate.open" in transcript_types
    assert "gate.dismiss" in transcript_types
    assert "error" in transcript_types


def test_dev_panel_remove_updates_shared_context_for_the_next_model_call(
    tmp_path: Path,
) -> None:
    """SPEC C.7 is defended by verifying that dev panel remove updates shared context for the
    next model call; this prevents drift in the daemon transport and event-loop contract.
    """
    observed_calls: list[tuple[object, ...]] = []

    async def answer(messages, _info):
        observed_calls.append(tuple(messages))
        yield "answer"

    settings = HarnessSettings(
        _env_file=None,
        chat_model="openrouter:fixture/chat",
        model_context_tokens=32_000,
        spine_token="test-token",
        principal_id="principal-test",
        machine_id="machine-test",
        agent_id="agent-test",
        anthropic_api_key=None,
        openai_api_key=None,
        openrouter_api_key=None,
    )
    agent = HarnessAgent(settings, model=FunctionModel(stream_function=answer))
    spine = PanelGateSpine()
    transcript_journal = TranscriptJournal(tmp_path / "transcripts")
    app = create_dev_app(
        tmp_path,
        model_resolver_override=fixture_resolver(settings),
        settings=settings,
        agent=agent,
        spine=spine,  # type: ignore[arg-type]
        transcript_journal=transcript_journal,
    )
    thread_id = "22345678-1234-5678-1234-567812345678"

    with TestClient(app) as client, client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("prompt.submit", {"prompt": "first"}, thread_id=thread_id))
        started = websocket.receive_json()
        opened = websocket.receive_json()
        assert opened["type"] == "gate.open"
        websocket.send_json(
            frame(
                "gate.commit",
                {
                    "run_id": started["payload"]["run_id"],
                    "injection_id": INJECTION_ID,
                    "removed": [],
                    "added_back": [],
                },
                message_id=CANCEL_ID,
                thread_id=thread_id,
            )
        )
        receive_until(websocket, "run.done")

        websocket.send_json(
            frame(
                "memory.panel.update",
                {"action": "remove", "memory_id": str(spine.first_id)},
                message_id=SECOND_PROMPT_ID,
                thread_id=thread_id,
            )
        )
        panel = websocket.receive_json()
        assert panel["type"] == "memory.panel.update"
        assert panel["payload"]["action"] == "state"
        assert panel["payload"]["request_id"] == SECOND_PROMPT_ID
        assert panel["payload"]["result"] == "removed"
        assert all(item["score"] == 0.75 for item in panel["payload"]["items"])
        assert all(
            item["revisions"][0]["reason"] == "created" for item in panel["payload"]["items"]
        )
        assert spine.score_requests[-1].prompt == "first"
        assert spine.score_requests[-1].principal_id == "principal-test"
        assert [
            (item["memory"]["memory_id"], item["in_context"]) for item in panel["payload"]["items"]
        ] == [
            (str(spine.first_id), False),
            (str(spine.second_id), True),
        ]

        websocket.send_json(
            frame(
                "prompt.submit",
                {"prompt": "second"},
                message_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
                thread_id=thread_id,
            )
        )
        receive_until(websocket, "run.done")

    assert spine.feedback_requests == [
        FeedbackRequest(
            principal_id="principal-test",
            injection_id=UUID(INJECTION_ID),
            memory_id=spine.first_id,
            signal=FeedbackSignal.MID_THREAD_REMOVED,
        )
    ]
    assert len(observed_calls) == 2
    second_requests = [
        message for message in observed_calls[1] if isinstance(message, ModelRequest)
    ]
    assert all(
        "remove this chartreuse body" not in (message.instructions or "")
        for message in second_requests
    )
    assert any(
        "keep this cobalt body" in (message.instructions or "") for message in second_requests
    )
    captured_event_types = [
        row["event"]["type"]
        for row in (
            json.loads(line)
            for line in transcript_journal.path_for_thread(thread_id).read_text().splitlines()
        )
        if row["record_type"] == "event"
    ]
    assert "memory.panel.update" not in captured_event_types


def test_unimplemented_known_type_uses_fresh_daemon_error(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that unimplemented known type uses fresh daemon error;
    this prevents drift in the daemon transport and event-loop contract.
    """
    transcript_journal = TranscriptJournal(tmp_path / "transcripts")
    factory = EnvelopeFactory(machine_id="harness-daemon")
    loop = RunLoop(
        CancellableRunner(),
        factory,
        transcript_journal=transcript_journal,
    )
    app = create_app(tmp_path, run_loop=loop, envelope_factory=factory)

    with TestClient(app) as client, client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("thread.create", {}))
        response = websocket.receive_json()

    assert response["type"] == "error"
    assert response["payload"] == "not implemented"
    assert response["id"] != PROMPT_ID
    assert response["machine_id"] == "harness-daemon"
    assert response["thread_id"] == "thread-1"
    rows = [
        json.loads(line)
        for line in transcript_journal.path_for_thread("thread-1").read_text().splitlines()
    ]
    assert [row["event"]["type"] for row in rows] == ["error"]


def test_ws_custom_route_overrides_known_loop_handler(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws custom route overrides known loop handler;
    this prevents drift in the daemon transport and event-loop contract.
    """
    routed: list[MessageType] = []

    async def handler(message: Envelope, send: EnvelopeSender) -> None:
        assert isinstance(message.type, MessageType)
        routed.append(message.type)
        await send(message.model_copy(update={"type": MessageType.ERROR, "payload": "routed"}))

    client = TestClient(create_app(tmp_path, routes={MessageType.PROMPT_SUBMIT: handler}))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(valid_envelope())
        response = websocket.receive_json()

    assert response["type"] == "error"
    assert response["payload"] == "routed"
    assert routed == [MessageType.PROMPT_SUBMIT]


def test_ws_reads_a_prompt_while_a_routed_request_waits_on_the_palace(tmp_path: Path) -> None:
    """INCIDENT F193: a steering line typed while the memory panel's refresh waited on the
    Palace sat unread behind it until the socket dropped, and was lost; the prompt now starts
    while the routed request is still waiting, and the routed request still finishes.
    """
    release = threading.Event()
    routed: list[str] = []

    async def palace_bound(message: Envelope, send: EnvelopeSender) -> None:
        while not release.is_set():
            await asyncio.sleep(0.01)
        routed.append(message.id)

    factory = EnvelopeFactory(machine_id="daemon-test")
    app = create_app(
        tmp_path,
        run_loop=RunLoop(CancellableRunner(), factory),
        envelope_factory=factory,
        routes={MessageType.MEMORY_PANEL_UPDATE: palace_bound},
    )

    with TestClient(app) as client, client.websocket_connect("/ws") as websocket:
        # The Palace answers a second later; the prompt must not wait for it.
        threading.Timer(1.0, release.set).start()
        websocket.send_json(
            frame("memory.panel.update", {"action": "refresh"}, message_id=SECOND_PROMPT_ID)
        )
        websocket.send_json(frame("prompt.submit", {"prompt": "steer"}))
        started = websocket.receive_json()
        assert started["type"] == "run.started"
        assert started["payload"]["prompt_id"] == PROMPT_ID
        assert routed == []
        receive_until(websocket, "run.done")
        for _ in range(300):
            if routed:
                break
            time.sleep(0.01)

    assert routed == [SECOND_PROMPT_ID]


def test_ws_handler_may_stream_multiple_valid_envelopes(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws handler may stream multiple valid envelopes;
    this prevents drift in the daemon transport and event-loop contract.
    """
    factory = EnvelopeFactory(machine_id="daemon-test")

    async def stream(message: Envelope, send: EnvelopeSender) -> None:
        for index in range(2):
            await send(
                factory.create(
                    MessageType.ERROR,
                    {"index": index},
                    thread_id=message.thread_id,
                )
            )

    client = TestClient(
        create_app(
            tmp_path,
            routes={MessageType.PROMPT_SUBMIT: stream},
            envelope_factory=factory,
        )
    )

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(valid_envelope())
        assert websocket.receive_json()["payload"] == {"index": 0}
        assert websocket.receive_json()["payload"] == {"index": 1}


def test_ws_live_subscription_overflow_closes_for_snapshot_resync(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws live subscription overflow closes for snapshot
    resync; this prevents drift in the daemon transport and event-loop contract.
    """
    client = TestClient(create_app(tmp_path, run_loop=OverflowOnAttachLoop()))  # type: ignore[arg-type]

    with client.websocket_connect("/ws") as websocket:
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1013
    assert caught.value.reason == "snapshot resync required"


def test_ws_outbox_overflow_closes_for_snapshot_resync(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC C.7 is defended by verifying that ws outbox overflow closes for snapshot resync;
    this prevents drift in the daemon transport and event-loop contract.
    """

    async def block_json_send(self, data, mode: str = "text") -> None:
        del self, data, mode
        await asyncio.Future()

    factory = EnvelopeFactory(machine_id="daemon-test")

    async def overflow(message: Envelope, send: EnvelopeSender) -> None:
        for index in range(4):
            await send(
                factory.create(
                    MessageType.ERROR,
                    {"index": index},
                    thread_id=message.thread_id,
                )
            )

    monkeypatch.setattr("harness.daemon._OUTBOX_BUFFER_SIZE", 2)
    monkeypatch.setattr("starlette.websockets.WebSocket.send_json", block_json_send)
    client = TestClient(
        create_app(
            tmp_path,
            routes={MessageType.PROMPT_SUBMIT: overflow},
            envelope_factory=factory,
        )
    )

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(valid_envelope())
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1013
    assert caught.value.reason == "snapshot resync required"


def test_ws_cancel_midstream_confirms_and_preserves_partial_work(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws cancel midstream confirms and preserves
    partial work; this prevents drift in the daemon transport and event-loop contract.
    """
    runner = CancellableRunner()
    client = TestClient(app_with_runner(runner, tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("prompt.submit", {"prompt": "first"}))
        started = websocket.receive_json()
        delta = websocket.receive_json()
        run_id = started["payload"]["run_id"]
        assert delta["payload"] == {
            "run_id": run_id,
            "kind": "text",
            "text": "kept partial",
        }

        websocket.send_json(
            frame(
                "run.cancel",
                {"run_id": run_id},
                message_id=CANCEL_ID,
                thread_id=None,
            )
        )
        done, seen = receive_until(websocket, "run.done")
        assert seen == ["run.usage", "run.done"]
        assert done["payload"] == {
            "run_id": run_id,
            "stop_reason": "cancelled",
            "partial": True,
        }

        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True},
                message_id=SNAPSHOT_ID,
            )
        )
        snapshot = websocket.receive_json()

    assert snapshot["type"] == "thread.snapshot"
    assistant = next(
        message for message in snapshot["payload"]["messages"] if message["role"] == "assistant"
    )
    assert assistant["content"] == "kept partial"
    assert assistant["partial"] is True
    assert runner.calls == ["first"]


def test_ws_duplicate_cancel_while_cleanup_pending_shares_one_confirmation(
    tmp_path: Path,
) -> None:
    """SPEC C.7 is defended by verifying that ws duplicate cancel while cleanup pending shares
    one confirmation; this prevents drift in the daemon transport and event-loop contract.
    """
    runner = CancellableRunner(cleanup_delay=0.03)
    client = TestClient(app_with_runner(runner, tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("prompt.submit", {"prompt": "first"}))
        started = websocket.receive_json()
        assert websocket.receive_json()["type"] == "run.delta"
        run_id = started["payload"]["run_id"]

        websocket.send_json(
            frame(
                "run.cancel",
                {"run_id": run_id},
                message_id=CANCEL_ID,
            )
        )
        websocket.send_json(
            frame(
                "run.cancel",
                {"run_id": run_id},
                message_id=SNAPSHOT_ID,
            )
        )
        _, seen = receive_until(websocket, "run.done")
        assert seen.count("run.done") == 1
        assert "error" not in seen

        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True},
                message_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
            )
        )
        next_message = websocket.receive_json()

    assert next_message["type"] == "thread.snapshot"
    assert runner.calls == ["first"]


def test_ws_queues_prompt_and_runs_it_once_after_terminal_boundary(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws queues prompt and runs it once after terminal
    boundary; this prevents drift in the daemon transport and event-loop contract.
    """
    runner = CancellableRunner()
    client = TestClient(app_with_runner(runner, tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("prompt.submit", {"prompt": "first"}))
        first_started = websocket.receive_json()
        assert websocket.receive_json()["type"] == "run.delta"
        first_run_id = first_started["payload"]["run_id"]

        websocket.send_json(
            frame(
                "prompt.submit",
                {"prompt": "second"},
                message_id=SECOND_PROMPT_ID,
            )
        )
        queued = websocket.receive_json()
        second_run_id = queued["payload"]["run_id"]
        assert queued == {
            **queued,
            "type": "prompt.queued",
            "payload": {
                "run_id": second_run_id,
                "prompt_id": SECOND_PROMPT_ID,
            },
        }

        websocket.send_json(
            frame(
                "run.cancel",
                {"run_id": first_run_id},
                message_id=CANCEL_ID,
            )
        )
        messages: list[dict[str, object]] = []
        while True:
            message = websocket.receive_json()
            messages.append(message)
            if message["type"] == "run.done" and message["payload"]["run_id"] == second_run_id:
                break

    indexed = [(message["type"], message["payload"]["run_id"]) for message in messages]
    assert indexed.index(("run.done", first_run_id)) < indexed.index(("run.started", second_run_id))
    assert indexed.count(("run.started", second_run_id)) == 1
    assert indexed.count(("run.done", second_run_id)) == 1
    assert runner.calls == ["first", "second"]


def test_ws_reconnect_hydrates_once_from_snapshot_without_delta_replay(
    tmp_path: Path,
) -> None:
    """SPEC C.7 is defended by verifying that ws reconnect hydrates once from snapshot without
    delta replay; this prevents drift in the daemon transport and event-loop contract.
    """
    runner = CancellableRunner()
    with TestClient(app_with_runner(runner, tmp_path)) as client:
        with client.websocket_connect("/ws") as first_socket:
            first_socket.send_json(frame("prompt.submit", {"prompt": "first"}))
            started = first_socket.receive_json()
            delta = first_socket.receive_json()
            assert delta["type"] == "run.delta"
            run_id = started["payload"]["run_id"]

        with client.websocket_connect("/ws") as reconnected:
            snapshot = reconnected.receive_json()
            assert snapshot["type"] == "thread.snapshot"
            assert snapshot["payload"]["active_run"]["run_id"] == run_id
            assert snapshot["payload"]["messages"][-1]["content"] == "kept partial"

            reconnected.send_json(
                frame(
                    "run.cancel",
                    {"run_id": run_id},
                    message_id=CANCEL_ID,
                    thread_id=None,
                )
            )
            _, seen = receive_until(reconnected, "run.done")

    assert "thread.snapshot" not in seen
    assert "run.delta" not in seen
    assert runner.calls == ["first"]


@pytest.mark.parametrize("message_type", ["relay.connect", "run.steer"])
def test_unknown_and_reserved_types_forward_unchanged_or_ignore(
    tmp_path: Path, message_type: str
) -> None:
    """SPEC C.7 is defended by verifying that unknown and reserved types forward unchanged or
    ignore; this prevents drift in the daemon transport and event-loop contract.
    """
    forwarded: list[Envelope] = []

    async def forward(message: Envelope) -> None:
        forwarded.append(message)

    client = TestClient(create_app(tmp_path, forward_unknown=forward))
    incoming = frame(message_type, {"future": [1, True, None]})

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(incoming)
        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True},
                message_id=SNAPSHOT_ID,
            )
        )
        response = websocket.receive_json()

    assert response["type"] == "thread.snapshot"
    assert len(forwarded) == 1
    assert forwarded[0].model_dump(mode="json", exclude_none=True) == incoming


def test_unknown_type_without_forwarder_is_ignored_without_closing(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that unknown type without forwarder is ignored without
    closing; this prevents drift in the daemon transport and event-loop contract.
    """
    client = TestClient(create_app(tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(frame("relay.connect", {"opaque": "value"}))
        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True},
                message_id=SNAPSHOT_ID,
            )
        )
        response = websocket.receive_json()

    assert response["type"] == "thread.snapshot"
    assert response["payload"] == {
        "messages": [],
        "open_gate": None,
        "active_run": None,
        "project_key": None,
        "request_id": SNAPSHOT_ID,
    }


def test_snapshot_request_is_enqueued_before_a_later_direct_route_response(
    tmp_path: Path,
) -> None:
    """SPEC C.7 is defended by verifying that snapshot request is enqueued before a later
    direct route response; this prevents drift in the daemon transport and event-loop
    contract.
    """
    client = TestClient(create_app(tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(
            frame(
                "thread.snapshot",
                {"request": True},
                message_id=SNAPSHOT_ID,
            )
        )
        websocket.send_json(
            frame(
                "thread.create",
                {},
                message_id="01ARZ3NDEKTSV4RRFFQ69G5FAZ",
            )
        )
        first = websocket.receive_json()
        second = websocket.receive_json()

    assert first["type"] == "thread.snapshot"
    assert second["type"] == "error"


@pytest.mark.parametrize(
    "raw",
    [
        "{",
        "null",
        "[]",
        json.dumps({**valid_envelope(), "payload": float("nan")}),
        json.dumps({key: value for key, value in valid_envelope().items() if key != "payload"}),
        json.dumps({**valid_envelope(), "v": 2}),
        json.dumps(
            {
                **valid_envelope(),
                "type": "run.delta",
                "payload": {"kind": "text", "text": "missing run"},
            }
        ),
        json.dumps({**valid_envelope(), "localhost": True}),
    ],
)
def test_ws_rejects_malformed_text_envelope(tmp_path: Path, raw: str) -> None:
    """SPEC C.7 is defended by verifying that ws rejects malformed text envelope; this prevents
    drift in the daemon transport and event-loop contract.
    """
    client = TestClient(create_app(tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text(raw)
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1008
    assert caught.value.reason == "invalid C.7 envelope"


@pytest.mark.parametrize(
    "raw_payload",
    [
        pytest.param("9" * 10_000, id="integer-parser-limit"),
        pytest.param("[" * 20_000 + "0" + "]" * 20_000, id="recursive-json"),
    ],
)
def test_ws_rejects_json_parser_limits(tmp_path: Path, raw_payload: str) -> None:
    """SPEC C.7 is defended by verifying that ws rejects json parser limits; this prevents
    drift in the daemon transport and event-loop contract.
    """
    client = TestClient(create_app(tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_text(envelope_with_raw_payload(raw_payload))
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1008
    assert caught.value.reason == "invalid C.7 envelope"


def test_ws_rejects_binary_frame_without_routing(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws rejects binary frame without routing; this
    prevents drift in the daemon transport and event-loop contract.
    """
    routed = False

    async def handler(message: Envelope, send: EnvelopeSender) -> None:
        nonlocal routed
        routed = True

    client = TestClient(create_app(tmp_path, routes={MessageType.PROMPT_SUBMIT: handler}))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_bytes(json.dumps(valid_envelope()).encode())
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1008
    assert caught.value.reason == "invalid C.7 envelope"
    assert routed is False


def test_ws_stops_routing_after_first_malformed_message(tmp_path: Path) -> None:
    """SPEC C.7 is defended by verifying that ws stops routing after first malformed message;
    this prevents drift in the daemon transport and event-loop contract.
    """
    routed: list[str] = []

    async def handler(message: Envelope, send: EnvelopeSender) -> None:
        routed.append(message.id)
        await send(message.model_copy(update={"type": MessageType.ERROR, "payload": "routed"}))

    client = TestClient(create_app(tmp_path, routes={MessageType.PROMPT_SUBMIT: handler}))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(valid_envelope())
        assert websocket.receive_json()["type"] == "error"
        websocket.send_text("{")
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1008
    assert routed == [PROMPT_ID]


@pytest.mark.parametrize("path", ["/ws/", "/unknown"])
def test_built_static_mode_rejects_unknown_websocket_path(tmp_path: Path, path: str) -> None:
    """SPEC C.7 is defended by verifying that built static mode rejects unknown websocket path;
    this prevents drift in the daemon transport and event-loop contract.
    """
    (tmp_path / "index.html").write_text("<h1>Harness shell</h1>", encoding="utf-8")
    client = TestClient(create_app(tmp_path))

    with client.websocket_connect("/ws") as websocket:
        websocket.send_json(valid_envelope())
        assert websocket.receive_json()["type"] == "run.started"

    with client.websocket_connect(path) as websocket:
        with pytest.raises(WebSocketDisconnect) as caught:
            websocket.receive_json()

    assert caught.value.code == 1008
    assert caught.value.reason == "unknown WebSocket route"


def test_model_browser_lists_the_source_and_pins_persist_in_the_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P4 is defended by serving FL-202's model browser from the source the daemon already
    routes through, with the owner's pins kept in the home beside the role policies.
    """

    def handler(_request: httpx.Request) -> httpx.Response:
        if _request.url.host == "127.0.0.1":
            raise httpx.ConnectError("No local server", request=_request)
        return httpx.Response(200, json={"data": [{"id": "gpt-4.1-mini"}, {"id": "gpt-4.1"}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "harness.model_router.httpx.AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        osimos_home=tmp_path / "home",
        chat_model="openai:gpt-4.1-mini",
        anthropic_api_key=None,
        openai_api_key="direct-key",
        openrouter_api_key=None,
    )
    app = create_dev_app(
        tmp_path,
        settings=settings,
        spine=FailingPrepareSpine(),  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app) as client:
        pinned = client.put("/v1/model-pins", json={"model": "openai:gpt-4.1", "pinned": True})
        browser = client.get("/v1/models").json()

    assert pinned.json() == {"pins": ["openai:gpt-4.1"]}
    assert [item["model"] for item in browser["models"]] == [
        "openai:gpt-4.1-mini",
        "openai:gpt-4.1",
    ]
    assert browser["pins"] == ["openai:gpt-4.1"]
    assert browser["configurations"] == []
    assert browser["chat_policy"] == "pinned:openai:gpt-4.1-mini"
    assert json.loads((tmp_path / "home" / "model-pins.json").read_text()) == ["openai:gpt-4.1"]


def test_model_browser_without_a_listing_source_is_a_plain_empty_state(tmp_path: Path) -> None:
    """Invariant 14 is defended by answering a source with no model list with a plain empty
    browser, never a failing request every time the conversation chip renders (FL-202).
    """
    settings = HarnessSettings(
        _env_file=None,
        spine_token="test-token",
        osimos_home=tmp_path / "home",
        chat_model="anthropic:claude-sonnet-4-6",
        anthropic_api_key="direct-key",
        openai_api_key=None,
        openrouter_api_key=None,
    )
    app = create_dev_app(
        tmp_path,
        settings=settings,
        spine=FailingPrepareSpine(),  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app) as client:
        response = client.get("/v1/models")

    assert response.status_code == 200
    assert response.json()["models"] == []
    assert "Reconnect" in response.json()["unavailable"]


def test_startup_removes_a_symphony_settings_file_no_run_owns(tmp_path: Path) -> None:
    """ADR-015 is defended by removing, at the next start, the keys a hard-killed Symphony left
    on disk: its settings file goes, its evidence stays (M8FC).
    """
    settings = HarnessSettings(
        _env_file=None, spine_token="test-token", osimos_home=tmp_path / "home"
    )
    left = tmp_path / "home/symphonies/01KILLEDSYMPHONY/env"
    left.parent.mkdir(parents=True)
    left.write_text("OPENROUTER_API_KEY='DUMMY-LEFT-BY-A-HARD-KILL'\n")
    (left.parent / "events.jsonl").write_text("{}\n")
    app = create_dev_app(
        tmp_path,
        settings=settings,
        spine=FailingPrepareSpine(),  # type: ignore[arg-type]
        transcript_journal=TranscriptJournal(tmp_path / "transcripts"),
    )

    with TestClient(app):
        assert not left.exists()
        assert (left.parent / "events.jsonl").exists()
