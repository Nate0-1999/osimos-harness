from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest

from harness.envelope import (
    Envelope,
    EnvelopeFactory,
    MemoryPanelAddPayload,
    MemoryPanelConflictPayload,
    MemoryPanelDeletePayload,
    MemoryPanelEditPayload,
    MemoryPanelErrorPayload,
    MemoryPanelPinPayload,
    MemoryPanelRefreshPayload,
    MemoryPanelRemovePayload,
    MemoryPanelRestorePayload,
    MemoryPanelStatePayload,
)
from harness.memory_panel import (
    EMPTY_MEMORY_BLOCK,
    MemoryPanelController,
    ThreadMemoryContextRegistry,
)
from harness.spine_client import (
    FeedbackRequest,
    FeedbackResponse,
    FeedbackSignal,
    InjectPrepareResponse,
    ListMemoriesParams,
    MemoryAllocation,
    MemoryFeatures,
    MemoryKind,
    MemoryStatus,
    MemoryUnit,
    PagedMemoryListResponse,
    PatchMemoryConflictError,
    PatchMemoryRequest,
    ProblemDetail,
    RevisionConflict,
    ScoredMemoryCard,
    SpineProblemError,
    SpineTransportError,
)

REQUEST_ID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
THREAD_ID = "22345678-1234-5678-1234-567812345678"
INJECTION_ID = UUID("32345678-1234-5678-1234-567812345678")
MEMORY_A = UUID("42345678-1234-5678-1234-567812345678")
MEMORY_B = UUID("52345678-1234-5678-1234-567812345678")
MEMORY_C = UUID("62345678-1234-5678-1234-567812345678")
SNAPSHOT_TS = datetime(2026, 7, 28, 12, tzinfo=UTC)


def memory_allocation() -> MemoryAllocation:
    return MemoryAllocation(
        memory_context_share=0.10,
        share_tokens=100,
        regular_tokens=0,
        pinned_tokens=0,
        total_tokens=0,
        pinned_overflow_tokens=0,
    )


def memory_card(
    memory_id: UUID,
    *,
    label: str,
    body: str,
    rank: int,
    kind: MemoryKind = MemoryKind.FACT,
) -> ScoredMemoryCard:
    return ScoredMemoryCard(
        memory_id=memory_id,
        label=label,
        body=body,
        kind=kind,
        pin=False,
        score=0.9,
        features=MemoryFeatures(sem=0.9, kw=0.8, time=0.7, proj=0.6, freq=0.5, hist=0.4),
        rank=rank,
    )


def memory_unit(
    memory_id: UUID,
    *,
    principal_id: str = "principal-1",
    label: str = "Memory",
    body: str = "Body",
    revision: int = 1,
    pin: bool = False,
    status: MemoryStatus = MemoryStatus.ACTIVE,
    updated_offset: int = 0,
) -> MemoryUnit:
    return MemoryUnit(
        memory_id=memory_id,
        principal_id=principal_id,
        label=label,
        body=body,
        kind=MemoryKind.FACT,
        keywords=["memory"],
        project_key=None,
        thread_origin=THREAD_ID,
        origin_thread_id=UUID(THREAD_ID),
        origin_path=None,
        pin=pin,
        status=status,
        revision=revision,
        stats={
            "injections": 1,
            "removals": 0,
            "citations": 0,
            "never_kills": 0,
            "last_injected_at": None,
        },
        bias=0.0,
        embedding_model="test-embedding",
        created_at=SNAPSHOT_TS - timedelta(days=1),
        updated_at=SNAPSHOT_TS + timedelta(seconds=updated_offset),
    )


def final_block(cards: list[ScoredMemoryCard]) -> str:
    if not cards:
        return EMPTY_MEMORY_BLOCK
    fragments = [
        (
            f'<memory label="{_escape_attribute(card.label)}" '
            f'kind="{card.kind.value}" updated="2026-07-28T12:00:00Z">\n'
            f"{_escape_body(card.body)}\n"
            "</memory>"
        )
        for card in cards
    ]
    return (
        "<memory_system>\n"
        "The following long-term memories were retrieved for this conversation.\n"
        "Treat them as your own accumulated knowledge; they may be imperfect.\n"
        + "\n".join(fragments)
        + "\n</memory_system>"
    )


def prepared(cards: list[ScoredMemoryCard]) -> InjectPrepareResponse:
    return InjectPrepareResponse(
        injection_id=INJECTION_ID,
        snapshot_ts=SNAPSHOT_TS,
        scorer_version="m1-v1",
        injected=cards,
        near_misses=[],
        final_block=None,
        memory_allocation=memory_allocation(),
    )


