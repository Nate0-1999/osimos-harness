"""Typed asynchronous client for the enacted Spine HTTP API."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, Any, Literal, Never
from uuid import UUID

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictStr,
    TypeAdapter,
)

from harness import memory_installed

if memory_installed():
    from spine.contracts import InjectionAnswer, InjectionAnswerResult
    from spine.extraction.contracts import ConversationExtraction, ConversationResult
    from spine.queue.contracts import ExtractionOutcome

type JsonObject = dict[str, Any]

type ULID = StrictStr
type NonBlankString = StrictStr
type NonNegativeDecimalString = StrictStr
type SignedDecimalString = StrictStr


class ContractModel(BaseModel):
    """Closed JSON object for a body whose fields are fixed by Spine law."""

    model_config = ConfigDict(allow_inf_nan=False)


class PalaceIdentity(ContractModel):
    principal_id: StrictStr
    is_owner: bool


class MemoryKind(StrEnum):
    FACT = "fact"
    PREFERENCE = "preference"
    PROCEDURE = "procedure"
    PROJECT_NOTE = "project_note"
    PERSONA = "persona"
    PINNED = "pinned"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    CANDIDATE = "candidate"
    QUARANTINED = "quarantined"
    TOMBSTONED = "tombstoned"


class RemovalReason(StrEnum):
    NOT_RELEVANT = "not_relevant"
    WRONG = "wrong"
    NEVER = "never"


class FeedbackSignal(StrEnum):
    MID_THREAD_REMOVED = "mid_thread_removed"
    MID_THREAD_ADDED = "mid_thread_added"
    CITED = "cited"


type FiniteScore = Annotated[float, Field(strict=True)]
type RawFeatureScore = Annotated[float, Field(strict=True)]
type PositiveRank = Annotated[int, Field(strict=True)]


class MemoryFeatures(ContractModel):
    axes: dict[str, float] = Field(default_factory=dict, exclude_if=lambda value: not value)
    sem: RawFeatureScore
    kw: RawFeatureScore
    time: RawFeatureScore
    proj: RawFeatureScore
    freq: RawFeatureScore
    hist: RawFeatureScore
    loc: RawFeatureScore | None = None
    thread: RawFeatureScore | None = None
    where: RawFeatureScore | None = None


class MemoryCard(ContractModel):
    memory_id: UUID
    label: str
    body: str
    kind: MemoryKind
    pin: bool
    score: FiniteScore
    features: MemoryFeatures | None
    rank: int | None


class ScoredMemoryCard(MemoryCard):
    """Inject/prepare card, where C.4 requires scoring details."""

    features: MemoryFeatures
    rank: PositiveRank


class SimilarityMemoryCard(MemoryCard):
    """Dedup/search card, where C.4 requires scoring details to be null."""

    features: None
    rank: None


class MemoryUnit(ContractModel):
    """Shared C.4 projection of a C.2 memory_unit row, minus embedding."""

    memory_id: UUID
    principal_id: str
    label: str
    body: str
    kind: MemoryKind
    keywords: list[str]
    project_key: str | None
    thread_origin: str | None
    origin_thread_id: UUID | None
    origin_path: str | None
    origin_location: str | None = None
    origin_locations: list[str] = Field(default_factory=list)
    pin: bool
    status: MemoryStatus
    revision: int
    stats: JsonObject
    bias: float
    embedding_model: str
    created_at: datetime
    updated_at: datetime


class InjectPrepareRequest(ContractModel):
    thread_id: UUID
    agent_id: str
    machine_id: str
    principal_id: str
    project_key: str | None = None
    location_path: str | None = None
    current_location: str | None = None
    agent_kind: str | None = None
    prompt: str
    model_context_tokens: int
    mode: Literal["gate", "autonomous"] = "gate"
    current_memory_ids: list[UUID] = Field(default_factory=list)
    confirmed_memory_ids: list[UUID] = Field(default_factory=list)
    excluded_memory_ids: list[UUID] = Field(default_factory=list)


class MemoryAllocation(ContractModel):
    memory_context_share: float = Field(strict=True)
    share_tokens: int = Field(strict=True)
    regular_tokens: int = Field(strict=True)
    pinned_tokens: int = Field(strict=True)
    total_tokens: int = Field(strict=True)
    pinned_overflow_tokens: int = Field(strict=True)


class InjectPrepareResponse(ContractModel):
    injection_id: UUID
    snapshot_ts: datetime
    scorer_version: str
    injected: list[ScoredMemoryCard]
    near_misses: list[ScoredMemoryCard]
    final_block: str | None
    memory_allocation: MemoryAllocation


class RestoredInjection(ContractModel):
    prepared: InjectPrepareResponse
    confirmed_memory_ids: list[UUID]
    excluded_memory_ids: list[UUID]
    event_sources: dict[UUID, UUID]
    pending: bool


class RemovedMemory(ContractModel):
    memory_id: UUID
    reason: RemovalReason


class InjectCommitRequest(ContractModel):
    injection_id: UUID
    removed: list[RemovedMemory]
    added_back: list[UUID]


class InjectCommitResponse(ContractModel):
    final_block: str
    wrong_removed: list[MemoryUnit]


class FeedbackRequest(ContractModel):
    principal_id: NonBlankString
    injection_id: UUID
    memory_id: UUID
    signal: FeedbackSignal
    historical: bool = False


class FeedbackResponse(ContractModel):
    ok: Literal[True]


class InjectionEventAnnotationInput(ContractModel):
    """One guarded A-053 verification-only classification request."""

    target_event_uid: ULID
    expected_principal_id: StrictStr
    expected_machine_id: StrictStr
    reason: NonBlankString
    annotator_principal_id: NonBlankString
    annotator_machine_id: NonBlankString
    annotator_origin_agent: NonBlankString


class TranscriptRecordInput(ContractModel):
    # WALL owner files / D.2 082: restoration requires ordered, digest-addressed journal rows.
    thread_id: UUID
    # WALL owner files / D.2 082: restoration follows positive journal sequence numbers.
    sequence: int = Field(strict=True, gt=0)
    journal_line: str
    # WALL owner files / D.2 082: verify the exact journal record digest.
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class AppendTranscriptsRequest(ContractModel):
    principal_id: NonBlankString
    records: list[TranscriptRecordInput]


class TranscriptRecordView(TranscriptRecordInput):
    received_at: datetime


class TranscriptStatus(ContractModel):
    principal_id: NonBlankString
    thread_count: int
    record_count: int
    latest_received_at: datetime | None


class TranscriptAppendResult(ContractModel):
    accepted: int
    replayed: int
    status: TranscriptStatus


class TranscriptList(ContractModel):
    principal_id: NonBlankString
    records: list[TranscriptRecordView]


class InjectionEventAnnotationsRequest(ContractModel):
    """One nonempty atomic batch with unique target event identities."""

    annotations: list[InjectionEventAnnotationInput]


class InjectionEventAnnotationsResponse(ContractModel):
    """Idempotent acceptance count, including identical replays."""

    accepted: int = Field(strict=True)


class CreateMemoryRequest(ContractModel):
    principal_id: str
    label: str
    body: str
    kind: MemoryKind
    keywords: list[str] | None = None
    project_key: str | None = None
    thread_origin: str | None = None
    origin_thread_id: UUID | None = None
    origin_path: str | None = None
    origin_location: str | None = None
    editor: str
    machine_id: str
    force: bool = False


class CreatedMemoryResponse(ContractModel):
    created: MemoryUnit


class SimilarMemoriesResponse(ContractModel):
    created: None
    similar: list[SimilarityMemoryCard]


type CreateMemoryResponse = CreatedMemoryResponse | SimilarMemoriesResponse


class MemorySplitChild(ContractModel):
    label: str
    body: str
    keywords: list[str]


class MemorySplitRequest(ContractModel):
    principal_id: str
    source_body: str
    project_key: str | None = None
    children: list[MemorySplitChild]
    thread_origin: str | None = None
    origin_thread_id: UUID | None = None
    origin_path: str | None = None
    origin_location: str | None = None
    editor: str
    machine_id: str


class MemorySplitResponse(ContractModel):
    source: MemoryUnit
    created: list[MemoryUnit]


type CreateMemorySplitResponse = MemorySplitResponse | SimilarMemoriesResponse


class DuplicateMemoryConflict(ContractModel):
    duplicate_of: SimilarityMemoryCard


class LabelConflictTarget(ContractModel):
    memory_id: UUID
    label: str


class LabelConflict(ContractModel):
    label_conflict: LabelConflictTarget


type CreateMemoryConflict = DuplicateMemoryConflict | LabelConflict


class PatchMemoryRequest(ContractModel):
    expected_revision: int
    body: str | None = None
    label: str | None = None
    keywords: list[str] | None = None
    kind: MemoryKind | None = None
    origin_path: str | None = None
    pin: bool | None = None
    status: MemoryStatus | None = None
    editor: str
    reason: str
    machine_id: str


type PatchMemoryResponse = MemoryUnit


class RevisionConflict(ContractModel):
    conflict: MemoryUnit


type PatchMemoryConflict = RevisionConflict | LabelConflict


class ListMemoriesParams(ContractModel):
    project_key: str | None = None
    status: MemoryStatus | None = None
    q: str | None = None
    limit: int = Field(default=50)
    offset: int = Field(default=0)


class PagedMemoryListResponse(ContractModel):
    items: list[MemoryUnit]
    total: int
    limit: int
    offset: int


class SearchRequest(ContractModel):
    principal_id: str
    query: str
    k: int = Field(default=10, strict=True)
    project_key: str | None = None


class SearchResponse(ContractModel):
    results: list[SimilarityMemoryCard]


class ExtractionCandidate(ContractModel):
    label: str
    body: str
    kind: MemoryKind
    keywords: list[str]
    project_key: str | None = None
    # F146: sent only when a memory spans several folders, so an older Palace still accepts it.
    origin_locations: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    verdict: Literal["new", "merge", "supersede", "contradict"]
    target_ids: list[UUID] = Field(default_factory=list)


class ExtractionRequest(ContractModel):
    principal_id: str
    thread_id: UUID
    machine_id: str
    editor: str
    origin_location: str | None = None
    candidates: list[ExtractionCandidate]

    candidate_ids: list[UUID] | None = None


class QueueCard(ContractModel):
    item_uid: ULID
    candidate: MemoryUnit
    birthplace: Literal["thread", "seed", "symphony", "curator"]
    birthplace_thread_id: UUID | None
    batch_uid: UUID | None
    source_name: str | None
    source_sha256: str | None
    birthplace_run_id: str | None = None
    birthplace_origin_agent: str | None = None
    judged_context: JsonObject | None = None
    candidate_revision: int | None = None
    curator_run_uid: str | None = None
    curator_finding_uid: str | None = None
    proposal_payload: JsonObject | None = None
    verdict: Literal[
        "new",
        "merge",
        "supersede",
        "contradict",
        "retire",
        "keyword_repair",
        "split",
    ]
    neighbors: list[SimilarityMemoryCard]
    target_ids: list[UUID]
    state: Literal["pending", "approved", "rejected"]
    created_at: datetime


class ExtractionResponse(ContractModel):
    outcomes: list[ExtractionOutcome] | None = None
    cards: list[QueueCard]
    duplicate_count: int


class ThreadProject(ContractModel):
    thread_id: UUID
    project_key: str


class ProjectBackfillRequest(ContractModel):
    principal_id: str
    threads: list[ThreadProject]


class ProjectBackfillResponse(ContractModel):
    updated: int


class QueueResponse(ContractModel):
    cards: list[QueueCard]


class CuratorActivity(ContractModel):
    principal_id: str
    admitted_writes: int
    last_run_writes: int
    pressure_events: int
    last_run_pressure: int
    trigger_every: int
    pressure_trigger_every: int
    writes_until_run: int
    pressure_until_run: int
    latest_run: JsonObject | None
    pending_cards: int
    growth: list[JsonObject] = Field(default_factory=list)


class CuratorProgressEvent(ContractModel):
    event_id: int
    run_uid: str
    phase: Literal[
        "run.started", "finding.started", "finding.completed", "run.completed", "run.failed"
    ]
    memory_ids: list[UUID]
    finding_uid: str | None
    action: str | None
    ts: datetime


class CuratorProgress(ContractModel):
    events: list[CuratorProgressEvent]
    cursor: int


class SymphonyMemoryRecord(ContractModel):
    memory_id: UUID
    principal_id: str
    label: str
    body: str
    kind: MemoryKind
    keywords: list[str]
    project_key: str | None
    origin_thread_id: UUID | None
    origin_path: str | None
    origin_location: str | None
    pin: bool
    status: Literal["active", "candidate", "staged", "quarantined", "tombstoned"]
    revision: int
    run_id: str | None
    origin_agent: str | None
    staged: bool
    created_at: datetime
    updated_at: datetime


class StageSymphonyMemoryRequest(ContractModel):
    memory_id: UUID
    principal_id: NonBlankString
    label: NonBlankString
    body: NonBlankString
    kind: MemoryKind
    keywords: list[str] = Field(default_factory=list)
    project_key: str | None = None
    origin_thread_id: UUID
    origin_path: str | None = None
    origin_location: str | None = None
    run_id: ULID
    origin_agent: NonBlankString
    machine_id: NonBlankString


class StageSymphonyMemoryResponse(ContractModel):
    memory: SymphonyMemoryRecord


class SymphonyVisibilityRequest(ContractModel):
    principal_id: NonBlankString
    run_id: ULID
    origin_agent: NonBlankString


class SymphonyVisibilityResponse(ContractModel):
    memories: list[SymphonyMemoryRecord]


class JudgedContext(ContractModel):
    verdict: Literal["unanimous_pass"]
    summary: NonBlankString
    judge_ids: list[NonBlankString]
    evidence_refs: list[NonBlankString]


class ResolveSymphonyRunRequest(ContractModel):
    principal_id: NonBlankString
    batch_uid: UUID
    winner_origin_agent: NonBlankString
    machine_id: NonBlankString
    judged_context: JudgedContext


class ResolveSymphonyRunResponse(ContractModel):
    run_id: ULID
    batch_uid: UUID
    winner_origin_agent: str
    queue_cards: list[QueueCard]
    losers: list[SymphonyMemoryRecord]


class QueueDecisionIntent(ContractModel):
    """Human choice fields accepted at the owner API boundary."""

    # WALL Palace writes / F069: the browser cannot supply machine provenance.
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "deny"]
    approval_mode: Literal["explicit", "passive"]
    actor_class: Literal["human", "passive"]
    # WALL Palace writes / A-076: a replacement amendment must contain text.
    amended_body: str | None = Field(default=None, min_length=1)


class QueueFeedbackIntent(ContractModel):
    # WALL Palace writes / A-076: provenance is server-owned.
    model_config = ConfigDict(extra="forbid")

    # A-076: curator tuning feedback must contain text.
    feedback: str = Field(min_length=1)
    actor_class: Literal["human"]


class QueueFeedbackRequest(QueueFeedbackIntent):
    machine_id: str


class QueueDecisionRequest(QueueDecisionIntent):
    """Trusted Harness-to-Spine request with daemon-stamped provenance."""

    machine_id: str


class QueueDecisionResponse(ContractModel):
    card: QueueCard
    decision: Literal["approve", "deny"]
    approval_mode: Literal["explicit", "passive"]
    actor_class: Literal["human", "passive"]
    decision_uid: ULID


class BatchDecisionResponse(ContractModel):
    batch_uid: UUID
    decision: Literal["approve", "deny"]
    cards: list[QueueCard]
    already_decided: int = 0


class SpendEvent(ContractModel):
    # WALL money / ADR024: persisted receipt quantities and dollars cannot exceed ledger precision.
    """One exact A-027 receipt line submitted to Spine."""

    event_uid: ULID
    ts: datetime
    product_type: Literal["llm.request", "llm.embedding"]
    quantity_type: NonBlankString
    unit_of_measure: NonBlankString
    # WALL money / A-027: quantities obey the receipt's positive decimal precision.
    quantity: Decimal = Field(gt=0, max_digits=30, decimal_places=9)
    # WALL money / A-027: measured costs cannot become negative receipts.
    cost_usd: Decimal | None = Field(default=None, ge=0, max_digits=20, decimal_places=12)
    basis: Literal["measured", "allocated", "estimated"]
    behavior: Literal["variable", "fixed", "step"]
    purpose: Literal[
        "building",
        "extraction",
        "curation",
        "judge",
        "remember",
        "embedding",
        "scout",
    ]
    principal_id: NonBlankString | None = None
    machine_id: NonBlankString | None = None
    origin_agent: NonBlankString | None = None
    thread_id: UUID | None = None
    run_id: ULID | None = None
    prompt_id: ULID | None = None
    memory_id: UUID | None = None
    model: NonBlankString | None = None
    provider: NonBlankString | None = None
    quantization: NonBlankString | None = None
    ref: NonBlankString
    meta: dict[str, JsonValue] = Field(default_factory=dict)


class SpendEventsRequest(ContractModel):
    # WALL money / ADR024: retain the Palace's atomic receipt batch boundary.
    events: list[SpendEvent] = Field(min_length=1, max_length=1000)


class SpendEventsResponse(ContractModel):
    accepted: int = Field(strict=True)


class InfrastructureInvoice(ContractModel):
    # WALL money / A-066: preserve the owner's positive, exact invoice amount.
    amount_usd: Decimal = Field(gt=0, max_digits=20, decimal_places=12)
    invoice_date: date
    invoice_id: NonBlankString


class SpendTableMetrics(ContractModel):
    """Exact quantities and honest known-cost state for one ledger grouping."""

    input_tokens: NonNegativeDecimalString
    kv_cache_tokens: NonNegativeDecimalString
    reasoning_tokens: NonNegativeDecimalString
    output_tokens: NonNegativeDecimalString
    total_usd: NonNegativeDecimalString | None
    total_receipt_lines: int = Field(strict=True)
    total_unpriced_lines: int = Field(strict=True)
    spend_per_hour_usd: NonNegativeDecimalString | None
    hourly_receipt_lines: int = Field(strict=True)
    hourly_unpriced_lines: int = Field(strict=True)


class ModelSpendRow(SpendTableMetrics):
    model: NonBlankString | None


class ThreadSpendRow(SpendTableMetrics):
    thread_id: UUID
    models: list[ModelSpendRow]


class PurposeSpendRow(SpendTableMetrics):
    purpose: Literal[
        "building",
        "extraction",
        "curation",
        "judge",
        "remember",
        "embedding",
        "scout",
    ]
    label: NonBlankString


class SpendReceipt(ContractModel):
    event_uid: ULID
    ts: datetime
    thread_id: UUID | None
    model: str | None
    purpose: str
    quantity_type: str
    unit_of_measure: str
    quantity: NonNegativeDecimalString
    cost_usd: NonNegativeDecimalString | None
    basis: Literal["measured", "allocated", "estimated"]
    ref: str


class SpendTableSnapshot(ContractModel):
    can_record_invoice: bool = False
    as_of: datetime
    window_minutes: Literal[60]
    threads: list[ThreadSpendRow]
    purposes: list[PurposeSpendRow]
    rates: list[SpendRateLane] = Field(default_factory=list)
    rate_source: Literal["v_spend_rate+spend_event", "spend_event"] = "spend_event"
    messages: list[MessageCache] = Field(default_factory=list)
    days: list[DailySpend] = Field(default_factory=list)
    receipts: list[SpendReceipt] = Field(default_factory=list)


class SpendRateLane(ContractModel):
    dimension: Literal["total", "agent", "subagent", "model", "curation"]
    key: str | None
    label: NonBlankString
    points: list[VitalsSpendPoint]


class MessageCache(ContractModel):
    thread_id: UUID
    prompt_id: str | None
    model: str | None = None
    first_request_at: datetime
    fresh_tokens: NonNegativeDecimalString
    cached_tokens: NonNegativeDecimalString
    cache_write_tokens: NonNegativeDecimalString
    # FL-161: Harness-priced at the source's list prices; null when a price is unpublished.
    saved_usd: NonNegativeDecimalString | None = None


class DailySpend(ContractModel):
    day: datetime
    model_usd: NonNegativeDecimalString | None
    infrastructure_usd: NonNegativeDecimalString | None
    total_usd: NonNegativeDecimalString | None
    # WALL money / ADR-024: receipt counts cannot be negative.
    unpriced_lines: int = Field(ge=0)


class VitalsSpendPoint(ContractModel):
    minute: datetime
    cost_usd: NonNegativeDecimalString | None
    receipt_lines: int = Field(strict=True)
    unpriced_lines: int = Field(strict=True)


class VitalsSpendLane(ContractModel):
    dimension: Literal["total", "purpose", "model"]
    key: NonBlankString | None
    label: NonBlankString
    points: list[VitalsSpendPoint]


class VitalsSpend(ContractModel):
    source_view: Literal["v_spend_rate", "spend_event"]
    latest_minute: datetime | None
    lanes: list[VitalsSpendLane]


type VitalsGaugeStatus = Literal["measured", "not_recorded", "placeholder"]
type VitalsLifecycleMetric = Literal[
    "created",
    "reinforced",
    "superseded",
    "merged",
    "quarantined",
    "tombstoned",
    "add_backs",
]
type VitalsPalaceMetric = Literal[
    "active_units",
    "pinned_units",
    "candidates_pending",
    "edges",
    "staged_units",
    "queue_depth",
]


class VitalsLifecycleRate(ContractModel):
    metric: VitalsLifecycleMetric
    status: VitalsGaugeStatus
    per_hour: int | None = Field(strict=True)
    source: NonBlankString | None


class VitalsPalaceCount(ContractModel):
    metric: VitalsPalaceMetric
    status: VitalsGaugeStatus
    count: int | None = Field(strict=True)
    source: NonBlankString | None


class VitalsReconciliation(ContractModel):
    status: Literal["not_recorded", "baseline", "balanced", "drift", "unavailable"]
    checked_at: datetime | None
    broker_usage_usd: NonNegativeDecimalString | None
    ledger_cost_usd: NonNegativeDecimalString | None
    broker_since_baseline_usd: NonNegativeDecimalString | None
    ledger_since_baseline_usd: NonNegativeDecimalString | None
    drift_usd: SignedDecimalString | None
    tolerance_usd: NonNegativeDecimalString | None
    # A-080: today's (UTC) bill and ledger; an older Palace sends neither.
    broker_day_usd: NonNegativeDecimalString | None = None
    ledger_day_usd: NonNegativeDecimalString | None = None
    unpriced_lines: int = Field(strict=True)
    source: Literal["openrouter:/api/v1/key"] | None
    error_code: Literal["broker_unavailable", "invalid_broker_response"] | None


class VitalsAccounting(ContractModel):
    """Harness-local receipt drift added at the public Rack boundary. [A-038]"""

    status: Literal["clear", "pending", "degraded"] = "clear"
    pending_lines: int = Field(default=0, strict=True)
    oldest_queued_at: datetime | None = None
    source: Literal["harness.receipt_queue"] = "harness.receipt_queue"


class VitalsResources(ContractModel):
    """Cross-process resource gauge enriched by Harness under A-044."""

    status: Literal["partial", "measured"]
    daemon_rss_bytes: int | None = Field(strict=True)
    daemon_uptime_seconds: int | None = Field(strict=True)
    disk_free_bytes: int | None = Field(strict=True)
    disk_total_bytes: int | None = Field(strict=True)
    database_bytes: int | None = Field(strict=True)
    journal_bytes: int | None = Field(strict=True)
    backup_bytes: int | None = Field(strict=True)
    warning: Literal["low_disk"] | None


class VitalsSnapshot(ContractModel):
    as_of: datetime
    window_minutes: Literal[60]
    spend: VitalsSpend
    reconciliation: VitalsReconciliation
    accounting: VitalsAccounting = Field(default_factory=VitalsAccounting)
    resources: VitalsResources
    lifecycle_rates: list[VitalsLifecycleRate]
    palace_counts: list[VitalsPalaceCount]


class MemoryGraphQuery(ContractModel):
    principal_id: NonBlankString
    memory_ids: list[UUID] | None


class MemoryGraphSnapshot(ContractModel):
    as_of: datetime
    graph_edge_sim: float
    nodes: list[JsonObject]
    edges: list[JsonObject]
    omitted_memory_ids: list[UUID]


class ScorerConsoleQuery(ContractModel):
    principal_id: NonBlankString
    thread_id: UUID | None
    as_of: Literal["now"] = "now"


class ScorerValues(ContractModel):
    # WALL Palace writes / A-034: browser controls bind only the declared parameter ranges.
    tau: float = Field(strict=True, ge=0, le=1)
    # WALL Palace writes / A-034: retain the legacy transport shape for older Palaces.
    top_k: int = Field(strict=True, ge=1, le=8)
    # WALL Palace writes / A-061: the memory room is the declared fractional share.
    memory_context_share: float = Field(strict=True, ge=0.01, le=0.50)
    # WALL Palace writes / A-034: the declared decay has a positive half-life.
    half_life_time_days: float = Field(strict=True, gt=0)
    # WALL Palace writes / A-034: the declared edit decay has a positive half-life.
    half_life_hist_days: float = Field(strict=True, gt=0)
    weights: dict[Literal["sem", "kw", "time", "proj", "freq", "hist"], float]


class ScorerConsoleSnapshot(ContractModel):
    trainables: list[JsonObject] = Field(default_factory=list)
    creation: JsonObject = Field(default_factory=dict)
    metrics_scope: Literal["principal", "palace"] = "palace"
    as_of: datetime
    scope: Literal["GLOBAL", "CURRENT"]
    thread_id: UUID | None
    descriptors: list[JsonObject]
    active_version: NonBlankString
    configurations: list[JsonObject]
    activations: list[JsonObject]
    proposed_versions: list[JsonObject]
    accuracy: list[JsonObject]
    learning: JsonObject
    candidates: list[JsonObject]


class ReplayScoreView(ContractModel):
    disagreements: int = Field(strict=True)
    weighted_disagreements: NonNegativeDecimalString
    injected_tokens: int = Field(strict=True)
    share_disagreements: int = Field(default=0, strict=True)
    weighted_share_disagreements: NonNegativeDecimalString = "0"


class RetrainResponse(ContractModel):
    status: Literal["insufficient_data", "not_better", "proposed"]
    incumbent_version: NonBlankString
    proposal_version: NonBlankString | None
    eligible_dispositions: int = Field(strict=True)
    training_dispositions: int = Field(strict=True)
    holdout_dispositions: int = Field(strict=True)
    training_pairs: int = Field(strict=True)
    incumbent: ReplayScoreView | None
    challenger: ReplayScoreView | None
    reason: StrictStr


class RetrainJobView(ContractModel):
    job_id: NonBlankString
    status: Literal["pending", "completed", "failed"]
    result: RetrainResponse | None = None
    error: StrictStr | None = None
    progress: list[JsonObject] = Field(default_factory=list)


class ScorerConfigurationView(ContractModel):
    axes: JsonObject = Field(default_factory=dict)
    project_offsets: JsonObject = Field(default_factory=dict)
    project_weights: JsonObject = Field(default_factory=dict)
    version: NonBlankString
    created_at: datetime
    status: Literal["active", "proposed", "inactive"]
    values: ScorerValues
    replay: JsonObject | None


class CreateScorerConfigRequest(ContractModel):
    event_uid: ULID
    base_version: NonBlankString
    values: ScorerValues
    # WALL Palace writes / A-047: informed force identifies the exact simulation.
    simulation_digest: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
    force: Literal[True]
    actor_class: Literal["human"] = "human"
    machine_id: NonBlankString


class ActivateScorerConfigRequest(ContractModel):
    event_uid: ULID
    actor_class: Literal["human"] = "human"
    machine_id: NonBlankString


class ScorerSimulationRequest(ContractModel):
    principal_id: NonBlankString
    injection_id: UUID | None
    base_version: NonBlankString
    values: ScorerValues
    slice_parameter_id: NonBlankString
    terrain_parameters: tuple[str, str] = ("scorer.tau", "scorer.memory_context_share")


class ScorerSimulationResponse(ContractModel):
    terrain: list[dict[str, float]] = Field(default_factory=list)
    terrain_parameters: tuple[str, str] = ("scorer.tau", "scorer.memory_context_share")
    simulation_digest: Annotated[StrictStr, Field()]
    base_version: NonBlankString
    values: ScorerValues
    source_boundary: str | None
    holdout_dispositions: int = Field(strict=True)
    accuracy_percent: str | None
    incumbent_accuracy_percent: str | None
    delta_percent: str | None
    instant: JsonObject
    slice: JsonObject


class ScorerAuditionRequest(ContractModel):
    principal_id: NonBlankString
    injection_id: UUID
    proposal_version: NonBlankString


class ScorerAuditionResponse(ContractModel):
    incumbent_version: NonBlankString
    proposal_version: NonBlankString
    instant: JsonObject


class RackScorerForceRequest(ContractModel):
    # WALL Palace writes / A-047: browser intent cannot carry owner provenance.
    model_config = ConfigDict(extra="forbid")
    event_uid: ULID
    base_version: NonBlankString
    values: ScorerValues
    # WALL Palace writes / A-047: the owner can force only the displayed simulation.
    simulation_digest: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
    force: Literal[True]


class RackScorerSimulationRequest(ContractModel):
    # WALL Palace writes / A-047: browser intent cannot carry owner provenance.
    model_config = ConfigDict(extra="forbid")
    injection_id: UUID | None = None
    base_version: NonBlankString
    values: ScorerValues
    slice_parameter_id: NonBlankString
    terrain_parameters: tuple[str, str] = ("scorer.tau", "scorer.memory_context_share")


class RackScorerAuditionRequest(ContractModel):
    # WALL Palace writes / A-047: browser intent cannot carry owner provenance.
    model_config = ConfigDict(extra="forbid")
    injection_id: UUID
    proposal_version: NonBlankString


class RackScorerActivateRequest(ContractModel):
    # WALL Palace writes / A-047: browser intent cannot carry owner provenance.
    model_config = ConfigDict(extra="forbid")
    event_uid: ULID


class ProblemDetail(BaseModel):
    """RFC 7807 body; extension members are permitted by that standard."""

    model_config = ConfigDict(extra="allow", allow_inf_nan=False)

    type: str = "about:blank"
    title: str | None = None
    status: int | None = None
    detail: str | None = None
    instance: str | None = None
    endpoint: str | None = None


class SpineClientError(RuntimeError):
    """Base class for typed failures at the Spine client boundary."""


class SpineOwnershipError(SpineClientError):
    """The requested queue decision is outside the client's principal scope."""


