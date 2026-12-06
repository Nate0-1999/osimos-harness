import inspect
from copy import deepcopy
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError

from harness.spine_client import (
    CreatedMemoryResponse,
    CreateMemoryConflict,
    CreateMemoryRequest,
    DuplicateMemoryConflict,
    InjectCommitResponse,
    InjectionEventAnnotationInput,
    InjectionEventAnnotationsRequest,
    InjectionEventAnnotationsResponse,
    InjectPrepareRequest,
    InjectPrepareResponse,
    LabelConflict,
    ListMemoriesParams,
    MemoryAllocation,
    MemoryCard,
    MemoryKind,
    MemorySplitChild,
    MemorySplitRequest,
    MemorySplitResponse,
    MemoryUnit,
    PagedMemoryListResponse,
    PatchMemoryConflict,
    PatchMemoryRequest,
    PatchMemoryResponse,
    RetrainResponse,
    RevisionConflict,
    SearchRequest,
    SearchResponse,
    SimilarMemoriesResponse,
    SpineClient,
)


def memory_unit_payload() -> dict[str, object]:
    return {
        "memory_id": "12345678-1234-5678-1234-567812345678",
        "principal_id": "principal-1",
        "label": "Editor preference",
        "body": "The user prefers tabs.",
        "kind": "preference",
        "keywords": ["editor", "tabs"],
        "project_key": None,
        "thread_origin": None,
        "origin_thread_id": None,
        "origin_path": None,
        "origin_location": None,
        "pin": False,
        "status": "active",
        "revision": 1,
        "stats": {
            "injections": 0,
            "removals": 0,
            "citations": 0,
            "never_kills": 0,
            "last_injected_at": None,
        },
        "bias": 0.0,
        "embedding_model": "text-embedding-3-small",
        "created_at": "2026-07-17T12:00:00Z",
        "updated_at": "2026-07-17T12:00:00Z",
    }


def memory_allocation() -> MemoryAllocation:
    return MemoryAllocation(
        memory_context_share=0.10,
        share_tokens=100,
        regular_tokens=1,
        pinned_tokens=0,
        total_tokens=1,
        pinned_overflow_tokens=0,
    )


def similarity_card_payload() -> dict[str, object]:
    return {
        "memory_id": "12345678-1234-5678-1234-567812345678",
        "label": "Editor preference",
        "body": "The user prefers tabs.",
        "kind": "preference",
        "pin": False,
        "score": 0.87,
        "features": None,
        "rank": None,
    }


def scored_card_payload() -> dict[str, object]:
    payload = similarity_card_payload()
    payload["features"] = {
        "sem": 0.9,
        "kw": 0.5,
        "time": 1.0,
        "proj": 0.5,
        "freq": 0.0,
        "hist": 0.0,
    }
    payload["rank"] = 1
    return payload


def test_client_exposes_all_spine_routes() -> None:
    """SPEC C.4 is defended by verifying that client exposes all spine routes; this prevents
    drift in the typed Harness-Spine client contract.
    """
    methods = {
        name
        for name, value in inspect.getmembers(SpineClient, inspect.iscoroutinefunction)
        if not name.startswith("_")
    }

    assert methods == {
        "aclose",
        "agent_prompts",
        "save_agent_prompt",
        "jobs",
        "job_write",
        "prepare_injection",
        "restore_injection",
        "conversations",
        "commit_injection",
        "submit_answer",
        "submit_feedback",
        "annotate_injection_events",
        "create_memory",
        "create_memory_split",
        "patch_memory",
        "list_memories",
        "search",
        "record_spend_events",
        "record_invoice",
        "reconcile_spend",
        "spend_table",
        "vitals_snapshot",
        "thread_vitals_snapshot",
        "memory_graph",
        "memory_scores",
        "scorer_console",
        "retrain",
        "start_retrain_job",
        "retrain_job",
        "notify_compaction",
        "compaction_policy",
        "compaction_backtest",
        "create_scorer_config",
        "simulate_scorer",
        "audition_scorer",
        "activate_scorer_config",
        "conversation_extraction",
        "extractor_model_policy",
        "extraction_idle_cutoff",
        "extractor_configuration",
        "create_extraction",
        "backfill_projects",
        "remember",
        "seed_document",
        "approval_queue",
        "curator_activity",
        "curator_model_policy",
        "curator_progress",
        "stage_symphony_memory",
        "visible_symphony_memories",
        "resolve_symphony_run",
        "decide_queue_item",
        "queue_feedback",
        "decide_queue_batch",
        "append_transcripts",
        "transcripts",
        "transcript_status",
    }