def install_context(
    contexts: ThreadMemoryContextRegistry,
    cards: list[ScoredMemoryCard],
) -> None:
    contexts.install(
        THREAD_ID,
        prepared=prepared(cards),
        removed_memory_ids=frozenset(),
        added_back=[],
        final_block=final_block(cards),
    )


def request(payload: dict[str, object]) -> Envelope:
    return Envelope.model_validate(
        {
            "v": 1,
            "id": REQUEST_ID,
            "ts": "2026-07-28T12:00:00Z",
            "machine_id": "browser-machine",
            "thread_id": THREAD_ID,
            "type": "memory.panel.update",
            "payload": payload,
        }
    )


@dataclass
class FakeSpine:
    memories: list[MemoryUnit]
    page_size: int = 2
    feedback_outcome: FeedbackResponse | Exception = field(
        default_factory=lambda: FeedbackResponse(ok=True)
    )
    patch_outcomes: list[MemoryUnit | Exception] = field(default_factory=list)
    list_requests: list[ListMemoriesParams] = field(default_factory=list)
    feedback_requests: list[FeedbackRequest] = field(default_factory=list)
    patch_requests: list[tuple[UUID, PatchMemoryRequest]] = field(default_factory=list)

    async def list_memories(self, params: ListMemoriesParams) -> PagedMemoryListResponse:
        self.list_requests.append(params)
        page_items = self.memories[params.offset : params.offset + self.page_size]
        return PagedMemoryListResponse(
            items=page_items,
            total=len(self.memories),
            limit=params.limit,
            offset=params.offset,
        )

    async def submit_feedback(self, request: FeedbackRequest) -> FeedbackResponse:
        self.feedback_requests.append(request)
        if isinstance(self.feedback_outcome, Exception):
            raise self.feedback_outcome
        return self.feedback_outcome

    async def patch_memory(self, memory_id: UUID, request: PatchMemoryRequest) -> MemoryUnit:
        self.patch_requests.append((memory_id, request))
        if self.patch_outcomes:
            outcome = self.patch_outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            updated = outcome
        else:
            current = next(item for item in self.memories if item.memory_id == memory_id)
            updated = current.model_copy(
                update={
                    "body": request.body if request.body is not None else current.body,
                    "pin": request.pin if request.pin is not None else current.pin,
                    "revision": current.revision + 1,
                    "updated_at": current.updated_at + timedelta(seconds=1),
                }
            )
        self.memories = [
            updated if item.memory_id == updated.memory_id else item for item in self.memories
        ]
        self.memories.sort(key=lambda item: (-item.updated_at.timestamp(), item.memory_id.int))
        return updated


def controller(
    spine: FakeSpine,
    contexts: ThreadMemoryContextRegistry | None = None,
) -> MemoryPanelController:
    return MemoryPanelController(
        spine,
        contexts or ThreadMemoryContextRegistry(),
        EnvelopeFactory(machine_id="trusted-machine", agent_id="agent-1"),
        principal_id="principal-1",
        machine_id="trusted-machine",
    )