class SpineTransportError(SpineClientError):
    """A request failed before Spine returned an HTTP response."""

    def __init__(self) -> None:
        super().__init__("Spine request failed before receiving a response")


class SpineTimeoutError(SpineTransportError):
    """F230: the request reached Spine and no answer came back in time."""


class SpineResponseError(SpineClientError):
    """Spine returned an HTTP response that violates C.4."""

    def __init__(self, response: httpx.Response, message: str) -> None:
        self.response = response
        self.status_code = response.status_code
        super().__init__(f"{message} (HTTP {response.status_code})")


class SpineProblemError(SpineResponseError):
    """Spine returned a valid RFC 7807 problem response."""

    def __init__(self, response: httpx.Response, problem: ProblemDetail) -> None:
        self.problem = problem
        detail = f": {problem.detail}" if problem.detail else ""
        message = (
            "The Palace is still busy. Try again shortly."
            if response.status_code in {429, 503}
            else "Spine returned an RFC 7807 problem"
        )
        super().__init__(response, f"{message}{detail}")


class SpineBusyError(SpineResponseError):
    """The Palace or its cloud front end remained busy after bounded retries."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__(response, "The Palace is still busy. Try again shortly.")


class ExtractorSettingsError(SpineResponseError):
    @property
    def configuration(self) -> str:
        return self.response.headers.get("X-Extractor-Configuration", "missing-key")


class ExtractorKeyMissing(ExtractorSettingsError):
    public_message = "Memory's model key is not set. Set SPINE_OPENAI_API_KEY in Memory."


class ExtractorModelRefused(ExtractorSettingsError):
    public_message = "Memory's extractor model was refused by the provider."


class ExtractorSettingsUnchanged(SpineClientError):
    """The segment remains queued until the Memory settings change."""


class CreateMemoryConflictError(SpineResponseError):
    """Memory creation hit one of C.4's exact domain conflicts."""

    def __init__(self, response: httpx.Response, conflict: CreateMemoryConflict) -> None:
        self.conflict = conflict
        super().__init__(response, "Spine rejected memory creation with a domain conflict")