def test_injection_event_annotations_preserve_fingerprints_and_provenance() -> None:
    """A-053/F033: send the complete write intent to Palace's atomic annotation boundary."""
    annotation = InjectionEventAnnotationInput(
        target_event_uid="01KY2JE3JKY1MXYCKVZ93KY399",
        expected_principal_id="d1-4f6500c7-336f-4ce4-871b-9f31ef770f9f",
        expected_machine_id="d1-relay",
        reason="Legacy D1 deploy verification artifact.",
        annotator_principal_id="m2za-sop-verification",
        annotator_machine_id="m2za-sop-verification",
        annotator_origin_agent="verification:m2za",
    )
    request = InjectionEventAnnotationsRequest(annotations=[annotation])

    assert request.model_dump(mode="json") == {
        "annotations": [
            {
                "target_event_uid": "01KY2JE3JKY1MXYCKVZ93KY399",
                "expected_principal_id": "d1-4f6500c7-336f-4ce4-871b-9f31ef770f9f",
                "expected_machine_id": "d1-relay",
                "reason": "Legacy D1 deploy verification artifact.",
                "annotator_principal_id": "m2za-sop-verification",
                "annotator_machine_id": "m2za-sop-verification",
                "annotator_origin_agent": "verification:m2za",
            }
        ]
    }
    historical_fingerprint = InjectionEventAnnotationInput(
        **{
            **annotation.model_dump(),
            "expected_principal_id": " ",
            "expected_machine_id": "",
        }
    )
    assert historical_fingerprint.expected_principal_id == " "
    assert historical_fingerprint.expected_machine_id == ""
    assert InjectionEventAnnotationsResponse(accepted=1).accepted == 1
    with pytest.raises(ValidationError):
        InjectionEventAnnotationsResponse(accepted="1")


def test_retrain_response_keeps_learning_receipts_strict_and_server_authored() -> None:
    """A-051/P1.2.3: preserve server receipt data without coercing its measured counts."""
    payload = {
        "status": "proposed",
        "incumbent_version": "v0",
        "proposal_version": "m2f-a1",
        "eligible_dispositions": 25,
        "training_dispositions": 20,
        "holdout_dispositions": 5,
        "training_pairs": 12,
        "incumbent": {
            "disagreements": 2,
            "weighted_disagreements": "1.25",
            "injected_tokens": 400,
        },
        "challenger": {
            "disagreements": 1,
            "weighted_disagreements": "0.5",
            "injected_tokens": 400,
        },
        "reason": "challenger won replay and remains inactive pending owner activation",
    }

    receipt = RetrainResponse.model_validate(payload)

    assert receipt.proposal_version == "m2f-a1"
    coerced = deepcopy(payload)
    coerced["eligible_dispositions"] = "25"
    with pytest.raises(ValidationError):
        RetrainResponse.model_validate(coerced)


def test_prepare_request_mirrors_named_c4_fields() -> None:
    """SPEC C.4 is defended by verifying that prepare request mirrors named c4 fields; this
    prevents drift in the typed Harness-Spine client contract.
    """
    request = InjectPrepareRequest(
        thread_id="12345678-1234-5678-1234-567812345678",
        agent_id="agent-1",
        machine_id="machine-1",
        principal_id="principal-1",
        prompt="hello",
        model_context_tokens=200_000,
    )

    assert set(request.model_dump(exclude_none=True, exclude_defaults=True)) == {
        "thread_id",
        "agent_id",
        "machine_id",
        "principal_id",
        "prompt",
        "model_context_tokens",
    }