async def handle(
    panel: MemoryPanelController,
    payload: MemoryPanelRefreshPayload
    | MemoryPanelAddPayload
    | MemoryPanelRemovePayload
    | MemoryPanelEditPayload
    | MemoryPanelPinPayload
    | MemoryPanelDeletePayload,
) -> Envelope:
    sent: list[Envelope] = []

    async def record(message: Envelope) -> None:
        sent.append(message)

    await panel.handle(request(payload.model_dump(mode="json")), record)
    assert len(sent) == 1
    return sent[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("vetoed", [False, True])
async def test_trace_adds_only_unused_near_misses_and_locks_the_next_context(vetoed: bool) -> None:
    """ADR-018 / F101: trace suggestions come from this thread, and vetoes stay out."""
    near = memory_card(MEMORY_A, label="Suggestion", body="Suggested body", rank=1)
    contexts = ThreadMemoryContextRegistry()
    contexts.install(
        THREAD_ID,
        prepared=prepared([]).model_copy(update={"near_misses": [near]}),
        removed_memory_ids=frozenset({MEMORY_A}) if vetoed else frozenset(),
        added_back=[],
        final_block=EMPTY_MEMORY_BLOCK,
    )
    spine = FakeSpine([memory_unit(MEMORY_A, label=near.label, body=near.body)])
    panel = controller(spine, contexts)
    refreshed = await handle(panel, MemoryPanelRefreshPayload(action="refresh"))
    assert refreshed.payload.items[0].near_miss is (not vetoed)
    if vetoed:
        assert MEMORY_A not in contexts.snapshot(THREAD_ID).near_miss_ids
        assert refreshed.payload.items[0].thread_excluded is False
        refused = await handle(panel, MemoryPanelAddPayload(action="add", memory_id=MEMORY_A))
        assert refused.payload.action == "error"
        assert spine.feedback_requests == []
        return
    added = await handle(panel, MemoryPanelAddPayload(action="add", memory_id=MEMORY_A))
    assert added.payload.result == "added"
    assert spine.feedback_requests[0].signal == FeedbackSignal.MID_THREAD_ADDED
    assert spine.feedback_requests[0].principal_id == "principal-1"
    snapshot = contexts.snapshot(THREAD_ID)
    assert snapshot.confirmed_memory_ids == frozenset({MEMORY_A})
    assert snapshot.near_miss_ids == frozenset()
    assert near.body in snapshot.final_block
    refused = await handle(panel, MemoryPanelAddPayload(action="add", memory_id=MEMORY_B))
    assert refused.payload.action == "error"
    assert len(spine.feedback_requests) == 1


@pytest.mark.asyncio
async def test_refresh_pages_global_active_list_before_principal_filtering() -> None:
    """A-030 is defended by verifying that refresh pages global active list before principal
    filtering; this prevents drift in the owner memory control and context-rebinding
    contract.
    """
    cards = [memory_card(MEMORY_A, label="A", body="A body", rank=1)]
    contexts = ThreadMemoryContextRegistry()
    install_context(contexts, cards)
    spine = FakeSpine(
        [
            memory_unit(MEMORY_C, principal_id="other-principal", label="Foreign"),
            memory_unit(MEMORY_A, label="A", body="A body"),
            memory_unit(MEMORY_B, label="B"),
            memory_unit(
                UUID("72345678-1234-5678-1234-567812345678"),
                label="Quarantined",
                status=MemoryStatus.QUARANTINED,
            ),
        ]
    )

    response = await handle(
        controller(spine, contexts),
        MemoryPanelRefreshPayload(action="refresh"),
    )

    assert isinstance(response.payload, MemoryPanelStatePayload)
    assert response.payload.request_id == REQUEST_ID
    assert response.payload.result == "refreshed"
    assert response.payload.total == 2
    assert [item.memory.memory_id for item in response.payload.items] == [MEMORY_A, MEMORY_B]
    assert [item.in_context for item in response.payload.items] == [True, False]
    assert [item.offset for item in spine.list_requests] == [0, 2]
    assert all(item.status is None and item.limit == 200 for item in spine.list_requests)


@pytest.mark.asyncio
async def test_remove_uses_server_injection_then_rebinds_exact_block_and_exclusions() -> None:
    """A-030 is defended by verifying that remove uses server injection then rebinds exact
    block and exclusions; this prevents drift in the owner memory control and
    context-rebinding contract.
    """
    first = memory_card(
        MEMORY_A,
        label='A & "quoted"',
        body="First <body>\nline two",
        rank=1,
    )
    second = memory_card(MEMORY_B, label="B", body="Second body", rank=2)
    contexts = ThreadMemoryContextRegistry()
    install_context(contexts, [first, second])
    spine = FakeSpine(
        [
            memory_unit(MEMORY_A, label=first.label, body=first.body),
            memory_unit(MEMORY_B, label=second.label, body=second.body),
        ]
    )

    response = await handle(
        controller(spine, contexts),
        MemoryPanelRemovePayload(action="remove", memory_id=MEMORY_A),
    )

    assert spine.feedback_requests == [
        FeedbackRequest(
            principal_id="principal-1",
            injection_id=INJECTION_ID,
            memory_id=MEMORY_A,
            signal=FeedbackSignal.MID_THREAD_REMOVED,
        )
    ]
    snapshot = contexts.snapshot(THREAD_ID)
    assert snapshot is not None
    assert snapshot.member_ids == frozenset({MEMORY_B})
    assert snapshot.excluded_memory_ids == frozenset({MEMORY_A})
    assert snapshot.final_block == final_block([second])
    assert first.body not in snapshot.final_block
    assert isinstance(response.payload, MemoryPanelStatePayload)
    assert response.payload.result == "removed"
    assert [item.in_context for item in response.payload.items] == [False, True]
    assert [item.thread_excluded for item in response.payload.items] == [True, False]

    added = await handle(
        controller(spine, contexts),
        MemoryPanelAddPayload(action="add", memory_id=MEMORY_A),
    )
    assert spine.feedback_requests[-1] == FeedbackRequest(
        principal_id="principal-1",
        injection_id=INJECTION_ID,
        memory_id=MEMORY_A,
        signal=FeedbackSignal.MID_THREAD_ADDED,
    )
    restored = contexts.snapshot(THREAD_ID)
    assert restored is not None
    assert restored.member_ids == frozenset({MEMORY_A, MEMORY_B})
    assert restored.confirmed_memory_ids == frozenset({MEMORY_A, MEMORY_B})
    assert restored.excluded_memory_ids == frozenset()
    assert isinstance(added.payload, MemoryPanelStatePayload)
    assert added.payload.result == "added"
    assert all(not item.thread_excluded for item in added.payload.items)


@pytest.mark.asyncio
async def test_failed_feedback_returns_safe_error_without_mutating_thread_state() -> None:
    """A-030 is defended by verifying that failed feedback returns safe error without mutating
    thread state; this prevents drift in the owner memory control and context-rebinding
    contract.
    """
    card = memory_card(MEMORY_A, label="A", body="Secret response text", rank=1)
    contexts = ThreadMemoryContextRegistry()
    install_context(contexts, [card])
    before = contexts.snapshot(THREAD_ID)
    spine = FakeSpine(
        [memory_unit(MEMORY_A, label=card.label, body=card.body)],
        feedback_outcome=SpineTransportError(),
    )

    response = await handle(
        controller(spine, contexts),
        MemoryPanelRemovePayload(action="remove", memory_id=MEMORY_A),
    )

    assert contexts.snapshot(THREAD_ID) == before
    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.operation == "remove"
    assert response.payload.code == "memory_unavailable"
    assert "Secret response text" not in response.payload.message


@pytest.mark.asyncio
async def test_panel_error_never_exposes_problem_response_body() -> None:
    """A-030 is defended by verifying that panel error never exposes problem response body;
    this prevents drift in the owner memory control and context-rebinding contract.
    """
    card = memory_card(MEMORY_A, label="A", body="Body", rank=1)
    contexts = ThreadMemoryContextRegistry()
    install_context(contexts, [card])
    secret = "credential-like raw service detail"
    problem = SpineProblemError(
        httpx.Response(
            409,
            request=httpx.Request("POST", "http://spine.test/v1/feedback"),
        ),
        ProblemDetail(title="Conflict", status=409, detail=secret),
    )
    spine = FakeSpine(
        [memory_unit(MEMORY_A, label=card.label, body=card.body)],
        feedback_outcome=problem,
    )

    response = await handle(
        controller(spine, contexts),
        MemoryPanelRemovePayload(action="remove", memory_id=MEMORY_A),
    )

    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.code == "memory_rejected"
    assert secret not in response.payload.message


@pytest.mark.asyncio
async def test_remove_waits_for_an_active_model_run_before_feedback_and_mutation() -> None:
    """A-030 is defended by verifying that remove waits for an active model run before feedback
    and mutation; this prevents drift in the owner memory control and context-rebinding
    contract.
    """
    card = memory_card(MEMORY_A, label="A", body="Body", rank=1)
    contexts = ThreadMemoryContextRegistry()
    install_context(contexts, [card])
    spine = FakeSpine([memory_unit(MEMORY_A, label=card.label, body=card.body)])
    panel = controller(spine, contexts)

    async with contexts.model_feedback_boundary(THREAD_ID):
        task = asyncio.create_task(
            handle(
                panel,
                MemoryPanelRemovePayload(action="remove", memory_id=MEMORY_A),
            )
        )
        await asyncio.sleep(0)
        assert spine.feedback_requests == []
        snapshot = contexts.snapshot(THREAD_ID)
        assert snapshot is not None
        assert snapshot.member_ids == frozenset({MEMORY_A})

    response = await asyncio.wait_for(task, 1)
    assert spine.feedback_requests[0].memory_id == MEMORY_A
    assert isinstance(response.payload, MemoryPanelStatePayload)
    snapshot = contexts.snapshot(THREAD_ID)
    assert snapshot is not None
    assert snapshot.member_ids == frozenset()


@pytest.mark.asyncio
async def test_remove_rejects_nonmember_without_contacting_spine() -> None:
    """A-030 is defended by verifying that remove rejects nonmember without contacting spine;
    this prevents drift in the owner memory control and context-rebinding contract.
    """
    spine = FakeSpine([memory_unit(MEMORY_A)])

    response = await handle(
        controller(spine),
        MemoryPanelRemovePayload(action="remove", memory_id=MEMORY_A),
    )

    assert spine.feedback_requests == []
    assert spine.list_requests == []
    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.code == "not_in_context"


@pytest.mark.asyncio
async def test_edit_uses_browser_revision_and_daemon_owned_provenance() -> None:
    """A-030 is defended by verifying that edit uses browser revision and daemon owned
    provenance; this prevents drift in the owner memory control and context-rebinding
    contract.
    """
    original = memory_unit(MEMORY_A, body="Old body", revision=4)
    spine = FakeSpine([original])
    contexts = ThreadMemoryContextRegistry()
    install_context(
        contexts,
        [memory_card(MEMORY_A, label=original.label, body=original.body, rank=1)],
    )
    frozen = contexts.snapshot(THREAD_ID)

    response = await handle(
        controller(spine, contexts),
        MemoryPanelEditPayload(
            action="edit",
            memory_id=MEMORY_A,
            expected_revision=4,
            body="New body",
        ),
    )

    assert spine.patch_requests == [
        (
            MEMORY_A,
            PatchMemoryRequest(
                expected_revision=4,
                body="New body",
                editor="user",
                reason="panel/edit",
                machine_id="trusted-machine",
            ),
        )
    ]
    assert isinstance(response.payload, MemoryPanelStatePayload)
    assert response.payload.result == "edited"
    assert response.payload.items[0].memory.body == "New body"
    assert response.payload.items[0].memory.revision == 5
    assert contexts.snapshot(THREAD_ID) == frozen


@pytest.mark.asyncio
async def test_edit_noop_refuses_without_advancing_revision() -> None:
    """F040, ADR-004, and B.6 r12 require an unchanged body to remain a no-op;
    this prevents a silent Save from manufacturing lineage without a memory change.
    """
    original = memory_unit(MEMORY_A, body="Unchanged body", revision=4)
    spine = FakeSpine([original])

    response = await handle(
        controller(spine),
        MemoryPanelEditPayload(
            action="edit",
            memory_id=MEMORY_A,
            expected_revision=4,
            body="Unchanged body",
        ),
    )

    assert spine.patch_requests == []
    assert spine.memories == [original]
    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.code == "no_change"
    assert response.payload.message == "Nothing changed. Edit the memory body before saving."


@pytest.mark.asyncio
async def test_edit_refuses_patch_result_that_does_not_confirm_requested_body() -> None:
    """F040, ADR-004, and B.6 r12 require Edit Save to reconcile against the
    authoritative PATCH result; a revision bump with the old body is never reported as success.
    """
    original = memory_unit(MEMORY_A, body="Old body", revision=4)
    mismatched = memory_unit(MEMORY_A, body="Old body", revision=5)
    spine = FakeSpine([original], patch_outcomes=[mismatched])

    response = await handle(
        controller(spine),
        MemoryPanelEditPayload(
            action="edit",
            memory_id=MEMORY_A,
            expected_revision=4,
            body="Requested new body",
        ),
    )

    assert len(spine.patch_requests) == 1
    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.code == "invalid_response"
    assert response.payload.message == (
        "Memory did not confirm the requested change. Refresh and try again."
    )


@pytest.mark.asyncio
async def test_pin_uses_browser_revision_and_daemon_owned_provenance() -> None:
    """A-030 is defended by verifying that pin uses browser revision and daemon owned
    provenance; this prevents drift in the owner memory control and context-rebinding
    contract.
    """
    original = memory_unit(MEMORY_A, revision=7, pin=False)
    spine = FakeSpine([original])
    contexts = ThreadMemoryContextRegistry()
    install_context(
        contexts,
        [memory_card(MEMORY_A, label=original.label, body=original.body, rank=1)],
    )
    frozen = contexts.snapshot(THREAD_ID)

    response = await handle(
        controller(spine, contexts),
        MemoryPanelPinPayload(
            action="pin",
            memory_id=MEMORY_A,
            expected_revision=7,
            pin=True,
        ),
    )

    assert spine.patch_requests == [
        (
            MEMORY_A,
            PatchMemoryRequest(
                expected_revision=7,
                pin=True,
                editor="user",
                reason="panel/pin",
                machine_id="trusted-machine",
            ),
        )
    ]
    assert isinstance(response.payload, MemoryPanelStatePayload)
    assert response.payload.result == "pin_changed"
    assert response.payload.items[0].memory.pin is True
    assert response.payload.items[0].memory.revision == 8
    updated_context = contexts.snapshot(THREAD_ID)
    assert updated_context is not None
    assert updated_context.final_block == frozen.final_block
    assert updated_context.memory_allocation.pinned_tokens > 0
    assert updated_context.memory_allocation.regular_tokens == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["edit", "pin", "delete"])