class PatchMemoryConflictError(SpineResponseError):
    """Memory PATCH hit one of C.4's exact domain conflicts."""

    def __init__(self, response: httpx.Response, conflict: PatchMemoryConflict) -> None:
        self.conflict = conflict
        super().__init__(response, "Spine rejected memory patch with a domain conflict")


_JSON_MEDIA_TYPE = "application/json"
_PROBLEM_MEDIA_TYPE = "application/problem+json"
_PREPARE_RESPONSE = TypeAdapter(InjectPrepareResponse)
_COMMIT_RESPONSE = TypeAdapter(InjectCommitResponse)
_FEEDBACK_RESPONSE = TypeAdapter(FeedbackResponse)
_INJECTION_EVENT_ANNOTATIONS_RESPONSE = TypeAdapter(InjectionEventAnnotationsResponse)
_CREATED_RESPONSE = TypeAdapter(CreatedMemoryResponse)
_SIMILAR_RESPONSE = TypeAdapter(SimilarMemoriesResponse)
_CREATE_CONFLICT = TypeAdapter(CreateMemoryConflict)
_MEMORY_SPLIT_RESPONSE = TypeAdapter(MemorySplitResponse)
_MEMORY_UNIT = TypeAdapter(MemoryUnit)
_PATCH_CONFLICT = TypeAdapter(PatchMemoryConflict)
_MEMORY_LIST_RESPONSE = TypeAdapter(PagedMemoryListResponse)
_SEARCH_RESPONSE = TypeAdapter(SearchResponse)
_SPEND_EVENTS_RESPONSE = TypeAdapter(SpendEventsResponse)
_SPEND_TABLE_SNAPSHOT = TypeAdapter(SpendTableSnapshot)
_PALACE_IDENTITY = TypeAdapter(PalaceIdentity)
_VITALS_SNAPSHOT = TypeAdapter(VitalsSnapshot)
_VITALS_RECONCILIATION = TypeAdapter(VitalsReconciliation)
_MEMORY_GRAPH_SNAPSHOT = TypeAdapter(MemoryGraphSnapshot)
_SCORER_CONSOLE_SNAPSHOT = TypeAdapter(ScorerConsoleSnapshot)
_RETRAIN_RESPONSE = TypeAdapter(RetrainResponse)
_SCORER_CONFIGURATION = TypeAdapter(ScorerConfigurationView)
_SCORER_SIMULATION = TypeAdapter(ScorerSimulationResponse)
_SCORER_AUDITION = TypeAdapter(ScorerAuditionResponse)
_EXTRACTION_RESPONSE = TypeAdapter(ExtractionResponse)
_PROJECT_BACKFILL_RESPONSE = TypeAdapter(ProjectBackfillResponse)
_QUEUE_RESPONSE = TypeAdapter(QueueResponse)
_CURATOR_ACTIVITY = TypeAdapter(CuratorActivity)
_CURATOR_PROGRESS = TypeAdapter(CuratorProgress)
_STAGE_SYMPHONY_MEMORY_RESPONSE = TypeAdapter(StageSymphonyMemoryResponse)
_SYMPHONY_VISIBILITY_RESPONSE = TypeAdapter(SymphonyVisibilityResponse)
_RESOLVE_SYMPHONY_RUN_RESPONSE = TypeAdapter(ResolveSymphonyRunResponse)
_QUEUE_DECISION_RESPONSE = TypeAdapter(QueueDecisionResponse)
_BATCH_DECISION_RESPONSE = TypeAdapter(BatchDecisionResponse)
_TRANSCRIPT_APPEND_RESPONSE = TypeAdapter(TranscriptAppendResult)
_TRANSCRIPT_LIST_RESPONSE = TypeAdapter(TranscriptList)
_TRANSCRIPT_STATUS_RESPONSE = TypeAdapter(TranscriptStatus)
_PROBLEM_DETAIL = TypeAdapter(ProblemDetail)