def test_memory_unit_is_the_shared_c4_shape() -> None:
    """SPEC C.4 is defended by verifying that memory unit is the shared c4 shape; this prevents
    drift in the typed Harness-Spine client contract.
    """
    unit = MemoryUnit.model_validate(memory_unit_payload())

    assert set(unit.model_dump()) == {
        "memory_id",
        "principal_id",
        "label",
        "body",
        "kind",
        "keywords",
        "project_key",
        "thread_origin",
        "origin_thread_id",
        "origin_path",
        "origin_location",
        "origin_locations",
        "pin",
        "status",
        "revision",
        "stats",
        "bias",
        "embedding_model",
        "created_at",
        "updated_at",
    }
    assert "embedding" not in MemoryUnit.model_fields


def test_dedup_and_search_cards_require_nullable_features_and_rank() -> None:
    """SPEC C.4 is defended by verifying that dedup and search cards require nullable features
    and rank; this prevents drift in the typed Harness-Spine client contract.
    """
    card = MemoryCard.model_validate(similarity_card_payload())
    search = SearchResponse(results=[similarity_card_payload()])

    assert card.features is None
    assert card.rank is None
    assert search.results[0].score == pytest.approx(0.87)

    missing_features = similarity_card_payload()
    del missing_features["features"]
    with pytest.raises(ValidationError):
        MemoryCard.model_validate(missing_features)


def test_prepare_cards_require_concrete_features_and_rank() -> None:
    """SPEC C.4 is defended by verifying that prepare cards require concrete features and rank;
    this prevents drift in the typed Harness-Spine client contract.
    """
    response = InjectPrepareResponse(
        injection_id="22345678-1234-5678-1234-567812345678",
        snapshot_ts="2026-07-17T12:00:00Z",
        scorer_version="v0",
        injected=[scored_card_payload()],
        near_misses=[],
        final_block=None,
        memory_allocation=memory_allocation(),
    )

    assert response.injected[0].features.sem == pytest.approx(0.9)
    assert response.injected[0].rank == 1
    with pytest.raises(ValidationError):
        InjectPrepareResponse(
            injection_id="22345678-1234-5678-1234-567812345678",
            snapshot_ts="2026-07-17T12:00:00Z",
            scorer_version="v0",
            injected=[similarity_card_payload()],
            near_misses=[],
            final_block=None,
            memory_allocation=memory_allocation(),
        )


def test_commit_response_includes_current_wrong_units() -> None:
    """SPEC C.4 is defended by verifying that commit response includes current wrong units;
    this prevents drift in the typed Harness-Spine client contract.
    """
    response = InjectCommitResponse(
        final_block="<memory_system></memory_system>",
        wrong_removed=[memory_unit_payload()],
    )

    assert response.wrong_removed[0].revision == 1


def test_create_request_has_machine_id_and_similar_band_force() -> None:
    """SPEC C.4 is defended by verifying that create request has machine id and similar band
    force; this prevents drift in the typed Harness-Spine client contract.
    """
    request = CreateMemoryRequest(
        principal_id="principal-1",
        label="Editor preference",
        body="The user prefers tabs.",
        kind=MemoryKind.PREFERENCE,
        editor="user",
        machine_id="machine-1",
    )

    assert request.machine_id == "machine-1"
    assert request.origin_path is None
    assert request.force is False
    assert CreateMemoryRequest(**{**request.model_dump(), "force": True}).force is True


def test_create_success_and_similar_bodies_use_v15_shapes() -> None:
    """SPEC C.4 is defended by verifying that create success and similar bodies use v15 shapes;
    this prevents drift in the typed Harness-Spine client contract.
    """
    created = CreatedMemoryResponse(created=memory_unit_payload())
    similar = SimilarMemoriesResponse(created=None, similar=[similarity_card_payload()])

    assert created.created.memory_id == similar.similar[0].memory_id
    assert similar.similar[0].features is None