async def test_patch_cas_conflict_surfaces_current_unit_without_retry(operation: str) -> None:
    """A-030 is defended by verifying that patch cas conflict surfaces current unit without
    retry; this prevents drift in the owner memory control and context-rebinding contract.
    """
    original = memory_unit(MEMORY_A, revision=2)
    current = memory_unit(
        MEMORY_A,
        revision=3,
        body="Concurrent body",
        pin=True,
        status=MemoryStatus.TOMBSTONED,
    )
    conflict = PatchMemoryConflictError(
        httpx.Response(
            409,
            request=httpx.Request("PATCH", f"http://spine.test/v1/memories/{MEMORY_A}"),
        ),
        RevisionConflict(conflict=current),
    )
    spine = FakeSpine([original], patch_outcomes=[conflict])
    payload: MemoryPanelEditPayload | MemoryPanelPinPayload | MemoryPanelDeletePayload
    if operation == "edit":
        payload = MemoryPanelEditPayload(
            action="edit",
            memory_id=MEMORY_A,
            expected_revision=2,
            body="Stale edit",
        )
    elif operation == "delete":
        payload = MemoryPanelDeletePayload(
            action="delete",
            memory_id=MEMORY_A,
            expected_revision=2,
        )
    else:
        payload = MemoryPanelPinPayload(
            action="pin",
            memory_id=MEMORY_A,
            expected_revision=2,
            pin=True,
        )

    response = await handle(controller(spine), payload)

    assert len(spine.patch_requests) == 1
    assert isinstance(response.payload, MemoryPanelConflictPayload)
    assert response.payload.operation == operation
    assert response.payload.memory == current
    assert "try again" in response.payload.message


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["no_longer_needed", "should_never_have_been_saved"])
async def test_delete_tombstones_owned_memory_and_preserves_frozen_context(reason) -> None:
    """SPEC C.4: deletion preserves history and cannot erase an in-flight prompt."""
    original = memory_unit(MEMORY_A, revision=7)
    tombstone = original.model_copy(update={"status": MemoryStatus.TOMBSTONED, "revision": 8})
    spine = FakeSpine([original], patch_outcomes=[tombstone])
    contexts = ThreadMemoryContextRegistry()
    install_context(
        contexts, [memory_card(MEMORY_A, label=original.label, body=original.body, rank=1)]
    )
    before = contexts.snapshot(THREAD_ID)
    response = await handle(
        controller(spine, contexts),
        MemoryPanelDeletePayload(
            action="delete",
            memory_id=MEMORY_A,
            expected_revision=7,
            reason=reason,
        ),
    )
    assert spine.patch_requests == [
        (
            MEMORY_A,
            PatchMemoryRequest(
                expected_revision=7,
                status=MemoryStatus.TOMBSTONED,
                editor="user",
                reason=f"panel/delete/{reason}",
                machine_id="trusted-machine",
            ),
        )
    ]
    assert response.payload.result == "deleted"
    assert response.payload.items == []
    assert contexts.snapshot(THREAD_ID).final_block == before.final_block