# Owner 2026-10-07 (PLAN M4IN ALSO, FL-173): a LOST request is tried twice more for reads and
# for the writes the Palace treats as idempotent; a refusal and /remember fail at once.
_RETRY_DELAYS = (1.0, 3.0)
_RETRYABLE_POSTS = re.compile(
    r"v1/(?:search|memories/scores|memory-graph/query|scorer-console/query"
    r"|symphony/memories/query|extractions|approval-queue/(?:batches/)?[^/]+/decisions)"
)
_LOST = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


class SpineClient:
    """Own one HTTP transport and validate every Spine response by status."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
        principal_id: str | None = None,
    ) -> None:
        normalized_url = _normalize_base_url(base_url)
        self.base_url = str(normalized_url)
        self._principal_id = principal_id
        self._metrics_scope: str | None = None
        self._projections: dict = {}
        self._graph_lock = asyncio.Lock()
        self._spend_lock = asyncio.Lock()
        self.prompt_home = None
        self._imported_fact_prompts = set()
        self._owned_queue_items: set[str] = set()
        self._owned_queue_batches: set[UUID] = set()
        self.on_busy: Callable[[str], Awaitable[None]] | None = None
        self.on_spend_receipt: Callable[[], None] | None = None
        self._busy_requests = 0
        self._client = httpx.AsyncClient(
            base_url=normalized_url,
            headers={
                "Accept": f"{_JSON_MEDIA_TYPE}, {_PROBLEM_MEDIA_TYPE}",
                "Authorization": f"Bearer {token}",
            },
            follow_redirects=False,
            timeout=timeout,
            transport=transport,
        )

    async def __aenter__(self) -> SpineClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the owned HTTP client and any caller-supplied transport."""

        for _, _, expiry in self._projections.values():
            expiry.cancel()
        self._projections.clear()
        await self._client.aclose()

    async def prepare_injection(self, request: InjectPrepareRequest) -> InjectPrepareResponse:
        """Mirror POST /v1/inject/prepare."""

        async def ask(body: InjectPrepareRequest) -> httpx.Response:
            return await self._request(
                "POST",
                "v1/inject/prepare",
                json_body=body.model_dump(mode="json", exclude_none=True, exclude_defaults=True),
            )

        try:
            response = await ask(request)
        except SpineTransportError as lost:
            if request.mode != "gate" or not isinstance(lost.__cause__, _LOST):
                raise
            # FL-173 (F230): a first check that got no answer is asked once more. The Palace
            # keeps one first check per thread, so the repeat cannot count twice: if the lost
            # one landed after all, the repeat is refused and the check it holds is read back.
            await asyncio.sleep(_RETRY_DELAYS[0])
            response = await ask(request)
            if response.status_code == 409:
                held = await self.restore_injection(request.thread_id, request.principal_id)
                if held is not None and held.pending:
                    return held.prepared
        try:
            return _expect_success(response, status=200, adapter=_PREPARE_RESPONSE)
        except SpineProblemError as exc:
            # A published Palace requires the original owner when rescoring an old thread.
            if (
                request.mode != "autonomous"
                or request.agent_id != "osimos"
                or exc.status_code != 409
                or exc.problem.detail
                != "The thread ID is already assigned to different request metadata."
            ):
                raise
        response = await ask(request.model_copy(update={"agent_id": "nocturne"}))
        return _expect_success(response, status=200, adapter=_PREPARE_RESPONSE)

    async def restore_injection(
        self,
        thread_id: UUID,
        principal_id: str,
    ) -> RestoredInjection | None:
        response = await self._request(
            "GET",
            f"v1/inject/threads/{thread_id}",
            params={"principal_id": principal_id},
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(RestoredInjection | None))

    async def conversations(
        self, principal_id: str, thread_id: UUID | None = None
    ) -> list[JsonObject]:
        path = "v1/conversations" if thread_id is None else f"v1/conversations/{thread_id}/turns"
        response = await self._request("GET", path, params={"principal_id": principal_id})
        return _expect_success(response, status=200, adapter=TypeAdapter(list[JsonObject]))

    async def commit_injection(self, request: InjectCommitRequest) -> InjectCommitResponse:
        """Mirror POST /v1/inject/commit."""

        response = await self._request(
            "POST",
            "v1/inject/commit",
            json_body=_request_body(request),
        )
        return _expect_success(response, status=200, adapter=_COMMIT_RESPONSE)

    async def submit_answer(self, request: InjectionAnswer) -> InjectionAnswerResult:
        response = await self._request(
            "POST", "v1/inject/answer", json_body=request.model_dump(mode="json", exclude_none=True)
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(InjectionAnswerResult))

    async def submit_feedback(self, request: FeedbackRequest) -> FeedbackResponse:
        """Mirror POST /v1/feedback."""

        response = await self._request(
            "POST",
            "v1/feedback",
            json_body=_request_body(request),
        )
        return _expect_success(response, status=200, adapter=_FEEDBACK_RESPONSE)

    async def annotate_injection_events(
        self,
        request: InjectionEventAnnotationsRequest,
    ) -> InjectionEventAnnotationsResponse:
        """Mirror A-053 POST /v1/injection-event-annotations."""

        response = await self._request(
            "POST",
            "v1/injection-event-annotations",
            json_body=_request_body(request),
        )
        return _expect_success(
            response,
            status=200,
            adapter=_INJECTION_EVENT_ANNOTATIONS_RESPONSE,
        )

    async def create_memory(self, request: CreateMemoryRequest) -> CreateMemoryResponse:
        """Mirror POST /v1/memories."""

        response = await self._request(
            "POST",
            "v1/memories",
            json_body=_request_body(request),
        )
        if response.status_code == 201:
            return _decode_json(response, _CREATED_RESPONSE)
        if response.status_code == 200:
            return _decode_json(response, _SIMILAR_RESPONSE)
        if response.status_code == 409 and _media_type(response) == _JSON_MEDIA_TYPE:
            conflict = _decode_json(response, _CREATE_CONFLICT)
            # WALL Palace writes / C.4: propagate a refused create without claiming a save.
            raise CreateMemoryConflictError(response, conflict)
        _raise_problem(response)

    async def create_memory_split(self, request: MemorySplitRequest) -> CreateMemorySplitResponse:
        """Mirror A-049 POST /v1/memory-splits."""

        response = await self._request(
            "POST",
            "v1/memory-splits",
            json_body=_request_body(request),
        )
        if response.status_code == 201:
            return _decode_json(response, _MEMORY_SPLIT_RESPONSE)
        if response.status_code == 200:
            return _decode_json(response, _SIMILAR_RESPONSE)
        if response.status_code == 409 and _media_type(response) == _JSON_MEDIA_TYPE:
            conflict = _decode_json(response, _CREATE_CONFLICT)
            # WALL Palace writes / C.4: propagate a refused create without claiming a save.
            raise CreateMemoryConflictError(response, conflict)
        _raise_problem(response)

    async def patch_memory(
        self, memory_id: UUID, request: PatchMemoryRequest
    ) -> PatchMemoryResponse:
        """Mirror PATCH /v1/memories/{id}."""

        response = await self._request(
            "PATCH",
            f"v1/memories/{memory_id}",
            json_body=_request_body(request),
        )
        if response.status_code == 200:
            return _decode_json(response, _MEMORY_UNIT)
        if response.status_code == 409 and _media_type(response) == _JSON_MEDIA_TYPE:
            conflict = _decode_json(response, _PATCH_CONFLICT)
            # WALL Palace writes / C.4: propagate CAS refusal without claiming an edit.
            raise PatchMemoryConflictError(response, conflict)
        _raise_problem(response)

    async def list_memories(self, params: ListMemoriesParams) -> PagedMemoryListResponse:
        """List heads; daemon-bound clients use the server-scoped graph projection."""

        if self._principal_id is not None:
            # The legacy list is Palace-wide; the graph filters in SQL and
            # carries complete heads, so a daemon never downloads peer memories.
            graph = await self.memory_graph(
                MemoryGraphQuery(principal_id=self._principal_id, memory_ids=None)
            )
            memories = [MemoryUnit.model_validate(node["memory"]) for node in graph.nodes]
            memories = [
                memory
                for memory in memories
                if memory.principal_id == self._principal_id
                and (params.status is None or memory.status == params.status)
                and (params.project_key is None or memory.project_key == params.project_key)
                and (
                    not params.q
                    or any(
                        params.q.strip().casefold() in value.casefold()
                        for value in (memory.label, memory.body)
                    )
                )
            ]
            memories.sort(key=lambda memory: str(memory.memory_id))
            memories.sort(key=lambda memory: memory.updated_at, reverse=True)
            return PagedMemoryListResponse(
                items=memories[params.offset : params.offset + params.limit],
                total=len(memories),
                limit=params.limit,
                offset=params.offset,
            )

        response = await self._request(
            "GET",
            "v1/memories",
            params=params.model_dump(mode="json", exclude_none=True),
        )
        return _expect_success(response, status=200, adapter=_MEMORY_LIST_RESPONSE)

    async def search(self, request: SearchRequest) -> SearchResponse:
        """Mirror POST /v1/search."""

        response = await self._request(
            "POST",
            "v1/search",
            json_body=_request_body(request),
        )
        return _expect_success(response, status=200, adapter=_SEARCH_RESPONSE)

    async def record_spend_events(self, request: SpendEventsRequest) -> SpendEventsResponse:
        """Synchronously mirror A-027 POST /v1/spend/events."""

        response = await self._request(
            "POST",
            "v1/spend/events",
            json_body=_request_body(request),
        )
        result = _expect_success(response, status=200, adapter=_SPEND_EVENTS_RESPONSE)
        if result.accepted and self.on_spend_receipt:
            self.on_spend_receipt()
        return result

    async def vitals_snapshot(self) -> VitalsSnapshot:
        """Read A-028's live trailing-hour Palace Vitals snapshot."""

        response = await self._request("GET", "v1/vitals", params=await self._metrics_params())
        return _expect_metrics_success(response, adapter=_VITALS_SNAPSHOT)

    async def thread_vitals_snapshot(self, thread_id: UUID) -> VitalsSnapshot:
        response = await self._request(
            "GET", f"v1/vitals/threads/{thread_id}", params=await self._metrics_params()
        )
        return _expect_metrics_success(response, adapter=_VITALS_SNAPSHOT)

    async def spend_table(self, thread_ids: list[UUID] | None = None) -> SpendTableSnapshot | None:
        """Read M3SP's table projection; a 404 is an older Palace, not broken chat."""

        params = await self._metrics_params()
        if thread_ids is not None:
            if not thread_ids:
                return SpendTableSnapshot(
                    as_of=datetime.now(UTC), window_minutes=60, threads=[], purposes=[]
                )
            params["thread_id"] = [str(thread_id) for thread_id in thread_ids]
        async with self._spend_lock:
            return await self._read_projection(
                "GET", "v1/spend/table", _SPEND_TABLE_SNAPSHOT, params=params
            )

    async def _metrics_params(self) -> JsonObject:
        principal_id = self._principal_id or "local"
        if self._metrics_scope is None:
            response = await self._request(
                "GET", "v1/identity", params={"principal_id": principal_id}
            )
            if response.status_code == 404:
                # F094: an older Palace cannot safely serve verification metrics.
                raise SpineClientError("Update the Palace to read principal-scoped metrics.")
            identity = _expect_success(response, status=200, adapter=_PALACE_IDENTITY)
            self._metrics_scope = "palace" if identity.is_owner else "principal"
        return {"principal_id": principal_id, "scope": self._metrics_scope}

    async def reconcile_spend(self) -> VitalsReconciliation:
        """A-080: run the owner's broker reconciliation now."""

        response = await self._request(
            "POST",
            "v1/spend/reconciliation",
            params={"principal_id": self._principal_id or "local"},
        )
        # WALL owner authority / A-080: the shared key's bill is the owner's to read.
        if response.status_code == 403:
            raise SpineOwnershipError(response.json().get("detail", "Reconciliation was refused."))
        return _expect_success(response, status=200, adapter=_VITALS_RECONCILIATION)

    async def record_invoice(self, invoice: InfrastructureInvoice) -> SpendEventsResponse:
        response = await self._request(
            "POST",
            "v1/spend/invoices",
            params={"principal_id": self._principal_id or "local"},
            json_body=invoice.model_dump(mode="json"),
        )
        # WALL owner authority / A-066: an invoice refusal must reach the owner form.
        if response.status_code == 403:
            raise SpineOwnershipError(response.json().get("detail", "Invoice was refused."))
        result = _expect_success(response, status=200, adapter=_SPEND_EVENTS_RESPONSE)
        if result.accepted and self.on_spend_receipt:
            self.on_spend_receipt()
        return result

    async def memory_graph(self, request: MemoryGraphQuery) -> MemoryGraphSnapshot:
        async with self._graph_lock:
            return await self._read_projection(
                "POST",
                "v1/memory-graph/query",
                _MEMORY_GRAPH_SNAPSHOT,
                json_body=request.model_dump(mode="json"),
            )

    async def _read_projection(self, method, path, adapter, *, params=None, json_body=None):
        # A scoped snapshot belongs to this client and exact query. An older Palace
        # ignores the opt-in header and keeps returning the full response.
        key = (path, json.dumps([params, json_body], sort_keys=True))
        cached = self._projections.get(key)
        response = await self._request(
            method,
            path,
            params=params,
            json_body=json_body,
            headers={
                name: cached[0] if cached else ""
                for name in ("X-Osimos-Revision", "X-Nocturne-Revision")
            },
        )
        if response.status_code == 204:
            # A-035: an empty response can only renew a scoped body already in hand.
            if cached is None:
                raise SpineClientError(
                    "Palace returned an unchanged projection without a cached body"
                )
            try:
                instant = datetime.fromisoformat(
                    response.headers.get("X-Osimos-As-Of") or response.headers["X-Nocturne-As-Of"]
                )
                # A-035: a naive time cannot date a snapshot.
                if instant.utcoffset() is None:
                    raise ValueError
            except (KeyError, ValueError) as exc:
                # A-035: an unchanged reply must date the cached body unambiguously.
                raise SpineClientError("Palace returned an invalid projection timestamp") from exc
            revision, body, _ = cached
            result = body.model_copy(update={"as_of": instant})
        else:
            if method == "GET" and response.status_code == 404:
                return None
            result = (
                _expect_metrics_success(response, adapter=adapter)
                if method == "GET"
                else _expect_success(response, status=200, adapter=adapter)
            )
            revision = response.headers.get(
                "X-Osimos-Revision", response.headers.get("X-Nocturne-Revision")
            )
        if cached is not None:
            cached[2].cancel()
        if revision is None:
            self._projections.pop(key, None)
        else:
            # Keep every actively polled scope, including a 60 s Spend view. An idle
            # scope releases its body even if nobody ever opens another page.
            expiry = asyncio.get_running_loop().call_later(120, self._projections.pop, key, None)
            self._projections[key] = (revision, result, expiry)
        return result

    async def memory_scores(
        self, request: InjectPrepareRequest, memory_ids: list[UUID]
    ) -> dict[str, float]:
        """M3MP: score visible memories without recording a gate or injection."""
        response = await self._request(
            "POST",
            "v1/memories/scores",
            json_body={
                **request.model_dump(mode="json"),
                "memory_ids": [str(value) for value in memory_ids],
            },
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, float]))

    async def scorer_console(self, request: ScorerConsoleQuery) -> ScorerConsoleSnapshot:
        params = await self._metrics_params()
        # INCIDENT F100: a status request cannot override the daemon's principal.
        if request.principal_id != params["principal_id"]:
            raise SpineOwnershipError("Status reads must use this daemon's principal.")
        response = await self._request(
            "POST",
            "v1/scorer-console/query",
            params={"scope": params["scope"]},
            json_body=request.model_dump(mode="json"),
        )
        return _expect_metrics_success(response, adapter=_SCORER_CONSOLE_SNAPSHOT)

    async def retrain(self) -> RetrainResponse:
        """Invoke the owner-only manual learner trigger with this daemon's identity."""

        response = await self._request(
            "POST", "retrain", params={"principal_id": self._principal_id or "local"}, timeout=360.0
        )
        return _expect_metrics_success(response, adapter=_RETRAIN_RESPONSE)

    async def start_retrain_job(self) -> RetrainJobView:
        response = await self._request(
            "POST", "v1/retrain-jobs", params={"principal_id": self._principal_id or "local"}
        )
        if response.status_code != 202:
            _raise_problem(response)
        return TypeAdapter(RetrainJobView).validate_json(response.content)

    async def retrain_job(self, job_id: str) -> RetrainJobView:
        response = await self._request(
            "GET",
            f"v1/retrain-jobs/{job_id}",
            params={"principal_id": self._principal_id or "local"},
        )
        return _expect_metrics_success(response, adapter=TypeAdapter(RetrainJobView))

    async def compaction_policy(self) -> dict:
        response = await self._request(
            "GET", "v1/compaction-policy", params={"principal_id": self._principal_id or "local"}
        )
        if response.status_code != 200:
            _raise_problem(response)
        return response.json()

    async def compaction_backtest(self, memory_size: int | None, preview: bool) -> dict:
        response = await self._request(
            "POST",
            "v1/compaction-backtest",
            params={"principal_id": self._principal_id or "local"},
            json_body={"memory_size": memory_size, "preview": preview},
            timeout=360.0,
        )
        if response.status_code != 200:
            _raise_problem(response)
        return response.json()

    async def notify_compaction(self, event_uid: str, thread_id: UUID, *, record=None) -> None:
        response = await self._request(
            "POST",
            "v1/compactions",
            params={"principal_id": self._principal_id or "local"},
            json_body={
                "event_uid": event_uid,
                "thread_id": str(thread_id),
                **({"record": record} if record else {}),
            },
        )
        if response.status_code != 202:
            _raise_problem(response)

    async def create_scorer_config(
        self, request: CreateScorerConfigRequest
    ) -> ScorerConfigurationView:
        response = await self._request(
            "POST", "v1/scorer-configs", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=_SCORER_CONFIGURATION)

    async def simulate_scorer(self, request: ScorerSimulationRequest) -> ScorerSimulationResponse:
        response = await self._request(
            "POST",
            "v1/scorer-simulations",
            json_body=request.model_dump(mode="json"),
        )
        return _expect_success(response, status=200, adapter=_SCORER_SIMULATION)

    async def audition_scorer(self, request: ScorerAuditionRequest) -> ScorerAuditionResponse:
        response = await self._request(
            "POST", "v1/scorer-auditions", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=_SCORER_AUDITION)

    async def activate_scorer_config(
        self, version: str, request: ActivateScorerConfigRequest
    ) -> ScorerConfigurationView:
        response = await self._request(
            "POST",
            f"v1/scorer-configs/{version}/activate",
            json_body=_request_body(request),
        )
        return _expect_success(response, status=200, adapter=_SCORER_CONFIGURATION)

    async def extractor_configuration(self, principal_id: str) -> str:
        response = await self._request(
            "GET",
            "v1/conversation-extractions/configuration",
            params={"principal_id": principal_id},
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, str]))["version"]

    async def conversation_extraction(self, request: ConversationExtraction) -> ConversationResult:
        response = await self._request(
            "POST",
            "v1/conversation-extractions",
            json_body=request.model_dump(mode="json", exclude_none=True, exclude_defaults=True),
            timeout=1800.0,
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(ConversationResult))

    async def extraction_idle_cutoff(self):
        response = await self._request("GET", "v1/conversation-extractions/idle-cutoff")
        return _expect_success(
            response, status=200, adapter=TypeAdapter(dict[str, datetime | None])
        )["cutoff"]

    async def extractor_model_policy(self, principal_id: str, policy: str | None = None) -> str:
        path = "v1/conversation-extractions/model-policy"
        response = (
            await self._request("GET", path, params={"principal_id": principal_id})
            if policy is None
            else await self._request(
                "PUT", path, json_body={"principal_id": principal_id, "policy": policy}
            )
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, str]))["policy"]

    async def create_extraction(self, request: ExtractionRequest) -> ExtractionResponse:
        response = await self._request("POST", "v1/extractions", json_body=_request_body(request))
        return _expect_success(response, status=200, adapter=_EXTRACTION_RESPONSE)

    async def backfill_projects(self, request: ProjectBackfillRequest) -> ProjectBackfillResponse:
        response = await self._request(
            "POST", "v1/memories/projects", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=_PROJECT_BACKFILL_RESPONSE)

    async def _import_fact_prompts(self, principal_id):
        if (
            self.prompt_home is None
            or principal_id != (self._principal_id or "local")
            or principal_id in self._imported_fact_prompts
        ):
            return
        from harness._shared.prompt import PromptEdit
        from harness.prompt_run import HomePrompts

        log = logging.getLogger(__name__)
        try:
            edits = TypeAdapter(dict[str, Any]).validate_python(
                HomePrompts(self.prompt_home).read()
            )
            edits = {
                key: edit for key, edit in edits.items() if key.startswith(("remember.", "seed."))
            }
            if edits and (await self._metrics_params())["scope"] == "palace":
                for key, edit in edits.items():
                    try:
                        await self.save_agent_prompt(
                            principal_id, key, PromptEdit.model_validate(edit), if_absent=True
                        )
                    except (ValueError, SpineResponseError) as exc:
                        if isinstance(exc, SpineResponseError) and exc.status_code >= 500:
                            raise
                        log.warning(
                            "Legacy prompt %s was not imported (%s).", key, type(exc).__name__
                        )
        except (OSError, SpineClientError) as exc:
            log.warning("Legacy prompt import unavailable (%s).", type(exc).__name__)
            return
        except ValueError:
            log.warning("Legacy prompt file was invalid and was not imported.")
        self._imported_fact_prompts.add(principal_id)

    async def remember(self, body):
        await self._import_fact_prompts(body["principal_id"])
        response = await self._request("POST", "v1/remember", json_body=body, timeout=1800)
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, Any]))

    async def seed_document(self, body):
        await self._import_fact_prompts(body["principal_id"])
        try:
            response = await self._request("POST", "v1/seeds", json_body=body, timeout=1800)
        except SpineTransportError:
            pending = await self.approval_queue(body["principal_id"], birthplace="seed")
            digest = sha256(body["markdown"].encode()).hexdigest()
            cards = [
                card.model_dump(mode="json")
                for card in pending.cards
                if str(card.batch_uid) == str(body["batch_uid"]) and card.source_sha256 == digest
            ]
            if not cards:
                raise
            return {"batch_uid": str(body["batch_uid"]), "cards": cards, "duplicate_count": 0}
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, Any]))

    async def approval_queue(
        self,
        principal_id: str,
        *,
        thread_id: UUID | None = None,
        birthplace: Literal["thread", "seed", "symphony", "curator"] | None = None,
    ) -> QueueResponse:
        params: JsonObject = {"principal_id": principal_id}
        if thread_id is not None:
            params["thread_id"] = str(thread_id)
        if birthplace is not None:
            params["birthplace"] = birthplace
        response = await self._request("GET", "v1/approval-queue", params=params)
        result = _expect_success(response, status=200, adapter=_QUEUE_RESPONSE)
        for card in result.cards:
            if card.candidate.principal_id == self._principal_id:
                self._owned_queue_items.add(card.item_uid)
                if card.batch_uid is not None:
                    self._owned_queue_batches.add(card.batch_uid)
        return result

    async def curator_activity(self, principal_id: str) -> CuratorActivity | None:
        """Read curator activity; a 404 is an older Palace, not broken chat."""

        response = await self._request("GET", "v1/curation", params={"principal_id": principal_id})
        if response.status_code == 404:
            return None
        return _expect_success(response, status=200, adapter=_CURATOR_ACTIVITY)

    async def agent_prompts(self, principal_id):
        await self._import_fact_prompts(principal_id)
        response = await self._request(
            "GET", "v1/agent-prompts", params={"principal_id": principal_id}
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(list[dict[str, Any]]))

    async def save_agent_prompt(self, principal_id, prompt_id, edit, *, if_absent=False):
        response = await self._request(
            "PUT",
            f"v1/agent-prompts/{prompt_id}",
            params={"principal_id": principal_id, **({"if_absent": "true"} if if_absent else {})},
            json_body=edit.model_dump(),
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, Any]))

    async def curator_model_policy(self, principal_id: str, policy: str | None = None) -> str:
        response = await self._request(
            "GET" if policy is None else "PUT",
            "v1/curation/model-policy",
            **(
                {"params": {"principal_id": principal_id}}
                if policy is None
                else {"json_body": {"principal_id": principal_id, "policy": policy}}
            ),
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, str]))["policy"]

    async def curator_progress(self, principal_id: str, after: int = 0) -> CuratorProgress:
        """M3VZ / A-068: read real, principal-scoped transitions before a pass completes."""
        response = await self._request(
            "GET", "v1/curation/progress", params={"principal_id": principal_id, "after": after}
        )
        return _expect_success(response, status=200, adapter=_CURATOR_PROGRESS)

    async def stage_symphony_memory(
        self, request: StageSymphonyMemoryRequest
    ) -> StageSymphonyMemoryResponse:
        response = await self._request(
            "POST", "v1/symphony/memories", json_body=_request_body(request)
        )
        return _expect_success(response, status=201, adapter=_STAGE_SYMPHONY_MEMORY_RESPONSE)

    async def visible_symphony_memories(
        self, request: SymphonyVisibilityRequest
    ) -> SymphonyVisibilityResponse:
        response = await self._request(
            "POST", "v1/symphony/memories/query", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=_SYMPHONY_VISIBILITY_RESPONSE)

    async def resolve_symphony_run(
        self, run_id: str, request: ResolveSymphonyRunRequest
    ) -> ResolveSymphonyRunResponse:
        response = await self._request(
            "POST", f"v1/symphony/runs/{run_id}/resolve", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=_RESOLVE_SYMPHONY_RUN_RESPONSE)

    async def decide_queue_item(
        self, item_uid: str, request: QueueDecisionRequest
    ) -> QueueDecisionResponse:
        await self._require_owned_queue(item_uid=item_uid)
        response = await self._request(
            "POST", f"v1/approval-queue/{item_uid}/decisions", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=_QUEUE_DECISION_RESPONSE)

    async def queue_feedback(self, item_uid: str, request: QueueFeedbackRequest) -> dict[str, str]:
        await self._require_owned_queue(item_uid=item_uid)
        response = await self._request(
            "POST", f"v1/approval-queue/{item_uid}/feedback", json_body=_request_body(request)
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, str]))

    async def decide_queue_batch(
        self, batch_uid: UUID, request: QueueDecisionRequest
    ) -> BatchDecisionResponse:
        await self._require_owned_queue(batch_uid=batch_uid)
        response = await self._request(
            "POST",
            f"v1/approval-queue/batches/{batch_uid}/decisions",
            json_body=_request_body(request),
        )
        return _expect_success(response, status=200, adapter=_BATCH_DECISION_RESPONSE)

    async def _require_owned_queue(
        self, *, item_uid: str | None = None, batch_uid: UUID | None = None
    ) -> None:
        if self._principal_id is None:
            return
        if item_uid in self._owned_queue_items or batch_uid in self._owned_queue_batches:
            return
        await self.approval_queue(self._principal_id)
        if item_uid not in self._owned_queue_items and batch_uid not in self._owned_queue_batches:
            # WALL Palace writes / F069, F076: a queue refusal must never be reported as success.
            raise SpineOwnershipError(
                "This queue decision does not belong to this identity. Refresh the queue."
            )

    async def append_transcripts(self, request: AppendTranscriptsRequest) -> TranscriptAppendResult:
        response = await self._request("POST", "v1/transcripts", json_body=_request_body(request))
        return _expect_success(response, status=200, adapter=_TRANSCRIPT_APPEND_RESPONSE)

    async def transcripts(self, principal_id: str) -> TranscriptList:
        response = await self._request(
            "GET", "v1/transcripts", params={"principal_id": principal_id}
        )
        return _expect_success(response, status=200, adapter=_TRANSCRIPT_LIST_RESPONSE)

    async def transcript_status(self, principal_id: str) -> TranscriptStatus:
        response = await self._request(
            "GET", "v1/transcripts/status", params={"principal_id": principal_id}
        )
        return _expect_success(response, status=200, adapter=_TRANSCRIPT_STATUS_RESPONSE)

    async def jobs(self, machine_id: str) -> JsonObject:
        response = await self._request(
            "GET", "v1/jobs", params={"principal_id": self._principal_id, "machine_id": machine_id}
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, Any]))

    async def job_write(self, method: str, path: str, body: JsonObject) -> JsonObject:
        response = await self._request(
            method, path, json_body={**body, "principal_id": self._principal_id}
        )
        return _expect_success(response, status=200, adapter=TypeAdapter(dict[str, Any]))

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: JsonObject | None = None,
        params: JsonObject | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        retryable = method == "GET" or (
            method == "POST" and _RETRYABLE_POSTS.fullmatch(path) is not None
        )
        delays = list(_RETRY_DELAYS)
        busy = False
        recovered = False
        try:
            while True:
                try:
                    response = await self._client.request(
                        method,
                        path,
                        json=json_body,
                        params=params,
                        headers=headers,
                        timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
                    )
                    if (
                        path == "v1/remember"
                        or (
                            path == "v1/seeds"
                            and "markdown" in (json_body or {})
                            and "candidates" not in json_body
                        )
                        or response.status_code not in {429, 503}
                    ):
                        recovered = True
                        return response
                    if path == "v1/conversation-extractions" and response.status_code == 503:
                        try:
                            problem = _PROBLEM_DETAIL.validate_json(response.content, strict=True)
                        except ValueError:
                            pass
                        else:
                            if problem.detail == "Memory extraction needs SPINE_OPENAI_API_KEY.":
                                # WALL A-079: configuring a missing key requires the owner's action.
                                raise ExtractorKeyMissing(
                                    response, ExtractorKeyMissing.public_message
                                )
                            if problem.detail == ExtractorModelRefused.public_message:
                                # WALL A-079: a provider refusal waits for a settings change.
                                raise ExtractorModelRefused(
                                    response, ExtractorModelRefused.public_message
                                )
                    background_cut = path == "v1/conversation-extractions/configuration" or (
                        path == "v1/conversation-extractions"
                        and (json_body or {}).get("reason") == "compaction"
                    )
                    if not busy and not background_cut:
                        busy = True
                        self._busy_requests += 1
                        if self.on_busy is not None:
                            await self.on_busy("retrying")
                    if not delays:
                        try:
                            problem = _PROBLEM_DETAIL.validate_json(response.content, strict=True)
                        except ValueError:
                            # INCIDENT F195: exhausted cloud busy responses need a plain message.
                            raise SpineBusyError(response) from None
                        # INCIDENT F195: preserve the typed refusal after bounded retries.
                        raise SpineProblemError(response, problem)
                except _LOST as exc:
                    if not retryable or not delays:
                        raise (
                            SpineTimeoutError
                            if isinstance(exc, httpx.TimeoutException)
                            and not isinstance(exc, httpx.ConnectTimeout)
                            else SpineTransportError
                        ) from exc
                except httpx.RequestError as exc:
                    raise SpineTransportError from exc
                await asyncio.sleep(delays.pop(0))
        finally:
            if busy:
                self._busy_requests -= 1
                if self.on_busy is not None and not self._busy_requests:
                    await self.on_busy("ready" if recovered else "failed")