def test_a049_memory_split_models_send_the_c4_fields() -> None:
    """A-049, C.4, and SPEC B.6 rule 12 are defended here.
    Atomic split models expose only the enacted exact-source, child, and lineage fields.
    """
    request = MemorySplitRequest(
        principal_id="principal-1",
        source_body="Fact one. Fact two.",
        children=[
            MemorySplitChild(label="First", body="Fact one.", keywords=["fact", "one"]),
            MemorySplitChild(label="Second", body="Fact two.", keywords=["fact", "two"]),
        ],
        thread_origin="22345678-1234-5678-1234-567812345678",
        origin_thread_id=UUID("22345678-1234-5678-1234-567812345678"),
        origin_path="/workspace/notes.md",
        editor="user",
        machine_id="machine-1",
    )
    source = memory_unit_payload()
    source.update(label="Split source", body=request.source_body, status="tombstoned")
    response = MemorySplitResponse(
        source=source,
        created=[memory_unit_payload(), memory_unit_payload()],
    )

    assert set(request.model_dump()) == {
        "principal_id",
        "source_body",
        "project_key",
        "children",
        "thread_origin",
        "origin_thread_id",
        "origin_path",
        "origin_location",
        "editor",
        "machine_id",
    }
    assert set(request.children[0].model_dump()) == {"label", "body", "keywords"}
    assert response.source.status == "tombstoned"
    assert len(response.created) == 2


def test_create_conflicts_cover_duplicate_and_active_label() -> None:
    """SPEC C.4 is defended by verifying that create conflicts cover duplicate and active
    label; this prevents drift in the typed Harness-Spine client contract.
    """
    duplicate = DuplicateMemoryConflict(duplicate_of=similarity_card_payload())
    label = LabelConflict(
        label_conflict={
            "memory_id": "12345678-1234-5678-1234-567812345678",
            "label": "Editor preference",
        }
    )

    assert duplicate.duplicate_of.score == pytest.approx(0.87)
    assert label.label_conflict.label == "Editor preference"
    conflicts = TypeAdapter(CreateMemoryConflict)
    assert conflicts.validate_python(duplicate).duplicate_of.features is None
    assert conflicts.validate_python(label).label_conflict.label == "Editor preference"


def test_patch_request_and_exact_success_conflict_bodies() -> None:
    """SPEC C.4 is defended by verifying that patch request and exact success conflict bodies;
    this prevents drift in the typed Harness-Spine client contract.
    """
    request = PatchMemoryRequest(
        expected_revision=1,
        body="The user strongly prefers tabs.",
        label="Editor preference",
        editor="user",
        reason="user correction",
        machine_id="machine-1",
    )
    current = TypeAdapter(PatchMemoryResponse).validate_python(memory_unit_payload())
    conflict = RevisionConflict(conflict=memory_unit_payload())
    label_conflict = LabelConflict(
        label_conflict={
            "memory_id": "12345678-1234-5678-1234-567812345678",
            "label": "Editor preference",
        }
    )
    conflicts = TypeAdapter(PatchMemoryConflict)

    assert request.machine_id == "machine-1"
    assert request.origin_path is None
    assert current.revision == conflict.conflict.revision == 1
    assert conflicts.validate_python(conflict).conflict.revision == 1
    assert conflicts.validate_python(label_conflict).label_conflict.label == request.label


def test_list_params_and_response_mirror_stable_paging_contract() -> None:
    """SPEC C.4 is defended by verifying that list params and response mirror stable paging
    contract; this prevents drift in the typed Harness-Spine client contract.
    """
    params = ListMemoriesParams()
    response = PagedMemoryListResponse(
        items=[memory_unit_payload()], total=1, limit=params.limit, offset=params.offset
    )

    assert params.model_dump() == {
        "project_key": None,
        "status": None,
        "q": None,
        "limit": 50,
        "offset": 0,
    }
    assert response.total == 1
    assert response.items[0].label == "Editor preference"