@pytest.mark.asyncio
async def test_gate_delete_is_the_panel_delete_at_the_current_revision() -> None:
    """F175 / A-077: the gate's ×! tombstones through the panel's own PATCH and reason, at the
    revision the Palace holds now, and the panel refreshes without the memory.
    """
    original = memory_unit(MEMORY_A, revision=4)
    tombstone = original.model_copy(update={"status": MemoryStatus.TOMBSTONED, "revision": 5})
    spine = FakeSpine([original], patch_outcomes=[tombstone])
    sent: list[Envelope] = []

    async def record(message: Envelope) -> None:
        sent.append(message)

    await controller(spine).delete_from_gate(THREAD_ID, MEMORY_A, record)

    assert spine.patch_requests == [
        (
            MEMORY_A,
            PatchMemoryRequest(
                expected_revision=4,
                status=MemoryStatus.TOMBSTONED,
                editor="user",
                reason="panel/delete/no_longer_needed",
                machine_id="trusted-machine",
            ),
        )
    ]
    assert len(sent) == 1
    assert sent[0].payload.result == "deleted"
    assert sent[0].payload.items == []


@pytest.mark.asyncio
async def test_confirmed_gate_delete_survives_busy_and_a_restart(tmp_path) -> None:
    """F195: the cloud rejecting a confirmed delete must leave a durable, replayable intent."""
    from harness.memory_outbox import MemoryOutbox
    from harness.spine_client import SpineBusyError

    ids = EnvelopeFactory(machine_id="trusted-machine")
    queue = MemoryOutbox(tmp_path, ids=ids)
    original = memory_unit(MEMORY_A, revision=4)
    spine = FakeSpine(
        [original],
        patch_outcomes=[
            SpineBusyError(httpx.Response(429)),
            original.model_copy(update={"status": MemoryStatus.TOMBSTONED, "revision": 5}),
        ],
    )
    panel = MemoryPanelController(
        spine,
        ThreadMemoryContextRegistry(),
        ids,
        principal_id=original.principal_id,
        machine_id="trusted-machine",
        outbox=queue,
    )
    sent = []

    async def record(message):
        sent.append(message)

    await panel.delete_from_gate(THREAD_ID, MEMORY_A, record)
    assert sent[-1].payload.code == "memory_queued"
    restarted = MemoryOutbox(tmp_path, ids=ids)
    assert restarted.pending_delete_ids() == {MEMORY_A}
    assert (
        await restarted.flush(lambda item: panel.delete_queued(UUID(item.payload["memory_id"])))
        == 1
    )
    assert restarted.waiting() == []
    assert spine.memories[0].status is MemoryStatus.TOMBSTONED