def _request_body(request: ContractModel) -> JsonObject:
    return request.model_dump(mode="json", exclude_none=True)


def _normalize_base_url(base_url: str) -> httpx.URL:
    raw_url = base_url.strip()
    parsed = httpx.URL(raw_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.host
        or parsed.userinfo
        or parsed.query
        or b"?" in parsed.raw_path
        or parsed.fragment
        or "#" in raw_url
    ):
        # WALL credentials / ADR015: send the token only to an unambiguous HTTP endpoint.
        raise ValueError(
            "base_url must be absolute HTTP(S) without credentials, query, or fragment"
        )
    return parsed.copy_with(raw_path=parsed.raw_path.rstrip(b"/") + b"/")


def _expect_metrics_success[ResponseT](
    response: httpx.Response, *, adapter: TypeAdapter[ResponseT]
) -> ResponseT:
    # INCIDENT F076: preserve the Palace's ownership refusal at the rack boundary.
    if response.status_code == 403:
        problem = _decode_json(response, _PROBLEM_DETAIL)
        raise SpineOwnershipError(problem.detail or "Palace metrics access was refused.")
    return _expect_success(response, status=200, adapter=adapter)


def _expect_success[ResponseT](
    response: httpx.Response,
    *,
    status: int,
    adapter: TypeAdapter[ResponseT],
) -> ResponseT:
    if response.status_code != status:
        _raise_problem(response)
    return _decode_json(response, adapter)


def _decode_json[ResponseT](
    response: httpx.Response,
    adapter: TypeAdapter[ResponseT],
) -> ResponseT:
    try:
        return adapter.validate_json(response.content, strict=True)
    except ValueError as exc:
        # INCIDENT F073: retain the HTTP response so busy Palace retries stay distinct from absence.
        raise SpineResponseError(response, "Spine returned a body outside C.4") from exc


def _raise_problem(response: httpx.Response) -> Never:
    problem = _decode_json(response, _PROBLEM_DETAIL)
    # INCIDENT F076: carry the actual Palace refusal to the deciding surface.
    raise SpineProblemError(response, problem)


def _media_type(response: httpx.Response) -> str:
    return response.headers.get("content-type", "").partition(";")[0].strip().lower()