def test_search_default_is_literal_c4_value() -> None:
    """SPEC C.4 is defended by verifying that search default is literal c4 value; this prevents
    drift in the typed Harness-Spine client contract.
    """
    request = SearchRequest(principal_id="principal-1", query="tabs")

    assert request.k == 10
    assert SearchRequest(principal_id="principal-1", query="tabs", k=1).k == 1
    assert SearchRequest(principal_id="principal-1", query="tabs", k=50).k == 50
    with pytest.raises(ValidationError):
        SearchRequest(principal_id="principal-1", query="tabs", k=True)


@pytest.mark.asyncio
async def test_a_lost_request_is_retried_only_where_resending_is_safe(monkeypatch) -> None:
    """F062 / FL-173 (owner 2026-10-07, PLAN M4IN ALSO): reads and the idempotent writes are
    tried twice more after a lost request; a refusal and /remember fail at once."""
    import httpx

    from harness import spine_client
    from harness.spine_client import SpineClient, SpineProblemError, SpineTransportError

    sleeps: list[float] = []

    async def no_wait(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(spine_client.asyncio, "sleep", no_wait)
    calls: list[str] = []
    lost = {"count": 0}

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if lost["count"] > 0:
            lost["count"] -= 1
            raise httpx.ConnectError("lost", request=request)
        if request.url.path.endswith("/v1/memories"):
            return httpx.Response(
                409,
                headers={"Content-Type": "application/problem+json"},
                json={"type": "about:blank", "title": "Conflict", "status": 409, "detail": "x"},
            )
        return httpx.Response(200, json={"results": []})

    client = SpineClient("http://palace.test", "t", transport=httpx.MockTransport(respond))
    lost["count"] = 2
    response = await client._request("POST", "v1/search", json_body={})
    assert response.status_code == 200 and sleeps == [1.0, 3.0] and len(calls) == 3

    calls.clear(), sleeps.clear()
    lost["count"] = 3
    with pytest.raises(SpineTransportError):
        await client._request("GET", "v1/curation")
    assert len(calls) == 3

    calls.clear(), sleeps.clear()
    lost["count"] = 1
    with pytest.raises(SpineTransportError):
        await client._request("POST", "v1/memories", json_body={})
    assert len(calls) == 1 and sleeps == []

    calls.clear()
    with pytest.raises(SpineProblemError):
        spine_client._raise_problem(await client._request("POST", "v1/memories", json_body={}))
    assert len(calls) == 1

    for path in ("v1/extractions", "v1/approval-queue/01ABC/decisions"):
        calls.clear()
        lost["count"] = 1
        await client._request("POST", path, json_body={})
        assert len(calls) == 2
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["gate", "autonomous"])
async def test_only_an_existing_conversation_can_use_the_published_palaces_old_agent(mode):
    """A-030 preserves the old thread identity when a previous remote Palace enforces it."""
    import json

    import httpx

    from harness.spine_client import SpineClient, SpineProblemError

    requests = []

    def answer(request):
        data = json.loads(request.content)
        requests.append(data)
        if data["agent_id"] == "nocturne":
            return httpx.Response(
                200,
                json={
                    "injection_id": data["thread_id"],
                    "snapshot_ts": "2026-07-17T12:00:00Z",
                    "scorer_version": "v0",
                    "injected": [],
                    "near_misses": [],
                    "final_block": None,
                    "memory_allocation": memory_allocation().model_dump(mode="json"),
                },
            )
        return httpx.Response(
            409,
            headers={"Content-Type": "application/problem+json"},
            json={
                "status": 409,
                "title": "Conflict",
                "detail": "The thread ID is already assigned to different request metadata.",
            },
        )

    request = InjectPrepareRequest(
        thread_id="12345678-1234-5678-1234-567812345678",
        mode=mode,
        agent_id="osimos",
        principal_id="owner",
        machine_id="machine",
        prompt="hello",
        model_context_tokens=1000,
    )
    async with SpineClient(
        "http://palace.test", "fixture", transport=httpx.MockTransport(answer)
    ) as client:
        if mode == "gate":
            with pytest.raises(SpineProblemError):
                await client.prepare_injection(request)
            assert len(requests) == 1
        else:
            assert (await client.prepare_injection(request)).scorer_version == "v0"
            first, second = requests
            assert first["agent_id"] == "osimos" and second == first | {"agent_id": "nocturne"}