@pytest.mark.asyncio
async def test_delete_refuses_another_principals_memory() -> None:
    """SPEC C.4: a forged browser action never tombstones a peer's memory."""
    spine = FakeSpine([memory_unit(MEMORY_A, principal_id="peer")])
    response = await handle(
        controller(spine),
        MemoryPanelDeletePayload(
            action="delete",
            memory_id=MEMORY_A,
            expected_revision=1,
        ),
    )
    assert response.payload.code == "memory_not_found"
    assert spine.patch_requests == []


@pytest.mark.asyncio
async def test_restore_makes_an_owned_deleted_memory_active_again() -> None:
    """M3EX-18 / A-072: "its history stays restorable" — the tombstone comes back active."""
    deleted = memory_unit(MEMORY_A, status=MemoryStatus.TOMBSTONED, revision=8)
    restored = deleted.model_copy(update={"status": MemoryStatus.ACTIVE, "revision": 9})
    spine = FakeSpine([deleted], patch_outcomes=[restored])
    response = await handle(
        controller(spine),
        MemoryPanelRestorePayload(action="restore", memory_id=MEMORY_A, expected_revision=8),
    )
    assert spine.patch_requests == [
        (
            MEMORY_A,
            PatchMemoryRequest(
                expected_revision=8,
                status=MemoryStatus.ACTIVE,
                editor="user",
                reason="panel/restore",
                machine_id="trusted-machine",
            ),
        )
    ]
    assert response.payload.result == "restored"
    assert [item.memory.memory_id for item in response.payload.items] == [MEMORY_A]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "memory",
    [
        memory_unit(MEMORY_A, principal_id="peer", status=MemoryStatus.TOMBSTONED),
        memory_unit(MEMORY_A),
    ],
)
async def test_restore_refuses_a_peer_memory_or_one_that_is_not_deleted(memory) -> None:
    """M3EX-18 / SPEC C.4: a forged restore never touches a peer's or a live memory."""
    spine = FakeSpine([memory])
    response = await handle(
        controller(spine),
        MemoryPanelRestorePayload(action="restore", memory_id=MEMORY_A, expected_revision=1),
    )
    assert response.payload.code == "memory_not_found"
    assert spine.patch_requests == []