@pytest.mark.asyncio
async def test_a_first_memory_check_with_no_answer_is_asked_once_more(monkeypatch) -> None:
    """F230 / FL-173: the first-turn check is repeated once before any fallback; if the lost
    one had landed, the Palace refuses the repeat and the check it holds is read back, so
    nothing counts twice. A rescore counts on every call and is never repeated. A wait that
    ran out is reported as slow, not as a failed connection."""
    import httpx

    from harness import spine_client
    from harness.spine_client import (
        InjectPrepareRequest,
        SpineClient,
        SpineTimeoutError,
        SpineTransportError,
    )

    async def no_wait(delay: float) -> None:
        return None

    monkeypatch.setattr(spine_client.asyncio, "sleep", no_wait)
    held = InjectPrepareResponse(
        injection_id="22345678-1234-5678-1234-567812345678",
        snapshot_ts="2026-07-17T12:00:00Z",
        scorer_version="v0",
        injected=[],
        near_misses=[],
        final_block=None,
        memory_allocation=memory_allocation(),
    ).model_dump(mode="json")
    calls: list[str] = []
    script: list[object] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        if request.method == "GET":
            restored = {"prepared": held, "pending": True, "event_sources": {}}
            restored |= {"confirmed_memory_ids": [], "excluded_memory_ids": []}
            return httpx.Response(200, json=restored)
        step = script.pop(0)
        if isinstance(step, type):
            raise step("lost", request=request)
        problem = {"type": "about:blank", "title": "Conflict", "status": 409, "detail": "x"}
        return httpx.Response(
            step,
            headers={"Content-Type": "application/problem+json" if step == 409 else "x"},
            json=problem if step == 409 else held,
        )

    client = SpineClient("http://palace.test", "t", transport=httpx.MockTransport(respond))
    first = InjectPrepareRequest(
        thread_id="12345678-1234-5678-1234-567812345678",
        agent_id="a",
        machine_id="m",
        principal_id="p",
        prompt="hello",
        model_context_tokens=1000,
    )

    script[:] = [httpx.ReadTimeout, 200]
    assert (await client.prepare_injection(first)).scorer_version == "v0"
    assert calls == ["POST", "POST"]

    calls.clear()
    script[:] = [httpx.ReadTimeout, 409]
    assert (await client.prepare_injection(first)).scorer_version == "v0"
    assert calls == ["POST", "POST", "GET"]

    calls.clear()
    script[:] = [httpx.ReadTimeout, httpx.ReadTimeout]
    with pytest.raises(SpineTimeoutError):
        await client.prepare_injection(first)
    assert calls == ["POST", "POST"]

    calls.clear()
    script[:] = [httpx.ConnectError, httpx.ConnectError]
    with pytest.raises(SpineTransportError) as refused:
        await client.prepare_injection(first)
    assert not isinstance(refused.value, SpineTimeoutError) and calls == ["POST", "POST"]

    calls.clear()
    script[:] = [httpx.ReadTimeout]
    with pytest.raises(SpineTimeoutError):
        await client.prepare_injection(first.model_copy(update={"mode": "autonomous"}))
    assert calls == ["POST"]
    await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "v1/jobs"),
        ("POST", "v1/search"),
        ("POST", "v1/memories"),
        ("PATCH", "v1/memories/id"),
        ("POST", "v1/symphony/runs"),
    ],
)
@pytest.mark.parametrize("status", [429, 503])
async def test_cloud_busy_retries_every_operation_and_keeps_a_plain_terminal_error(
    monkeypatch, method, path, status
) -> None:
    """F195 / FL-173: cloud HTML must not bypass bounded retry or hide a confirmed write."""
    import httpx

    from harness import spine_client
    from harness.memory_outbox import never_reached_palace

    sleeps, notices, calls = [], [], []

    async def sleep(delay):
        sleeps.append(delay)

    async def notice(state):
        notices.append(state)

    monkeypatch.setattr(spine_client.asyncio, "sleep", sleep)
    remaining = 2

    def respond(request):
        nonlocal remaining
        calls.append(request)
        remaining -= 1
        return (
            httpx.Response(status, text="no available instance")
            if remaining >= 0
            else httpx.Response(200)
        )

    async with SpineClient(
        "http://palace.test", "t", transport=httpx.MockTransport(respond)
    ) as client:
        client.on_busy = notice
        assert (await client._request(method, path)).status_code == 200
        assert len(calls) == 3 and sleeps == [1.0, 3.0]
        assert notices == ["retrying", "ready"]
        remaining = 99
        with pytest.raises(spine_client.SpineBusyError, match="Palace is still busy") as failed:
            await client._request(method, path)
        assert len(calls) == 6 and notices[-1] == "failed"
        assert never_reached_palace(failed.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["remember", "seed", "list"])