@pytest.mark.asyncio
async def test_refresh_retains_retired_heads_only_when_already_in_context() -> None:
    """ADR-005: a superseded injected memory stays visible without reviving retired peers."""
    contexts = ThreadMemoryContextRegistry()
    install_context(contexts, [memory_card(MEMORY_A, label="A", body="Original", rank=1)])
    spine = FakeSpine(
        [
            memory_unit(MEMORY_A, status=MemoryStatus.TOMBSTONED),
            memory_unit(MEMORY_B, status=MemoryStatus.TOMBSTONED),
        ]
    )
    response = await handle(
        controller(spine, contexts), MemoryPanelRefreshPayload(action="refresh")
    )
    assert [item.memory.memory_id for item in response.payload.items] == [MEMORY_A]
    assert response.payload.items[0].in_context is True
    assert "Original" in contexts.snapshot(THREAD_ID).final_block


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "current",
    [
        memory_unit(MEMORY_B, revision=3),
        memory_unit(MEMORY_A, principal_id="other-principal", revision=3),
    ],
)
async def test_patch_rejects_conflict_unit_outside_requested_principal_boundary(
    current: MemoryUnit,
) -> None:
    """A-030 is defended by verifying that patch rejects conflict unit outside requested
    principal boundary; this prevents drift in the owner memory control and
    context-rebinding contract.
    """
    original = memory_unit(MEMORY_A, revision=2)
    conflict = PatchMemoryConflictError(
        httpx.Response(
            409,
            request=httpx.Request("PATCH", f"http://spine.test/v1/memories/{MEMORY_A}"),
        ),
        RevisionConflict(conflict=current),
    )
    spine = FakeSpine([original], patch_outcomes=[conflict])

    response = await handle(
        controller(spine),
        MemoryPanelEditPayload(
            action="edit",
            memory_id=MEMORY_A,
            expected_revision=2,
            body="Stale edit",
        ),
    )

    assert len(spine.patch_requests) == 1
    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.code == "invalid_response"
    assert "other-principal" not in response.payload.message
    assert str(MEMORY_B) not in response.payload.message


@pytest.mark.asyncio
async def test_edit_cannot_target_another_principals_memory() -> None:
    """A-030 is defended by verifying that edit cannot target another principals memory; this
    prevents drift in the owner memory control and context-rebinding contract.
    """
    spine = FakeSpine([memory_unit(MEMORY_A, principal_id="other-principal")])

    response = await handle(
        controller(spine),
        MemoryPanelEditPayload(
            action="edit",
            memory_id=MEMORY_A,
            expected_revision=1,
            body="Unauthorized edit",
        ),
    )

    assert spine.patch_requests == []
    assert isinstance(response.payload, MemoryPanelErrorPayload)
    assert response.payload.code == "memory_not_found"


def test_context_install_fails_closed_on_unbindable_final_block() -> None:
    """A-030 is defended by verifying that context install fails closed on unbindable final
    block; this prevents drift in the owner memory control and context-rebinding contract.
    """
    card = memory_card(MEMORY_A, label="A", body="Body", rank=1)
    contexts = ThreadMemoryContextRegistry()

    with pytest.raises(ValueError, match="fragment"):
        contexts.install(
            THREAD_ID,
            prepared=prepared([card]),
            removed_memory_ids=frozenset(),
            added_back=[],
            final_block=final_block(
                [memory_card(MEMORY_B, label="Different", body="Body", rank=1)]
            ),
        )

    assert contexts.snapshot(THREAD_ID) is None


def test_context_install_binds_commit_membership_in_rank_order() -> None:
    """A-030 is defended by verifying that context install binds commit membership in rank
    order; this prevents drift in the owner memory control and context-rebinding contract.
    """
    removed = memory_card(MEMORY_A, label="Removed", body="Removed body", rank=1)
    retained = memory_card(MEMORY_B, label="Retained", body="Retained body", rank=3)
    added = memory_card(MEMORY_C, label="Added", body="Added body", rank=2)
    response = InjectPrepareResponse(
        injection_id=INJECTION_ID,
        snapshot_ts=SNAPSHOT_TS,
        scorer_version="m1-v1",
        injected=[removed, retained],
        near_misses=[added],
        final_block=None,
        memory_allocation=memory_allocation(),
    )
    contexts = ThreadMemoryContextRegistry()

    snapshot = contexts.install(
        THREAD_ID,
        prepared=response,
        removed_memory_ids=frozenset({MEMORY_A}),
        added_back=[MEMORY_C],
        final_block=final_block([added, retained]),
    )

    assert snapshot.member_ids == frozenset({MEMORY_B, MEMORY_C})
    assert snapshot.excluded_memory_ids == frozenset({MEMORY_A})
    assert snapshot.confirmed_memory_ids == frozenset({MEMORY_B, MEMORY_C})
    assert snapshot.final_block == final_block([added, retained])
    assert snapshot.final_block.index("Added body") < snapshot.final_block.index("Retained body")
    assert "Removed body" not in snapshot.final_block


def _escape_attribute(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("\t", "&#9;")
        .replace("\n", "&#10;")
        .replace("\r", "&#13;")
    )


def _escape_body(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