@pytest.mark.parametrize(
    "case", ["guest", "refused", "invalid", "offline", "fresh", "edited", "restored"]
)
async def test_prompt_import_cannot_block_the_requested_operation(
    tmp_path, caplog, case, operation
):
    """SD-178 / A-079: legacy wording is optional and can never consume a command or replay."""
    import json

    import httpx

    principal = "guest" if case == "guest" else "local"
    legacy = {"text": "legacy wording", "base_hash": "1" * 64}
    (tmp_path / "agent-prompts.json").write_text(
        json.dumps({"remember.divide": 42 if case == "invalid" else legacy})
    )
    requests = []
    history = {"edited": "newer wording", "restored": None}

    def serve(req):
        path = req.url.path
        requests.append((req.method, path))
        if path == "/v1/identity":
            return httpx.Response(
                200, json={"principal_id": principal, "is_owner": case != "guest"}
            )
        if req.method == "PUT":
            assert case != "guest"
            assert req.url.params["if_absent"] == "true" and json.loads(req.content) == legacy
            if case == "offline":
                raise httpx.ReadTimeout("import interrupted")
            if case == "refused":
                return httpx.Response(422, json={"detail": "cannot import"})
            history.setdefault(case, legacy["text"])
            return httpx.Response(200, json={"text": history[case]})
        return httpx.Response(200, json=[] if operation == "list" else {"ok": True})

    async with SpineClient(
        "http://palace.test", "token", transport=httpx.MockTransport(serve), principal_id=principal
    ) as client:
        client.prompt_home = tmp_path
        if operation == "remember":
            assert (await client.remember({"principal_id": principal, "text": "Fact."}))["ok"]
        elif operation == "seed":
            assert (await client.seed_document({"principal_id": principal, "markdown": "# Notes"}))[
                "ok"
            ]
        else:
            assert await client.agent_prompts(principal) == []
    final = {
        "remember": ("POST", "/v1/remember"),
        "seed": ("POST", "/v1/seeds"),
        "list": ("GET", "/v1/agent-prompts"),
    }
    assert requests[-1] == final[operation]
    if case in ("fresh", "edited", "restored"):
        assert (
            history[case]
            == {"fresh": legacy["text"], "edited": "newer wording", "restored": None}[case]
        )
    elif case in ("refused", "invalid", "offline"):
        assert len([r for r in caplog.records if "import" in r.message.lower()]) == 1
