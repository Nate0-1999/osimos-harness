"""FastAPI daemon: built static shell plus the routed C.7 WebSocket seam."""

import argparse
import asyncio
import json
import logging
import os
import subprocess
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import uvicorn
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from harness import __version__
from harness._shared.prompt import PromptEdit
from harness.agent import HarnessAgent
from harness.agent_prompts import MEMORY_PROMPT_IDS, PROMPTS, HomePrompts
from harness.agent_runtime import PydanticAITurnRunner
from harness.checkpoints import WorkspaceCheckpoints
from harness.commands import browser_open_web_command
from harness.config import HarnessSettings
from harness.context_window import (
    ContextWindowSnapshot,
    ContextWindowTracker,
    OverwhelmSnapshot,
    OverwhelmTracker,
)
from harness.envelope import (
    Envelope,
    EnvelopeFactory,
    GateCommitPayload,
    MemoryPanelItem,
    MessageType,
    PromptSubmitPayload,
    RunCancelPayload,
    StopReason,
    ThreadSnapshotRequestPayload,
)
from harness.extraction import ExtractionIdleScheduler, ExtractionService, ThreadEndResult
from harness.jobs import JobScheduler, WorkflowModelResolver, WorkflowTurnRunner
from harness.lifecycle import discard_prepared_restore, list_local_backups, prepare_local_restore
from harness.memory_gate import MemoryGateTurnRunner
from harness.memory_outbox import MemoryOutbox, QueuedWrite
from harness.memory_panel import MemoryPanelController, ThreadMemoryContextRegistry
from harness.model_policy import (
    ModelCatalogUnavailable,
    ModelPolicyResolver,
    ThreadModelResolution,
    ThreadModelResolver,
    browse_models,
    measured_token_burn,
    parse_model_policy,
)
from harness.model_router import CompletionRouter, ModelConfigurationError
from harness.onboarding import (
    VERIFICATION_PREFIXES,
    check_profile_package,
    load_config,
    osimos_home,
    require_memory_package,
    set_transcript_backup,
)
from harness.palace_mirror import LocalCopySnapshot, PalaceMirror
from harness.parameter_registry import (
    ParameterSnapshot,
    ParameterWriteRequest,
    ParameterWriteViolation,
)
from harness.private_link import protect_entry
from harness.progressive_prompt import workspace_location_path
from harness.pydantic_harness_adapter import discover_skill_libraries
from harness.rack_query import RackQueryResult
from harness.receipt_queue import SpendReceiptQueue
from harness.recipe_graph import RecipeGraphSnapshot
from harness.resources import ResourceWatch
from harness.run_loop import ProjectBindingConflict, PromptIdConflict, RunLoop, ThreadWorkspaceMoved
from harness.run_protocol import RunEmitter, TurnOutcome, UsageSnapshot
from harness.seed import SeedUploadRequest
from harness.seed_identity import seed_batch_uid
from harness.seed_jump_start import AgentFileOffers, discover_agent_files
from harness.spend import cache_savings
from harness.spend_walls import SpendLimits, SpendWalls
from harness.spine_client import (
    ActivateScorerConfigRequest,
    BatchDecisionResponse,
    CreateScorerConfigRequest,
    ExtractorSettingsError,
    FeedbackRequest,
    InfrastructureInvoice,
    InjectPrepareRequest,
    MemoryGraphQuery,
    MemoryGraphSnapshot,
    QueueDecisionIntent,
    QueueDecisionRequest,
    QueueDecisionResponse,
    QueueFeedbackIntent,
    QueueFeedbackRequest,
    RackScorerActivateRequest,
    RackScorerAuditionRequest,
    RackScorerForceRequest,
    RackScorerSimulationRequest,
    RetrainJobView,
    RetrainResponse,
    ScorerAuditionRequest,
    ScorerAuditionResponse,
    ScorerConfigurationView,
    ScorerConsoleQuery,
    ScorerConsoleSnapshot,
    ScorerSimulationRequest,
    ScorerSimulationResponse,
    SpendTableSnapshot,
    SpineClient,
    SpineClientError,
    SpineOwnershipError,
    SpineProblemError,
    SpineResponseError,
    VitalsAccounting,
    VitalsSnapshot,
)
from harness.symphony_experience import SymphonyExperience
from harness.symphony_runtime import SymphonyExecution, remove_kept_worktrees
from harness.t3_client import T3Error
from harness.t3_front import FrontServer
from harness.t3_server import T3Server
from harness.t3_sources import offers, project_sources, sources
from harness.t3_turn import SubscriptionTurns
from harness.tool_inventory import ToolInventory, ToolsetSelection, inventory
from harness.tools_memory import MemoryToolContext
from harness.toolset import Crossings
from harness.toolset_runtime import LazyStandardToolset
from harness.transcript import DamagedConversation, TranscriptJournal, TranscriptJournalUnavailable
from harness.transcript_sync import TranscriptSyncEngine

DEFAULT_WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
# M4BW: how often the local Palace copy refreshes while connected, and retries while not.
LOCAL_COPY_REFRESH_SECONDS = 60
LOCAL_COPY_RETRY_SECONDS = 15
logger = logging.getLogger(__name__)
DEFAULT_WEB_ROOT = DEFAULT_WEB_DIST.parent
MISSING_WEB_BUILD_MESSAGE = (
    "Osimos's web app is missing. Build it with `npm ci && npm run build` in the "
    "`web` directory, then run `osimos up` again."
)

type EnvelopeSender = Callable[[Envelope], Awaitable[None]]
type EnvelopeHandler = Callable[[Envelope, EnvelopeSender], Awaitable[None]]
type EnvelopeForwarder = Callable[[Envelope], Awaitable[None]]
type VitalsSnapshotReader = Callable[[], Awaitable[VitalsSnapshot]]
type ThreadVitalsSnapshotReader = Callable[[UUID], Awaitable[VitalsSnapshot]]
type SpendTableSnapshotReader = Callable[[list[UUID] | None], Awaitable[SpendTableSnapshot | None]]
type MemoryGraphReader = Callable[[str | None], Awaitable[MemoryGraphSnapshot]]
type ScorerConsoleReader = Callable[[str | None], Awaitable[ScorerConsoleSnapshot]]
type ScorerConfigWriter = Callable[[RackScorerForceRequest], Awaitable[ScorerConfigurationView]]
type ScorerSimulator = Callable[[RackScorerSimulationRequest], Awaitable[ScorerSimulationResponse]]
type ScorerAuditioner = Callable[[RackScorerAuditionRequest], Awaitable[ScorerAuditionResponse]]
type ScorerRetrainer = Callable[[], Awaitable[RetrainResponse]]
type ScorerProposalActivator = Callable[
    [str, RackScorerActivateRequest], Awaitable[ScorerConfigurationView]
]
type ContextWindowReader = Callable[[str | None], ContextWindowSnapshot]
type OverwhelmReader = Callable[[str | None], OverwhelmSnapshot]
type RecipeGraphReader = Callable[..., RecipeGraphSnapshot]
type ToolInventoryReader = Callable[[str], ToolInventory]


class ConversationCorrection(BaseModel):
    memory_id: UUID
    injection_id: UUID
    signal: Literal["mid_thread_added", "mid_thread_removed"]


class RewindRequest(BaseModel):
    prompt_id: str
    scope: Literal["conversation", "files", "both"] = "both"


class TranscriptBackupUpdate(BaseModel):
    enabled: bool


class AgentPolicyUpdate(BaseModel):
    policy: str


class ModelPinUpdate(BaseModel):
    model: str = Field(min_length=1)
    pinned: bool


class ModelBanUpdate(BaseModel):
    target: str
    banned: bool


class LocalModelSettings(BaseModel):
    url: str | None = None
    model: str | None = None
    when_offline: bool = False


class InterjectionRequest(BaseModel):
    run_id: str
    prompt: str


class T3VoicePrompt(BaseModel):
    thread: UUID
    message_id: UUID
    text: str = Field(min_length=1)


class BoundaryDecisionRequest(BaseModel):
    """F198: the owner's answer to a waiting boundary card."""

    run_id: str
    decision: Literal["allowed_once", "allowed_thread", "denied"]


class WorkerMemorySelection(BaseModel):
    memory_id: UUID
    added: bool


class AttunementTargetRequest(BaseModel):
    kind: Literal["thread", "stack"]
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    thread_ids: list[str]
    source_instance_id: str = Field(min_length=1)


class AttunementPickRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    consumer_instance_id: str = Field(min_length=1)
    source_instance_id: str = Field(min_length=1)
    target: AttunementTargetRequest
    tied_source_instance_ids: list[str] = Field(min_length=2)
    layout_signature: str = Field(min_length=1)


_OUTBOX_BUFFER_SIZE = 256
_RESYNC_CLOSE_REASON = "snapshot resync required"
_RACK_FRAME_HOST = "rack.localhost"
_RACK_MODULE_IDS = frozenset(
    {
        "header",
        "spend_strip",
        "threads",
        "conversation",
        "memory",
        "gate",
        "vitals",
        "palace_state",
        "context_bars",
        "thread_end",
        "palace_queue",
        "model_device",
        "memory_graph",
        "palace_nebula",
        "farm",
        "roots",
        "injection_console",
        "recipe",
        "jobs",
        "security",
        "profiler",
    }
)
_RACK_FRAME_CSP = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self' data:",
        "connect-src 'none'",
        "media-src 'none'",
        "object-src 'none'",
        "frame-src 'none'",
        "worker-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors http://localhost:* http://127.0.0.1:*",
    )
)
_RESERVED_TYPES = frozenset(
    {
        MessageType.RUN_STEER,
        MessageType.PLAN_UPDATE,
        MessageType.CHECKPOINT_CREATED,
        MessageType.CHECKPOINT_RESTORE,
        MessageType.PRESENCE_UPDATE,
    }
)


class _InvalidEnvelope(ValueError):
    """An inbound frame that cannot represent one C.7 envelope."""


class _UnavailableTurnRunner:
    """Honest default until composition supplies trusted run dependencies."""

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        del thread_id, prompt, emit, model_resolution
        return TurnOutcome(
            stop_reason=StopReason.ERROR,
            message_history=tuple(message_history),
            usage=UsageSnapshot(),
        )


def _reject_json_constant(value: str) -> None:
    raise json.JSONDecodeError("non-standard JSON constant", value, 0)


def _parse_envelope(raw: str) -> Envelope:
    try:
        decoded = json.loads(raw, parse_constant=_reject_json_constant)
        return Envelope.model_validate(decoded)
    except (ValueError, RecursionError) as exc:
        raise _InvalidEnvelope from exc


def _serialize_envelope(message: Envelope) -> dict[str, object]:
    """Omit optional outer IDs without dropping required null payload members."""

    wire = message.model_dump(mode="json")
    if message.agent_id is None:
        wire.pop("agent_id")
    if message.thread_id is None:
        wire.pop("thread_id")
    return wire


async def _receive_envelope(websocket: WebSocket) -> Envelope | None:
    event = await websocket.receive()
    if event["type"] == "websocket.disconnect":
        return None
    raw = event.get("text")
    if not isinstance(raw, str):
        raise _InvalidEnvelope
    return _parse_envelope(raw)


def create_app(
    web_dist: str | Path | None = None,
    *,
    missing_web_message: str = MISSING_WEB_BUILD_MESSAGE,
    routes: Mapping[MessageType, EnvelopeHandler] | None = None,
    run_loop: RunLoop | None = None,
    forward_unknown: EnvelopeForwarder | None = None,
    envelope_factory: EnvelopeFactory | None = None,
    vitals_snapshot_reader: VitalsSnapshotReader | None = None,
    thread_vitals_snapshot_reader: ThreadVitalsSnapshotReader | None = None,
    spend_table_snapshot_reader: SpendTableSnapshotReader | None = None,
    model_policy_reader: Callable[[ParameterSnapshot], str] | None = None,
    memory_graph_reader: MemoryGraphReader | None = None,
    scorer_console_reader: ScorerConsoleReader | None = None,
    scorer_config_writer: ScorerConfigWriter | None = None,
    scorer_simulator: ScorerSimulator | None = None,
    scorer_auditioner: ScorerAuditioner | None = None,
    scorer_retrainer: ScorerRetrainer | None = None,
    scorer_job_starter: Callable[[], Awaitable[RetrainJobView]] | None = None,
    scorer_job_reader: Callable[[str], Awaitable[RetrainJobView]] | None = None,
    scorer_proposal_activator: ScorerProposalActivator | None = None,
    context_window_reader: ContextWindowReader | None = None,
    overwhelm_reader: OverwhelmReader | None = None,
    recipe_graph_reader: RecipeGraphReader | None = None,
    tool_inventory_reader: ToolInventoryReader | None = None,
    before_static_mount: Callable[[FastAPI], None] | None = None,
    palace_name: str = "main",
    memory_enabled: bool = True,
) -> FastAPI:
    """Create the daemon with process-scoped H7 state and extensible routing."""
    app = FastAPI(title="OSIMOS", version=__version__)

    @app.get("/v1/capabilities")
    async def capabilities():
        return {"memory": memory_enabled}

    @app.exception_handler(SpineProblemError)
    async def palace_problem(_request: Request, exc: SpineProblemError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.problem.detail or exc.problem.title},
        )

    @app.exception_handler(SpineClientError)
    async def palace_failure(_request: Request, exc: SpineClientError) -> JSONResponse:
        if isinstance(exc, SpineOwnershipError):
            return JSONResponse(status_code=403, content={"detail": str(exc)})
        busy = isinstance(exc, SpineResponseError) and exc.status_code == 429
        return JSONResponse(
            status_code=429 if busy else 503,
            content={
                "detail": "The Palace is busy, retrying."
                if busy
                else "The Palace is unavailable. Try again."
            },
            headers={"Retry-After": exc.response.headers.get("Retry-After", "1")} if busy else None,
        )

    factory = envelope_factory or EnvelopeFactory(machine_id="harness-daemon")
    loop = run_loop or RunLoop(_UnavailableTurnRunner(), factory)

    async def require_selected_thread(connection: HTTPConnection) -> None:
        if connection.scope["type"] != "http":
            return
        thread_id = connection.path_params.get("thread_id")
        if not thread_id and "thread_id" in connection.query_params:
            fields = connection.scope["route"].dependant.query_params
            if any(field.alias == "thread_id" for field in fields):
                thread_id = connection.query_params["thread_id"]
        if thread_id:
            loop.require_available(thread_id)

    app.router.dependencies.append(Depends(require_selected_thread))

    @app.exception_handler(DamagedConversation)
    async def damaged_conversation(_request: Request, exc: DamagedConversation) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    app.router.add_event_handler("shutdown", loop.close)
    route_table: dict[MessageType, EnvelopeHandler] = {}
    if routes is not None:
        for message_type, handler in routes.items():
            if not isinstance(message_type, MessageType):
                raise TypeError("route keys must be MessageType values")
            route_table[message_type] = handler

    @app.middleware("http")
    async def rack_frame_policy(request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        if not response.headers.get("content-type", "").startswith("text/html"):
            return response
        is_rack_frame = (
            request.url.hostname == _RACK_FRAME_HOST
            and request.query_params.get("rack_module") in _RACK_MODULE_IDS
        )
        response.headers["Referrer-Policy"] = (
            "origin" if request.scope.get("private_origin") else "no-referrer"
        )
        if is_rack_frame:
            response.headers["Content-Security-Policy"] = _RACK_FRAME_CSP
        else:
            response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
            response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.get("/v1/rack/query", response_model=RackQueryResult)
    async def rack_query(
        resource: Literal[
            "vitals",
            "spend_table",
            "parameters",
            "memory_graph",
            "scorer_console",
            "context_window",
            "overwhelm",
            "recipe_graph",
            "tools",
            "palace",
        ],
        as_of: str | None = None,
        thread_id: str | None = None,
        thread_ids: str | None = None,
    ) -> RackQueryResult:
        """Keep Spine credentials behind the public rack query surface."""

        if resource == "palace":
            return RackQueryResult(status="live", as_of=None, data=palace_name)

        if resource == "tools":
            if as_of not in {None, "now"}:
                return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
            if thread_id is None or tool_inventory_reader is None:
                raise HTTPException(422, "Choose a thread to see its tools.")
            return RackQueryResult(status="live", as_of=None, data=tool_inventory_reader(thread_id))

        if resource == "spend_table":
            if as_of not in {None, "now"}:
                return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
            if spend_table_snapshot_reader is None:
                raise HTTPException(status_code=503, detail="Detailed spend needs a newer Palace.")
            try:
                scoped_threads = (
                    None
                    if thread_ids is None
                    else [UUID(value) for value in thread_ids.split(",") if value]
                )
                snapshot = await spend_table_snapshot_reader(scoped_threads)
            except SpineClientError:
                raise
            except ValueError:
                raise HTTPException(
                    status_code=503, detail="Detailed spend is unavailable. Try again."
                ) from None
            if snapshot is None:
                raise HTTPException(status_code=503, detail="Detailed spend needs a newer Palace.")
            return RackQueryResult(status="live", as_of=None, data=snapshot)
        if resource == "recipe_graph":
            if as_of not in {None, "now"}:
                return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
            if recipe_graph_reader is None:
                raise HTTPException(status_code=503, detail="The live recipe is unavailable.")
            try:
                snapshot = (
                    recipe_graph_reader(thread_id)
                    if thread_id is not None
                    else recipe_graph_reader()
                )
            except ValueError:
                raise HTTPException(
                    status_code=503,
                    detail="The live recipe is unavailable.",
                ) from None
            return RackQueryResult(status="live", as_of=None, data=snapshot)
        if resource == "context_window":
            if as_of not in {None, "now"}:
                return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
            if context_window_reader is None:
                raise HTTPException(status_code=503, detail="Context usage is unavailable.")
            return RackQueryResult(status="live", as_of=None, data=context_window_reader(thread_id))
        if resource == "overwhelm":
            if as_of not in {None, "now"}:
                return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
            if overwhelm_reader is None:
                raise HTTPException(status_code=503, detail="Context shares are unavailable.")
            return RackQueryResult(status="live", as_of=None, data=overwhelm_reader(thread_id))
        if resource == "parameters":
            if thread_id is None or not thread_id.strip():
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="CURRENT parameter queries require a thread_id.",
                )
            instant: datetime | None = None
            if as_of not in {None, "now"}:
                try:
                    instant = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
                except ValueError:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Parameter as_of must be an aware ISO-8601 timestamp.",
                    ) from None
                if instant.tzinfo is None or instant.utcoffset() is None:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="Parameter as_of must be an aware ISO-8601 timestamp.",
                    )
            try:
                snapshot = await loop.parameter_snapshot(thread_id, as_of=instant)
            except ModelCatalogUnavailable as exc:
                raise HTTPException(503, str(exc)) from exc
            except ParameterWriteViolation:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="The parameter registry is unavailable.",
                ) from None
            if model_policy_reader is not None:
                snapshot = snapshot.model_copy(
                    update={"policy_explanation": model_policy_reader(snapshot)}
                )
            return RackQueryResult(
                status="live",
                as_of=None,
                data=snapshot,
            )
        if resource in {"memory_graph", "scorer_console"}:
            if as_of not in {None, "now"}:
                return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
            reader = memory_graph_reader if resource == "memory_graph" else scorer_console_reader
            if reader is None:
                raise HTTPException(
                    status_code=503, detail="Memory instrumentation is unavailable."
                )
            try:
                snapshot = await reader(thread_id)
            except SpineClientError:
                raise
            except ValueError:
                raise HTTPException(
                    status_code=503, detail="Memory instrumentation is unavailable."
                ) from None
            return RackQueryResult(status="live", as_of=None, data=snapshot)
        if as_of not in {None, "now"}:
            return RackQueryResult(status="historical_unavailable", as_of=as_of, data=None)
        if vitals_snapshot_reader is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Palace Vitals are unavailable.",
            )
        try:
            if thread_id is not None:
                if thread_vitals_snapshot_reader is None:
                    raise HTTPException(status_code=503, detail="Thread Vitals are unavailable.")
                snapshot = await thread_vitals_snapshot_reader(UUID(thread_id))
            else:
                snapshot = await vitals_snapshot_reader()
        except SpineClientError as exc:
            if isinstance(exc, SpineOwnershipError) or (
                isinstance(exc, SpineResponseError) and exc.status_code == 429
            ):
                raise
            raise HTTPException(
                status_code=503,
                detail="Palace Vitals are unavailable.",
            ) from None
        return RackQueryResult(status="live", as_of=None, data=snapshot)

    @app.post("/v1/rack/scorers", response_model=ScorerConfigurationView)
    async def write_scorer(body: RackScorerForceRequest) -> ScorerConfigurationView:
        if scorer_config_writer is None:
            raise HTTPException(status_code=503, detail="Injection controls are unavailable.")
        try:
            return await scorer_config_writer(body)
        except SpineClientError:
            raise HTTPException(
                status_code=503, detail="Injection controls are unavailable."
            ) from None

    @app.post("/v1/rack/scorers/simulate", response_model=ScorerSimulationResponse)
    async def simulate_scorer(body: RackScorerSimulationRequest) -> ScorerSimulationResponse:
        if scorer_simulator is None:
            raise HTTPException(status_code=503, detail="Injection simulation is unavailable.")
        try:
            return await scorer_simulator(body)
        except SpineClientError:
            raise HTTPException(
                status_code=503, detail="Injection simulation is unavailable."
            ) from None

    @app.post("/v1/rack/scorers/audition", response_model=ScorerAuditionResponse)
    async def audition_scorer(body: RackScorerAuditionRequest) -> ScorerAuditionResponse:
        if scorer_auditioner is None:
            raise HTTPException(status_code=503, detail="Scorer audition is unavailable.")
        try:
            return await scorer_auditioner(body)
        except SpineClientError:
            raise HTTPException(status_code=503, detail="Scorer audition is unavailable.") from None

    @app.post("/v1/rack/scorers/retrain-jobs", status_code=202, response_model=RetrainJobView)
    async def start_retrain_job() -> RetrainJobView:
        if scorer_job_starter is None:
            raise HTTPException(status_code=503, detail="Scorer retraining is unavailable.")
        try:
            return await scorer_job_starter()
        except SpineOwnershipError:
            raise
        except SpineClientError:
            raise HTTPException(
                status_code=503, detail="Retraining could not be started."
            ) from None

    @app.get("/v1/rack/scorers/retrain-jobs/{job_id}", response_model=RetrainJobView)
    async def retrain_job(job_id: str) -> RetrainJobView:
        if scorer_job_reader is None:
            raise HTTPException(status_code=503, detail="Scorer retraining is unavailable.")
        try:
            return await scorer_job_reader(job_id)
        except SpineOwnershipError:
            raise
        except SpineClientError:
            raise HTTPException(status_code=503, detail="Retrain status is unavailable.") from None

    @app.post("/v1/rack/scorers/retrain", response_model=RetrainResponse)
    async def retrain_scorer() -> RetrainResponse:
        if scorer_retrainer is None:
            raise HTTPException(status_code=503, detail="Scorer retraining is unavailable.")
        try:
            return await scorer_retrainer()
        except SpineOwnershipError:
            raise
        except SpineClientError:
            raise HTTPException(
                status_code=503, detail="Scorer retraining is unavailable."
            ) from None

    @app.post("/v1/rack/scorers/{version}/activate", response_model=ScorerConfigurationView)
    async def activate_scorer(
        version: str, body: RackScorerActivateRequest
    ) -> ScorerConfigurationView:
        if scorer_proposal_activator is None:
            raise HTTPException(status_code=503, detail="Injection controls are unavailable.")
        try:
            return await scorer_proposal_activator(version, body)
        except SpineClientError:
            raise HTTPException(
                status_code=503, detail="Injection controls are unavailable."
            ) from None

    @app.post("/v1/rack/parameters", response_model=ParameterSnapshot)
    async def write_parameter(body: ParameterWriteRequest) -> ParameterSnapshot:
        try:
            return await loop.write_parameter(
                module_id=body.module_id,
                thread_id=body.thread_id,
                parameter_id=body.parameter_id,
                value=body.value,
            )
        except ParameterWriteViolation as exc:
            if exc.reason == "busy":
                code = status.HTTP_409_CONFLICT
            elif exc.reason == "invalid":
                code = status.HTTP_422_UNPROCESSABLE_CONTENT
            else:
                code = status.HTTP_403_FORBIDDEN
            raise HTTPException(
                status_code=code,
                detail=f"Parameter write refused: {exc.reason}.",
            ) from None

    @app.post("/v1/rack/attunement-picks", response_model=Envelope)
    async def journal_attunement_pick(body: AttunementPickRequest) -> Envelope:
        """Journal a random proximity-tie choice before the browser treats it as sticky."""

        if body.source_instance_id not in body.tied_source_instance_ids:
            raise HTTPException(
                status_code=422,
                detail="Tie winner is not one of the tied sources.",
            )
        if body.target.source_instance_id != body.source_instance_id:
            raise HTTPException(
                status_code=422,
                detail="Tie target does not match its source.",
            )
        event = factory.create(
            "rack.attunement.pick",
            body.model_dump(mode="json", exclude={"thread_id"}),
            thread_id=body.thread_id,
        )
        await loop.publish(body.thread_id, event)
        return event

    async def not_implemented(message: Envelope, send: EnvelopeSender) -> None:
        await loop.send_direct(
            send,
            factory.create(
                MessageType.ERROR,
                "not implemented",
                thread_id=message.thread_id,
            ),
        )

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        outbox: asyncio.Queue[Envelope] = asyncio.Queue(maxsize=_OUTBOX_BUFFER_SIZE)
        resync_required = asyncio.Event()
        connected = True

        async def send(message: Envelope) -> None:
            if not connected or resync_required.is_set():
                return
            validated = Envelope.model_validate(message.model_dump(mode="json"))
            try:
                outbox.put_nowait(validated)
            except asyncio.QueueFull:
                resync_required.set()

        async def write_outbox() -> None:
            while True:
                message = await outbox.get()
                try:
                    await websocket.send_json(_serialize_envelope(message))
                finally:
                    outbox.task_done()

        writer = asyncio.create_task(write_outbox())

        async def close_for_resync() -> None:
            await resync_required.wait()
            writer.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await writer
            if connected:
                with suppress(WebSocketDisconnect, RuntimeError):
                    await websocket.close(
                        code=status.WS_1013_TRY_AGAIN_LATER,
                        reason=_RESYNC_CLOSE_REASON,
                    )

        resync_closer = asyncio.create_task(close_for_resync())

        # INCIDENT F193: a routed request (the memory panel's Palace refresh after each
        # snapshot) runs in order on its own task; inline, a steering line sat unread behind
        # it until the socket dropped and was lost.
        routed: asyncio.Queue[tuple[EnvelopeHandler, Envelope] | None] = asyncio.Queue()

        async def run_routes() -> None:
            while (item := await routed.get()) is not None:
                handler, request = item
                try:
                    await handler(request, send)
                except Exception:
                    logger.exception("routed %s request failed", request.type)

        router = asyncio.create_task(run_routes())

        try:
            await loop.attach(send, on_overflow=resync_required.set)
            while True:
                try:
                    message = await _receive_envelope(websocket)
                except _InvalidEnvelope:
                    await websocket.close(
                        code=status.WS_1008_POLICY_VIOLATION,
                        reason="invalid C.7 envelope",
                    )
                    return
                if message is None:
                    return
                if not isinstance(message.type, MessageType) or message.type in _RESERVED_TYPES:
                    if forward_unknown is not None:
                        await forward_unknown(message)
                    continue

                if message.thread_id:
                    try:
                        loop.require_available(message.thread_id)
                    except DamagedConversation as exc:
                        await send(
                            factory.create(
                                MessageType.ERROR,
                                {"code": "damaged_conversation", "message": str(exc)},
                                thread_id=message.thread_id,
                            )
                        )
                        continue
                custom_route = route_table.get(message.type)
                if custom_route is not None:
                    routed.put_nowait((custom_route, message))
                    continue

                if message.type is MessageType.PROMPT_SUBMIT:
                    assert isinstance(message.payload, PromptSubmitPayload)
                    assert message.thread_id is not None
                    try:
                        await loop.submit(
                            thread_id=message.thread_id,
                            prompt_id=message.id,
                            prompt=message.payload.prompt,
                            image=message.payload.image,
                            symphony=message.payload.symphony,
                            symphony_intervention=message.payload.symphony_intervention,
                            proposed_response=message.payload.proposed_response,
                            sink=send,
                        )
                    except ModelCatalogUnavailable as exc:
                        await loop.send_direct(
                            send,
                            factory.create(
                                MessageType.ERROR,
                                {"code": "model_unavailable", "message": str(exc)},
                                thread_id=message.thread_id,
                            ),
                        )
                    except (ThreadWorkspaceMoved, PromptIdConflict) as exc:
                        code = (
                            "workspace_moved"
                            if isinstance(exc, ThreadWorkspaceMoved)
                            else "invalid_prompt_id"
                        )
                        await loop.send_direct(
                            send,
                            factory.create(
                                MessageType.ERROR,
                                {"code": code, "message": str(exc)},
                                thread_id=message.thread_id,
                            ),
                        )
                elif message.type is MessageType.RUN_CANCEL:
                    assert isinstance(message.payload, RunCancelPayload)
                    await loop.cancel(
                        thread_id=(
                            message.thread_id
                            if message.thread_id is not None and message.thread_id.strip()
                            else None
                        ),
                        run_id=message.payload.run_id,
                        sink=send,
                    )
                elif message.type is MessageType.GATE_COMMIT:
                    assert isinstance(message.payload, GateCommitPayload)
                    assert message.thread_id is not None
                    await loop.commit_gate(
                        thread_id=message.thread_id,
                        decision=message.payload,
                        sink=send,
                    )
                elif message.type is MessageType.THREAD_SNAPSHOT and isinstance(
                    message.payload, ThreadSnapshotRequestPayload
                ):
                    assert message.thread_id is not None
                    try:
                        await loop.request_snapshot(
                            message.thread_id,
                            send,
                            project_key=message.payload.project_key,
                            workspace_root=message.payload.workspace_root,
                            project_label=message.payload.project_label,
                            request_id=message.id,
                        )
                    except ProjectBindingConflict as exc:
                        existing = (
                            f"project {exc.existing}"
                            if exc.existing is not None
                            else "unscoped history"
                        )
                        await loop.send_direct(
                            send,
                            factory.create(
                                MessageType.ERROR,
                                {
                                    "code": "project_context_conflict",
                                    "message": (
                                        f"This thread already belongs to {existing}. "
                                        f"Start a new thread in project {exc.requested}."
                                    ),
                                },
                                thread_id=message.thread_id,
                            ),
                        )
                        await loop.request_snapshot(
                            message.thread_id,
                            send,
                            request_id=message.id,
                        )
                    except (OSError, ValueError) as exc:
                        await loop.send_direct(
                            send,
                            factory.create(
                                MessageType.ERROR,
                                {
                                    "code": "invalid_workspace",
                                    "message": str(exc),
                                },
                                thread_id=message.thread_id,
                            ),
                        )
                        await loop.request_snapshot(
                            message.thread_id,
                            send,
                            request_id=message.id,
                        )
                else:
                    await not_implemented(message, send)
        except asyncio.CancelledError:
            if websocket.scope.get("private_origin"):
                router.cancel()
            raise
        except WebSocketDisconnect:
            return
        finally:
            connected = False
            await loop.detach(send)
            writer.cancel()
            resync_closer.cancel()
            with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await writer
            # A request already read still finishes, as it did inline.
            routed.put_nowait(None)
            with suppress(asyncio.CancelledError):
                await router
            with suppress(asyncio.CancelledError, WebSocketDisconnect, RuntimeError):
                await resync_closer

    @app.websocket("/{path:path}")
    async def reject_unknown_websocket(websocket: WebSocket, path: str) -> None:
        await websocket.accept()
        await websocket.close(
            code=status.WS_1008_POLICY_VIOLATION,
            reason="unknown WebSocket route",
        )

    if before_static_mount is not None:
        before_static_mount(app)

    static_root = Path(web_dist) if web_dist is not None else DEFAULT_WEB_DIST
    if (static_root / "index.html").is_file():
        from fastapi.responses import HTMLResponse

        index = (static_root / "index.html").read_text()
        if not memory_enabled:
            index = index.replace("<html", '<html data-memory="off"', 1)

        @app.get("/", response_class=HTMLResponse)
        @app.get("/index.html", response_class=HTMLResponse)
        async def app_index(request: Request):
            html = (
                index.replace("<html", '<html data-private-phone="on"', 1)
                if request.scope.get("private_origin")
                else index
            )
            return HTMLResponse(html, headers={"Cache-Control": "no-store"})

        app.mount("/", StaticFiles(directory=static_root, html=True), name="web")
    else:

        @app.get("/", response_class=PlainTextResponse)
        async def missing_web_build() -> PlainTextResponse:
            return PlainTextResponse(
                missing_web_message,
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

    return app


def create_dev_app(
    web_dist: str | Path | None = None,
    *,
    missing_web_message: str = MISSING_WEB_BUILD_MESSAGE,
    settings: HarnessSettings | None = None,
    agent: HarnessAgent | None = None,
    spine: SpineClient | None = None,
    transcript_journal: TranscriptJournal | None = None,
    model_resolver_override: ThreadModelResolver | None = None,
    seed_discovery_root: str | Path | None = None,
    symphony_experience: SymphonyExperience | None = None,
) -> FastAPI:
    """Compose the real H3 agent loop with trusted local M1 run context."""

    configured = settings or HarnessSettings()
    home = (configured.osimos_home or osimos_home()).expanduser().resolve()
    check_profile_package(home)
    token = configured.spine_token
    if (
        spine is None
        and configured.osimos_palace_mode != "standalone"
        and (token or "osimos_palace_mode" in configured.model_fields_set)
    ):
        require_memory_package()
        if not token:
            raise ValueError("SPINE_TOKEN is required for this Palace.")
        spine = SpineClient(
            configured.spine_url, token.get_secret_value(), principal_id=configured.principal_id
        )
        spine.prompt_home = home
    memory = spine is not None
    if not memory:
        configured.osimos_palace_mode = "standalone"
    completion_router = CompletionRouter(configured)
    t3 = T3Server(home)
    completion_router.subscription_server = t3
    role_policy_path = home / "model-policies.json"
    model_pin_path = home / "model-pins.json"
    local_model_path = home / "local-model.json"
    if local_model_path.exists():
        local_settings = LocalModelSettings.model_validate_json(local_model_path.read_text())
        configured.local_model_url = local_settings.url
        configured.local_model = local_settings.model
        configured.local_when_offline = local_settings.when_offline

    def model_pins() -> list[str]:
        return json.loads(model_pin_path.read_text()) if model_pin_path.exists() else []

    toolset_path = home / "toolset.json"
    toolset_selection = (
        ToolsetSelection.model_validate_json(toolset_path.read_text())
        if toolset_path.exists()
        else ToolsetSelection(toolset=configured.toolset)
    )
    role_policies = {
        "chat": configured.effective_model_policy_chat,
        "subagent": configured.model_policy_subagent or configured.effective_model_policy_chat,
        "judge": configured.model_policy_judge or configured.effective_model_policy_chat,
    }
    policy_errors: dict[str, str] = {}
    saved_policies = {}
    if role_policy_path.exists():
        saved_policies = json.loads(role_policy_path.read_text())
        for role in role_policies:
            if role in saved_policies:
                parsed = parse_model_policy(saved_policies[role])
                if parsed.kind == "pinned":
                    try:
                        completion_router.model_for(str(parsed.value))
                    except ModelConfigurationError as exc:
                        policy_errors[role] = (
                            f"Saved {role} policy is unavailable: {exc}. "
                            f"Using {role_policies[role]}."
                        )
                        continue
                role_policies[role] = saved_policies[role]
    inherited_roles = {
        role
        for role in ("subagent", "judge")
        if role not in saved_policies and getattr(configured, f"model_policy_{role}") is None
    }
    for role in inherited_roles:
        role_policies[role] = role_policies["chat"]
    for role, policy in role_policies.items():
        setattr(configured, f"model_policy_{role}", policy)
    discovery_root = Path.cwd() if seed_discovery_root is None else Path(seed_discovery_root)
    principal_id = _required_identity(configured.principal_id, "PRINCIPAL_ID")
    if principal_id.startswith(VERIFICATION_PREFIXES) and home in {
        (Path.home() / name).resolve() for name in (".osimos", ".nocturne")
    }:
        raise ValueError("Verification requires OSIMOS_HOME to name a disposable folder.")
    machine_id = _required_identity(configured.machine_id, "MACHINE_ID")
    agent_id = _required_identity(configured.agent_id, "AGENT_ID")
    owned_spine = spine
    owned_agent = agent or HarnessAgent(
        configured,
        router=completion_router,
    )
    factory = EnvelopeFactory(machine_id=machine_id, agent_id=agent_id)
    owned_symphony_experience = symphony_experience or SymphonyExperience(id_factory=factory.new_id)
    model_resolver = model_resolver_override or ModelPolicyResolver(
        policy=configured.effective_model_policy_chat,
        choices=configured.model_choices,
        static_model=configured.chat_model,
        static_context_tokens=configured.model_context_tokens,
        catalog=completion_router.catalog,
        burn=lambda: measured_token_burn(owned_spine),
    )

    def explain_model_policy(snapshot: ParameterSnapshot) -> str:
        if not isinstance(model_resolver, ModelPolicyResolver):
            return "Model selected by the configured resolver."
        if snapshot.resolved_model.startswith("local:"):
            return "Local model running on this machine."
        return model_resolver.explain(
            snapshot.thread_id,
            snapshot.resolved_model,
            explicitly_selected=any(
                change.parameter_id == "model.slug" for change in snapshot.changes
            ),
        )

    journal = transcript_journal or TranscriptJournal(home / "transcripts")
    workflow_definitions = {}
    workspace_toolsets: dict[str, LazyStandardToolset] = {}

    def workspace_toolset_for(thread_id: str) -> LazyStandardToolset:
        existing = workspace_toolsets.get(thread_id)
        workspace = loop.thread_workspace(thread_id)
        if existing is not None and (
            workspace is None or existing.location().workspace_root == Path(workspace[0])
        ):
            return existing
        if existing is not None:
            # F135 (M3EX-14): a re-found folder gets fresh feet.
            asyncio.get_running_loop().create_task(existing.close())
        root, cwd = (
            (discovery_root, discovery_root)
            if workspace is None
            else (Path(workspace[0]), Path(workspace[1]))
        )

        def record_move(location: Path) -> None:
            if loop.thread_workspace(thread_id) is not None:
                loop.record_thread_location(thread_id, str(location))
                asyncio.create_task(loop.publish_thread_snapshot(thread_id))

        toolset = LazyStandardToolset(
            home=home,
            cwd=cwd,
            workspace_root=root,
            agent_id=agent_id,
            machine_id=machine_id,
            fence_reads=configured.toolset_fence_reads,
            on_move=record_move,
        )
        toolset.set_browser_consent_check(browser_consent_was_journaled)
        toolset.crossings.journaled = lambda: journaled_crossings(thread_id)
        workspace_toolsets[thread_id] = toolset
        return toolset

    def context_factory(thread_id: str) -> MemoryToolContext:
        try:
            parsed_thread_id = UUID(thread_id)
        except ValueError as exc:
            raise ValueError("agent thread_id must be a UUID") from exc
        project_key = loop.project_key(thread_id)
        workspace = loop.thread_workspace(thread_id)
        if workspace is not None and not Path(workspace[0]).is_dir():
            # F135 (M3EX-14): a vanished folder keeps its memories; tools wait for its answer.
            return MemoryToolContext(
                spine=owned_spine,
                principal_id=principal_id,
                machine_id=machine_id,
                agent_id=agent_id,
                thread_id=parsed_thread_id,
                project_key=project_key,
                toolset_enabled=False,
                memory_enabled=memory,
                outbox=outbox,
            )
        workspace_toolset = workspace_toolset_for(thread_id)
        location = workspace_toolset.location()
        workflow = workflow_definitions.get(thread_id)
        return MemoryToolContext(
            spine=owned_spine,
            principal_id=principal_id,
            machine_id=machine_id,
            agent_id=agent_id,
            thread_id=parsed_thread_id,
            project_key=project_key,
            origin_path=workspace_location_path(workspace_toolset.location()),
            toolset=workspace_toolset,
            toolset_enabled=(
                workflow.tools != "none" if workflow else toolset_selection.toolset != "none"
            ),
            memory_enabled=memory and (not workflow or workflow.memory_scope != "none"),
            skill_directories=discover_skill_libraries(location.workspace_root, location.cwd),
            bundle_tools=tuple(
                (tool.name, tool.summary)
                for tool in (workflow.bundle.tools if workflow and workflow.bundle else ())
            ),
            outbox=outbox,
        )

    memory_contexts = ThreadMemoryContextRegistry()
    context_windows = ContextWindowTracker()
    overwhelm = OverwhelmTracker(owned_agent.return_share_bounds, home / "overwhelm-cuts.jsonl")
    receipt_change = asyncio.Event()
    receipt_revision = 0

    def receipt_changed() -> None:
        nonlocal receipt_change, receipt_revision
        receipt_revision += 1
        receipt_change.set()
        receipt_change = asyncio.Event()

    if hasattr(owned_spine, "on_spend_receipt"):
        owned_spine.on_spend_receipt = receipt_changed
    receipt_queue = SpendReceiptQueue(home / "receipt-queue", on_enqueue=receipt_changed)
    local_copy = PalaceMirror(home / "local-copy.sqlite3")
    outbox = MemoryOutbox(home / "memory-outbox", ids=factory) if memory else None
    spend_walls = SpendWalls(
        home / "spend-walls.json",
        owned_spine,
        owned_spine.spend_table if hasattr(owned_spine, "spend_table") else None,
    )
    resource_watch = ResourceWatch(home)

    async def enrich_memory_panel(
        thread_id: str,
        items: list[MemoryPanelItem],
    ) -> list[MemoryPanelItem]:
        context = context_factory(thread_id)
        ids = [item.memory.memory_id for item in items]
        revisions = {}
        scores = {}
        try:
            graph = await owned_spine.memory_graph(
                MemoryGraphQuery(principal_id=principal_id, memory_ids=ids)
            )
            revisions = {
                str(node["memory"]["memory_id"]): node["revisions"] for node in graph.nodes
            }
        except SpineClientError:
            pass  # The card keeps its authoritative body when history is unavailable.
        try:
            scores = await owned_spine.memory_scores(
                InjectPrepareRequest(
                    thread_id=UUID(thread_id),
                    agent_id=agent_id,
                    machine_id=machine_id,
                    principal_id=principal_id,
                    project_key=context.project_key,
                    location_path=context.origin_path,
                    current_location=(
                        None if context.toolset is None else str(context.toolset.location().cwd)
                    ),
                    prompt=loop.latest_prompt(thread_id) or context.project_key or "",
                    model_context_tokens=await loop.model_context(thread_id),
                ),
                ids,
            )
        except (SpineClientError, ModelCatalogUnavailable):
            pass  # Display an unavailable score rather than inventing one.
        return [
            item.model_copy(
                update={
                    "score": scores.get(str(item.memory.memory_id)),
                    "revisions": revisions.get(str(item.memory.memory_id), []),
                }
            )
            for item in items
        ]

    panel = MemoryPanelController(
        owned_spine,
        memory_contexts,
        factory,
        principal_id=principal_id,
        machine_id=machine_id,
        enrich=enrich_memory_panel,
        outbox=outbox,
    )

    async def publish_ambient_memory_panel(thread_id: str) -> None:
        await panel.publish_ambient(
            thread_id,
            lambda envelope: loop.publish(thread_id, envelope),
        )

    async def delete_memory_from_gate(thread_id: str, memory_id: UUID) -> None:
        await panel.delete_from_gate(
            thread_id,
            memory_id,
            lambda envelope: loop.publish(thread_id, envelope),
        )

    extraction = ExtractionService(
        journal=journal,
        agent=owned_agent,
        spine=owned_spine,
        principal_id=principal_id,
        machine_id=machine_id,
        outbox=outbox,
    )
    runner = MemoryGateTurnRunner(
        SubscriptionTurns(
            PydanticAITurnRunner(
                owned_agent,
                context_factory,
                spend_walls if memory else None,
                journal=journal,
                receipt_queue=receipt_queue,
                context_windows=context_windows,
                extraction=extraction if memory else None,
                overwhelm=overwhelm,
            ),
            t3,
            journal,
        ),
        owned_spine,
        context_factory,
        model_context_tokens=configured.model_context_tokens,
        contexts=memory_contexts,
        on_context_changed=publish_ambient_memory_panel,
        delete_memory=delete_memory_from_gate,
        mirror=local_copy,
        outbox=outbox,
    )

    def journaled_crossings(thread_id: str) -> set[str]:
        """F198: Allow for this thread holds for the thread across restarts."""
        try:
            return {
                Crossings.entry(str(event.get("wall")), Path(target) if target else None)
                for message in journal.read_messages(thread_id)
                if message.get("role") == "assistant"
                for event in message.get("events") or ()
                if isinstance(event, dict)
                and event.get("event_kind") == "boundary_card"
                and event.get("decision") == "allowed_thread"
                for target in (event.get("targets") or [None])
            }
        except TranscriptJournalUnavailable:
            return set()

    def browser_consent_was_journaled(thread_id: str) -> bool:
        try:
            return any(
                message.get("role") == "user"
                and message.get("state") == StopReason.END_TURN.value
                and isinstance(message.get("content"), str)
                and browser_open_web_command(message["content"])
                for message in journal.read_messages(thread_id)
            )
        except TranscriptJournalUnavailable:
            return False

    transcript_sync = TranscriptSyncEngine(
        journal,
        owned_spine,
        principal_id,
        enabled=configured.osimos_transcript_backup,
    )

    async def read_vitals_snapshot() -> VitalsSnapshot:
        snapshot = await owned_spine.vitals_snapshot()
        return snapshot.model_copy(
            update={
                "accounting": _vitals_accounting(receipt_queue),
                "resources": resource_watch.snapshot(snapshot.resources.database_bytes),
            }
        )

    async def read_thread_vitals_snapshot(thread_id: UUID) -> VitalsSnapshot:
        snapshot = await owned_spine.thread_vitals_snapshot(thread_id)
        return snapshot.model_copy(
            update={
                "accounting": _vitals_accounting(receipt_queue),
                "resources": resource_watch.snapshot(snapshot.resources.database_bytes),
            }
        )

    async def read_spend_table_snapshot(
        thread_ids: list[UUID] | None,
    ) -> SpendTableSnapshot | None:
        snapshot = await owned_spine.spend_table(thread_ids)
        catalog = completion_router.catalog
        if snapshot is None or not snapshot.messages or catalog is None:
            return snapshot
        try:
            listing = (await catalog.load()).listing
        except ModelCatalogUnavailable:
            return snapshot  # FL-161: the saving stays unpriced, never guessed.
        return snapshot.model_copy(update={"messages": cache_savings(snapshot.messages, listing)})

    async def read_memory_graph(thread_id: str | None) -> MemoryGraphSnapshot:
        memory_ids = None
        if thread_id is not None:
            snapshot = memory_contexts.snapshot(thread_id)
            memory_ids = [] if snapshot is None else sorted(snapshot.member_ids, key=str)
        return await owned_spine.memory_graph(
            MemoryGraphQuery(principal_id=principal_id, memory_ids=memory_ids)
        )

    async def read_scorer_console(thread_id: str | None) -> ScorerConsoleSnapshot:
        return await owned_spine.scorer_console(
            ScorerConsoleQuery(
                principal_id=principal_id,
                thread_id=None if thread_id is None else UUID(thread_id),
            )
        )

    async def simulate_scorer(body: RackScorerSimulationRequest) -> ScorerSimulationResponse:
        return await owned_spine.simulate_scorer(
            ScorerSimulationRequest(
                principal_id=principal_id,
                **body.model_dump(),
            )
        )

    async def force_scorer(body: RackScorerForceRequest) -> ScorerConfigurationView:
        return await owned_spine.create_scorer_config(
            CreateScorerConfigRequest(
                **body.model_dump(),
                actor_class="human",
                machine_id=machine_id,
            )
        )

    async def audition_scorer(body: RackScorerAuditionRequest) -> ScorerAuditionResponse:
        return await owned_spine.audition_scorer(
            ScorerAuditionRequest(
                principal_id=principal_id,
                **body.model_dump(),
            )
        )

    async def retrain_scorer() -> RetrainResponse:
        return await owned_spine.retrain()

    async def start_retrain_job() -> RetrainJobView:
        return await owned_spine.start_retrain_job()

    async def read_retrain_job(job_id: str) -> RetrainJobView:
        return await owned_spine.retrain_job(job_id)

    async def activate_scorer(
        version: str, body: RackScorerActivateRequest
    ) -> ScorerConfigurationView:
        return await owned_spine.activate_scorer_config(
            version,
            ActivateScorerConfigRequest(
                event_uid=body.event_uid,
                actor_class="human",
                machine_id=machine_id,
            ),
        )

    loop = RunLoop(
        WorkflowTurnRunner(runner, workflow_definitions),
        factory,
        model_resolver=WorkflowModelResolver(
            model_resolver,
            workflow_definitions,
            configured,
            completion_router.catalog,
            burn=lambda: measured_token_burn(owned_spine),
        ),
        transcript_journal=journal,
        offline_resolution=completion_router.offline_resolution,
        symphony_experience=owned_symphony_experience,
        spend_walls=spend_walls,
        checkpoints=WorkspaceCheckpoints(
            home / "checkpoints",
            configured.checkpoint_max_bytes,
            configured.checkpoint_timeout_seconds,
            max_files=configured.checkpoint_max_files,
        ),
    )

    async def palace_busy(state: str) -> None:
        message = {
            "retrying": "The Palace is busy, retrying.",
            "ready": "The Palace is ready.",
            "failed": "The Palace is still busy. Try again shortly.",
        }[state]
        for thread_id in loop.thread_models():
            await loop.publish(
                thread_id,
                factory.create(
                    MessageType.ERROR,
                    {"code": f"palace_{state}", "message": message},
                    thread_id=thread_id,
                ),
            )

    if hasattr(owned_spine, "on_busy"):
        owned_spine.on_busy = palace_busy

    execution = SymphonyExecution(
        settings=configured,
        home=home,
        context_factory=context_factory,
        model_context=loop.model_context,
    )
    worktree_removals: set[asyncio.Task] = set()

    async def remove_finished_worktrees(symphony_id: str | None = None) -> None:
        while symphony_id in execution.live:  # its workers stop after the completed update
            await asyncio.sleep(0.5)
        completed = sorted(
            (
                event
                for event in loop.symphony_stack_events()
                if event.get("state") in {"completed", "blocked"}
            ),
            key=lambda event: str(event.get("completed_at")),
        )
        await asyncio.to_thread(
            remove_kept_worktrees,
            home,
            [str(event["symphony_id"]) for event in completed],
            configured.symphony_worktrees_kept,
        )

    async def publish_symphony_state(thread_id: str, event: Mapping[str, object]) -> None:
        await loop.publish_symphony_state(thread_id, event)
        if event.get("state") in {"completed", "blocked"}:
            task = asyncio.create_task(remove_finished_worktrees(str(event["symphony_id"])))
            worktree_removals.add(task)
            task.add_done_callback(worktree_removals.discard)

    owned_symphony_experience.bind(execution, publish_symphony_state)

    async def restore_symphonies() -> None:
        await owned_symphony_experience.restore(loop.symphony_stack_events())
        await remove_finished_worktrees()

    idle_extraction = ExtractionIdleScheduler(extraction, journal)

    job_scheduler = JobScheduler(
        journal=journal,
        spine=owned_spine,
        settings=configured,
        loop=loop,
        definitions=workflow_definitions,
        toolset_for=workspace_toolset_for,
    )

    front = FrontServer(home, loop, journal, discovery_root)

    def configure_extraction_routes(app: FastAPI) -> None:
        app.state.t3_front = front
        if memory:
            job_scheduler.mount(app)

        def frame_parent(request):
            port = request.scope["server"][1]
            page = request.headers.get("origin")
            if page not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
                raise HTTPException(403, "Open Osimos on this machine to use T3.")
            return page

        @app.post("/v1/t3/front/frame")
        async def open_front_frame(
            request: Request,
            thread: UUID | None = None,
            paired: bool = False,
            picked: bool = False,
            generation: str | None = None,
        ):
            private = request.scope.get("private_origin")
            page = private or frame_parent(request)
            if private and request.headers.get("origin") != private:
                raise HTTPException(403)
            try:
                return await front.frame(
                    page,
                    str(thread) if thread else None,
                    paired,
                    picked,
                    generation,
                    private=bool(private),
                )
            except T3Error as exc:
                raise HTTPException(409, str(exc)) from None

        @app.get("/v1/t3/front/frame")
        async def front_frame_state():
            return {"running": front.running, "prompt": front.last_prompt}

        @app.post("/v1/t3/front/state")
        async def scoped_front_state(request: Request, thread: UUID):
            frame_parent(request)
            return {
                **await front_frame_state(),
                "snapshot": await loop.thread_snapshot(str(thread)),
            }

        @app.post("/v1/t3/front/voice")
        async def send_front_voice(request: Request, voice: T3VoicePrompt):
            frame_parent(request)
            try:
                await front.dictate(str(voice.thread), str(voice.message_id), voice.text)
            except T3Error as exc:
                raise HTTPException(409, str(exc)) from None
            return {"accepted": True}

        @app.post("/v1/t3/front/open")
        async def open_front_window(request: Request):
            import webbrowser

            if (
                request.client is None
                or request.client.host not in {"127.0.0.1", "::1"}
                or request.headers.get("origin")
                or request.headers.get("x-osimos-window") != machine_id
            ):
                # WALL owner files / SD-114: only the local home's launcher opens its browser.
                raise HTTPException(403, "Open the T3 window from this Osimos home.")
            try:
                url = await front.browser_url()
                opened = await asyncio.to_thread(webbrowser.open_new, url)
            except T3Error as exc:
                raise HTTPException(503, str(exc)) from None
            if not opened:
                raise HTTPException(503, "The T3 window could not be opened.")
            return {"opened": True}

        @app.post("/v1/threads/{thread_id}/rewind")
        async def rewind_thread(thread_id: UUID, request: RewindRequest):
            try:
                result = await loop.rewind(str(thread_id), request.prompt_id, request.scope)
                if request.scope in {"conversation", "both"}:
                    toolset = workspace_toolsets.pop(str(thread_id), None)
                    if toolset is not None:
                        await toolset.close()
                return result
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

        @app.get("/v1/toolset", response_model=ToolsetSelection)
        async def read_toolset():
            return toolset_selection

        @app.put("/v1/toolset", response_model=ToolsetSelection)
        async def select_toolset(selection: ToolsetSelection):
            nonlocal toolset_selection
            home.mkdir(parents=True, exist_ok=True)
            temporary = toolset_path.with_suffix(".tmp")
            temporary.write_text(selection.model_dump_json() + "\n")
            temporary.replace(toolset_path)
            toolset_selection = selection
            return selection

        @app.get("/v1/spend-walls", response_model=SpendLimits)
        async def read_spend_walls():
            return spend_walls.limits

        @app.get("/v1/spend/changes")
        async def spend_changes():
            async def revisions():
                while True:
                    changed = receipt_change
                    yield f"data: {receipt_revision}\n\n"
                    await changed.wait()

            return StreamingResponse(revisions(), media_type="text/event-stream")

        @app.post("/v1/spend/invoices")
        async def record_invoice(invoice: InfrastructureInvoice):
            try:
                return await owned_spine.record_invoice(invoice)
            except SpineResponseError as error:
                if error.status_code == 409:
                    raise HTTPException(
                        409, "This invoice ID already has a different amount or date."
                    ) from error
                raise

        @app.post("/v1/spend/reconciliation")
        async def reconcile_spend():
            try:
                return await owned_spine.reconcile_spend()
            except SpineResponseError as error:
                if error.status_code == 404:
                    raise HTTPException(503, "Checking the bill needs a newer Palace.") from error
                raise

        @app.put("/v1/spend-walls", response_model=SpendLimits)
        async def update_spend_walls(limits: SpendLimits):
            await spend_walls.configure(limits)
            return spend_walls.limits

        @app.get("/v1/identity")
        async def identity():
            return {
                **(
                    {"chat_key_file": str(home / "env")}
                    if configured.osimos_palace_mode == "remote"
                    and not any(
                        (
                            configured.openrouter_api_key,
                            configured.openai_api_key,
                            configured.anthropic_api_key,
                            configured.local_model,
                        )
                    )
                    else {}
                ),
                "principal_id": principal_id,
                "machine_id": machine_id,
                "home": str(home),
                "palace_name": configured.osimos_palace_name,
                "pid": os.getpid(),  # M3HW / FL-166: doctor reads this daemon's memory
            }

        def prompt_proxy_error(exc: SpineClientError, fallback: str) -> HTTPException:
            if isinstance(exc, SpineProblemError):
                return HTTPException(exc.status_code, exc.problem.detail or exc.problem.title)
            if isinstance(exc, SpineResponseError) and exc.status_code in {403, 404, 422}:
                # FastAPI request validation can return a list of field errors in detail.
                try:
                    body = exc.response.json()
                except ValueError:
                    body = None
                detail = body.get("detail") if isinstance(body, dict) else None
                return HTTPException(exc.status_code, detail or exc.response.reason_phrase)
            return HTTPException(502, fallback)

        @app.get("/v1/agent-prompts/{side}")
        async def list_prompts(side: Literal["harness", "memory"]):
            if side == "harness":
                edits = HomePrompts(home).read()
                return [
                    p.describe(edits)
                    for p in PROMPTS.values()
                    if memory or p.id not in MEMORY_PROMPT_IDS
                ]
            if not memory:
                raise HTTPException(404, "Memory is not connected.")
            try:
                return await owned_spine.agent_prompts(principal_id)
            except SpineClientError as exc:
                raise prompt_proxy_error(
                    exc, "Memory prompts are unavailable from this Palace."
                ) from exc

        @app.put("/v1/agent-prompts/{side}/{prompt_id}")
        async def save_prompt(side: Literal["harness", "memory"], prompt_id: str, body: PromptEdit):
            if side == "memory":
                if not memory:
                    raise HTTPException(404, "Memory is not connected.")
                try:
                    return await owned_spine.save_agent_prompt(principal_id, prompt_id, body)
                except SpineClientError as exc:
                    raise prompt_proxy_error(exc, "Memory could not save this prompt.") from exc
            if prompt_id not in PROMPTS or not memory and prompt_id in MEMORY_PROMPT_IDS:
                raise HTTPException(404, "Unknown Harness prompt.")
            prompt = PROMPTS[prompt_id]
            try:
                edits = HomePrompts(home).save(prompt, body.text, body.base_hash)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            return prompt.describe(edits)

        @app.get("/v1/model-policies")
        async def agent_model_policies():
            policies = dict(role_policies)
            if not memory:
                return {"policies": policies, "policy_errors": policy_errors}
            curator_error = None
            try:
                policies["curator"] = await owned_spine.curator_model_policy(principal_id)
            except SpineClientError:
                curator_error = "Curator settings are unavailable from this Palace."
            errors = dict(policy_errors)
            try:
                policies["extractor"] = await owned_spine.extractor_model_policy(principal_id)
            except SpineClientError:
                errors["extractor"] = "Extractor settings are unavailable from this Palace."
            return {
                "policies": policies,
                "curator_error": curator_error,
                "policy_errors": errors,
            }

        @app.put("/v1/model-policies/{role}")
        async def update_agent_model_policy(
            role: Literal["chat", "subagent", "judge", "curator", "extractor"],
            body: AgentPolicyUpdate,
        ):
            if not memory and role in {"curator", "extractor"}:
                raise HTTPException(404, "Memory is not connected.")
            try:
                parsed = parse_model_policy(body.policy)
                if str(parsed.value).startswith("subscription:"):
                    raise ValueError("Subscription choices belong to one conversation.")
                if parsed.kind == "pinned" and configured.model_choices.excluded(
                    configured.model_choices.bans(), str(parsed.value)
                ):
                    raise ValueError("This model is banned. Lift its ban in model settings.")
                if role not in {"curator", "extractor"} and parsed.kind == "pinned":
                    completion_router.model_for(str(parsed.value))
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if role in {"curator", "extractor"}:
                try:
                    save = (
                        owned_spine.curator_model_policy
                        if role == "curator"
                        else owned_spine.extractor_model_policy
                    )
                    await save(principal_id, body.policy)
                except SpineClientError as exc:
                    raise HTTPException(
                        502, f"The Palace could not save the {role} policy."
                    ) from exc
                return await agent_model_policies()
            updated = {**saved_policies, role: body.policy}
            home.mkdir(parents=True, exist_ok=True)
            temporary = role_policy_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(updated, indent=2) + "\n")
            temporary.replace(role_policy_path)
            saved_policies.update(updated)
            role_policies[role] = body.policy
            inherited_roles.discard(role)
            if role == "chat":
                for inherited in inherited_roles:
                    role_policies[inherited] = body.policy
                    setattr(configured, f"model_policy_{inherited}", body.policy)
            policy_errors.pop(role, None)
            setattr(configured, f"model_policy_{role}", body.policy)
            if role == "chat" and isinstance(model_resolver, ModelPolicyResolver):
                model_resolver.set_policy(body.policy)
            return {"policies": role_policies}

        @app.get("/v1/subscription-sources")
        async def subscription_sources():
            try:
                return {"sources": await sources(t3)}
            except T3Error as exc:
                raise HTTPException(503, str(exc)) from None

        @app.get("/v1/models")
        async def model_browser(thread_id: str | None = None, subscriptions: bool = False):
            """FL-202: the token source's models, the owner's pins, the four policies now."""
            catalog = completion_router.catalog
            active_policy = (
                model_resolver.active_policy
                if isinstance(model_resolver, ModelPolicyResolver)
                else role_policies["chat"]
            )
            current = None
            if thread_id is not None:
                try:
                    snapshot = await loop.parameter_snapshot(thread_id)
                    current = {
                        "model": snapshot.resolved_model,
                        "effort": snapshot.values.get("model.effort"),
                        # FL-206: the strategy that chose it, named beside the model.
                        "policy": loop.thread_models().get(thread_id, {}).get("policy"),
                    }
                except (ParameterWriteViolation, ModelCatalogUnavailable):
                    pass
            # A source with no list (e.g. a direct Anthropic key) is a state, not a failure.
            browser: dict[str, object] = {
                "models": [],
                "configurations": [],
                "unavailable": "This model source publishes no model list.",
            }
            if catalog is not None:
                try:
                    browser = await browse_models(
                        catalog,
                        chat_policy=active_policy,
                        current_model=(
                            None
                            if current is None or current["model"].startswith("subscription:")
                            else current["model"]
                        ),
                        fallback_model=configured.chat_model,
                        choices=configured.model_choices,
                        burn=await measured_token_burn(owned_spine),
                    )
                    if not browser["models"] and completion_router.remote_catalog is None:
                        browser["unavailable"] = "This model source publishes no model list."
                except ModelCatalogUnavailable:
                    browser["unavailable"] = "The catalog cannot be read now."
            if isinstance(model_resolver, ModelPolicyResolver):
                try:
                    preview = await model_resolver.preview()
                    if preview.benchmark is None and preview.reason:
                        browser["unavailable"] = preview.reason
                        browser["using_saved_pick"] = True
                    if not any(
                        card["policy"] == active_policy for card in browser["configurations"]
                    ):
                        browser["configurations"].append(
                            {
                                "policy": active_policy,
                                "model": preview.model,
                                "reason": preview.reason or "Keeps the model you chose.",
                            }
                        )
                except ModelCatalogUnavailable as exc:
                    browser["unavailable"] = str(exc)
            bans = configured.model_choices.bans()
            if subscriptions and t3.binary.is_file() or t3.running:
                try:
                    native = await sources(t3)
                except T3Error:
                    native = project_sources([])
                browser["subscriptions"] = [
                    {k: source[k] for k in ("tool", "name", "availability", "limited_until")}
                    for source in native
                ]
                for key, source, model in offers(native):
                    browser["models"].append(
                        {
                            "model": key,
                            "banned_by": configured.model_choices.ban_target(bans, key),
                            "name": f"{source['name']} · {model['name']}",
                            "context_tokens": None,
                            "prompt_price": None,
                            "completion_price": None,
                            "score": None,
                            "reasoning": bool(model.get("thinking")),
                            "effort_levels": (model.get("thinking") or {}).get("levels", []),
                            "parameters": [],
                        }
                    )
            return {
                **browser,
                "bans": bans,
                "last_pick": configured.model_choices.last(active_policy),
                "local": {
                    "url": configured.local_model_url,
                    "model": configured.local_model,
                    "when_offline": configured.local_when_offline,
                },
                "pins": [
                    pin for pin in model_pins() if not configured.model_choices.excluded(bans, pin)
                ],
                "chat_policy": active_policy,
                "requested_policy": role_policies["chat"],
                "current": current,
            }

        @app.put("/v1/model-bans")
        async def update_model_ban(body: ModelBanUpdate):
            try:
                configured.model_choices.set_ban(body.target, body.banned)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            return {"bans": configured.model_choices.bans()}

        @app.put("/v1/local-model")
        async def local_model_settings(body: LocalModelSettings):
            home.mkdir(parents=True, exist_ok=True)
            temporary = local_model_path.with_suffix(".tmp")
            temporary.write_text(body.model_dump_json() + "\n")
            temporary.replace(local_model_path)
            configured.local_model_url = body.url or None
            configured.local_model = body.model or None
            configured.local_when_offline = body.when_offline
            completion_router.local._listing = None
            return body

        @app.put("/v1/model-pins")
        async def pin_model(body: ModelPinUpdate):
            pins = [pin for pin in model_pins() if pin != body.model]
            if body.pinned:
                if configured.model_choices.excluded(configured.model_choices.bans(), body.model):
                    raise HTTPException(
                        422, "This model is banned. Lift its ban in model settings."
                    )
                pins.append(body.model)
            home.mkdir(parents=True, exist_ok=True)
            temporary = model_pin_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(pins, indent=2) + "\n")
            temporary.replace(model_pin_path)
            return {"pins": pins}

        @app.get("/v1/symphonies/{symphony_id}")
        async def read_symphony(symphony_id: str):
            stack = await owned_symphony_experience.read(symphony_id)
            if stack is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Symphony stack was not found.",
                )
            return stack

        @app.get("/v1/symphonies/{symphony_id}/context")
        async def symphony_context(symphony_id: str):
            await read_symphony(symphony_id)
            return {
                "workers": [
                    {
                        **json.loads(path.read_text()),
                        "state": json.loads(path.with_name("visualization.json").read_text())[
                            "state"
                        ],
                    }
                    for path in sorted((home / "symphonies" / symphony_id).rglob("context.json"))
                ]
            }

        @app.post("/v1/symphonies/{symphony_id}/context/{worker_id}")
        async def select_worker_memory(
            symphony_id: str,
            worker_id: str,
            body: WorkerMemorySelection,
        ):
            from harness.symphony_context import select_memory

            await read_symphony(symphony_id)
            workers = {
                json.loads(path.read_text())["worker_id"]: path.parent
                for path in (home / "symphonies" / symphony_id).rglob("context.json")
            }
            if worker_id not in workers:
                raise HTTPException(404, "Worker context is not available.")
            try:
                return await select_memory(
                    workers[worker_id],
                    owned_spine,
                    body.memory_id,
                    added=body.added,
                    principal_id=principal_id,
                )
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc

        @app.post("/v1/threads/{thread_id}/boundary")
        async def decide_thread_boundary(thread_id: UUID, body: BoundaryDecisionRequest):
            try:
                await loop.decide_boundary(
                    thread_id=str(thread_id), run_id=body.run_id, decision=body.decision
                )
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"accepted": True}

        @app.post("/v1/threads/{thread_id}/interject")
        async def interject_thread(thread_id: UUID, body: InterjectionRequest):
            try:
                await loop.interject(
                    thread_id=str(thread_id),
                    run_id=body.run_id,
                    prompt=body.prompt,
                )
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return {"accepted": True}

        @app.get("/v1/transcripts/settings")
        async def transcript_settings():
            return transcript_sync.snapshot()

        @app.put("/v1/transcripts/settings")
        async def update_transcript_settings(body: TranscriptBackupUpdate):
            try:
                config = load_config(home=home)
                set_transcript_backup(config, body.enabled)
            except Exception as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Transcript backup setting could not be saved: {exc}",
                ) from exc
            transcript_sync.set_enabled(body.enabled)
            return transcript_sync.snapshot()

        @app.get("/v1/transcripts/catalog")
        async def transcript_catalog():
            # F135 (M3EX-14): a moved launch folder must not hide every thread.
            root = discovery_root if discovery_root.is_dir() else None
            models = loop.thread_models()
            return {
                "threads": [
                    replace(entry, **models.get(entry.thread_id, {})) for entry in journal.catalog()
                ],
                # F179: a page hears only its selected thread (H7); this names the others running.
                "running": loop.running_thread_ids(),
                "identity": {"principal_id": principal_id, "home": str(home)},
                "default_workspace": None
                if root is None
                else {"path": str(root.resolve()), "label": root.resolve().name},
            }

        @app.get("/v1/restore/backups")
        async def restore_backups():
            """FL-168: the restore pop-up picks from these instead of asking for an ID."""
            config = load_config(home=home)
            if config.palace_mode != "local":
                raise HTTPException(409, "Cloud Palace restore is a human Cloud SQL operation.")
            return {"backups": await asyncio.to_thread(list_local_backups, config)}

        @app.post("/v1/restore/{backup_id}/preview")
        async def restore_preview(backup_id: str):
            """FL-168 / D.2 092: inspect a side-by-side candidate, never switch live volumes."""
            config = load_config(home=home)
            if config.palace_mode != "local":
                raise HTTPException(409, "Cloud Palace restore is a human Cloud SQL operation.")
            try:
                prepared = await asyncio.to_thread(prepare_local_restore, config, backup_id)
                try:
                    return {"backup_id": backup_id, "manifest": asdict(prepared.manifest)}
                finally:
                    await asyncio.to_thread(discard_prepared_restore, prepared)
            except RuntimeError as exc:
                raise HTTPException(409, str(exc)) from exc

        @app.get("/v1/workspace/default")
        async def default_workspace():
            root = discovery_root.resolve(strict=True)
            return {"path": str(root), "label": root.name}

        async def flush_receipt_queue() -> None:
            await receipt_queue.flush(owned_spine)

        async def push_queued_write(item: QueuedWrite) -> str | None:
            if item.kind == "delete":
                return await panel.delete_queued(UUID(str(item.payload["memory_id"])))
            if item.kind == "extraction":
                await extraction.replay(item.payload)
                return None
            if item.kind == "remember":
                return await HarnessAgent.replay_remember(
                    MemoryToolContext(
                        spine=owned_spine,
                        principal_id=principal_id,
                        machine_id=machine_id,
                        agent_id=agent_id,
                    ),
                    item.payload,
                )
            raise ValueError(f"unknown outbox write {item.kind!r}")

        async def keep_local_copy() -> None:
            """M4BW: push the outbox oldest first, then refresh the copy, while the daemon runs."""
            while True:
                reachable = False
                try:
                    await outbox.flush(push_queued_write)
                    await local_copy.refresh(owned_spine, principal_id)
                    reachable = True
                except SpineClientError:
                    pass
                except Exception:
                    logger.warning("local Palace copy refresh failed", exc_info=True)
                waiting = bool(outbox.waiting())
                await asyncio.sleep(
                    LOCAL_COPY_REFRESH_SECONDS
                    if reachable and not waiting
                    else LOCAL_COPY_RETRY_SECONDS
                )

        local_copy_task: asyncio.Task[None] | None = None

        async def start_local_copy() -> None:
            nonlocal local_copy_task
            local_copy_task = asyncio.create_task(keep_local_copy())

        async def stop_local_copy() -> None:
            if local_copy_task is not None:
                local_copy_task.cancel()
                with suppress(asyncio.CancelledError):
                    await local_copy_task

        @app.get("/v1/local-copy")
        async def read_local_copy() -> LocalCopySnapshot:
            return LocalCopySnapshot(
                as_of=local_copy.as_of(),
                memories=local_copy.memory_count(),
                waiting=outbox.waiting(),
                returned=outbox.returned(),
            )

        @app.post("/v1/local-copy/returned/{uid}/dismiss")
        async def dismiss_returned_write(uid: str) -> dict[str, bool]:
            if not outbox.dismiss(uid):
                raise HTTPException(404, "That card is already gone.")
            return {"dismissed": True}

        app.router.add_event_handler("shutdown", front.close)
        app.router.add_event_handler("shutdown", t3.close)
        app.router.add_event_handler("startup", restore_symphonies)
        if memory:
            app.router.add_event_handler("startup", flush_receipt_queue)
            app.router.add_event_handler("startup", start_local_copy)
            app.router.add_event_handler("shutdown", stop_local_copy)
            app.router.add_event_handler("startup", extraction.backfill_projects)
        if not configured.osimos_transcript_backup and hasattr(
            owned_spine, "extraction_idle_cutoff"
        ):
            app.router.add_event_handler("startup", idle_extraction.start)
            app.router.add_event_handler("shutdown", idle_extraction.stop)

        @app.post("/v1/threads/{thread_id}/archive")
        async def archive_thread(thread_id: UUID) -> ThreadEndResult:
            try:
                result = (
                    await extraction.archive(thread_id)
                    if memory
                    else ThreadEndResult(thread_id, "", "", [], [], 0, False)
                )
                journal.append_archive(str(thread_id))
                return result
            except ExtractorSettingsError as exc:
                raise HTTPException(503, exc.public_message) from exc
            except (ValueError, SpineClientError) as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Thread extraction failed: {exc}",
                ) from exc

        @app.get("/v1/threads/{thread_id}/compactions")
        async def thread_compactions(thread_id: UUID) -> dict[str, list[dict[str, Any]]]:
            # v2.133: the owner's check on extraction quality — the span beside its facts.
            return {"compactions": journal.compaction_records(str(thread_id))}

        @app.get("/v1/threads/{thread_id}/thread-end")
        async def thread_end(thread_id: UUID) -> ThreadEndResult:
            if not memory:
                raise HTTPException(404, "Memory is not connected.")
            current = journal.current_thread(str(thread_id))
            messages = current.messages if current else ()
            final_post = ""
            for message in reversed(messages):
                if message.get("role") == "assistant" and isinstance(message.get("content"), str):
                    final_post = message["content"]
                    break
            pending = await owned_spine.approval_queue(
                principal_id, thread_id=thread_id, birthplace="thread"
            )
            return ThreadEndResult(thread_id, final_post, "", [], pending.cards, 0, True)

        @app.get("/v1/threads/{thread_id}/messages/{prompt_id}/image")
        async def thread_image(thread_id: UUID, prompt_id: str) -> Response:
            try:
                attachment = journal.read_image_attachment(str(thread_id), prompt_id)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Thread image was not found.",
                ) from exc
            except TranscriptJournalUnavailable as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Thread image journal is unavailable.",
                ) from exc
            if attachment is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Thread image was not found.",
                )
            return Response(
                content=attachment.data,
                media_type=attachment.view.media_type,
                headers={
                    "Cache-Control": "private, immutable",
                    "ETag": f'"{attachment.view.sha256}"',
                },
            )

        if not memory:
            return

        @app.post("/v1/approval-queue/{item_uid}/decisions")
        async def decide_queue_item(
            item_uid: str, body: QueueDecisionIntent
        ) -> QueueDecisionResponse:
            request = QueueDecisionRequest(machine_id=machine_id, **body.model_dump())
            return await owned_spine.decide_queue_item(item_uid, request)

        @app.post("/v1/approval-queue/batches/{batch_uid}/decisions")
        async def decide_queue_batch(
            batch_uid: UUID, body: QueueDecisionIntent
        ) -> BatchDecisionResponse:
            request = QueueDecisionRequest(machine_id=machine_id, **body.model_dump())
            return await owned_spine.decide_queue_batch(batch_uid, request)

        @app.post("/v1/approval-queue/{item_uid}/feedback")
        async def record_queue_feedback(item_uid: str, body: QueueFeedbackIntent) -> dict[str, str]:
            return await owned_spine.queue_feedback(
                item_uid, QueueFeedbackRequest(machine_id=machine_id, **body.model_dump())
            )

        @app.get("/v1/conversations")
        async def conversations():
            return await owned_spine.conversations(principal_id)

        @app.get("/v1/conversations/{thread_id}/turns")
        async def conversation_turns(thread_id: UUID):
            return await owned_spine.conversations(principal_id, thread_id)

        @app.get("/v1/conversations/{thread_id}/graph")
        async def conversation_graph(thread_id: UUID):
            turns = await owned_spine.conversations(principal_id, thread_id)
            members = dict.fromkeys(
                UUID(card["memory_id"])
                for turn in turns
                for batch in turn["injections"]
                for card in batch["cards"]
                if card["delivered"] is True
                or card["outcome"] in {"mid_thread_added", "added_back", "cited"}
                or (
                    card["delivered"] is None
                    and card["shown_as"] in {"injected", "pinned"}
                    and card["outcome"] in {None, "kept", "auto_entered"}
                )
            )
            return await owned_spine.memory_graph(
                MemoryGraphQuery(principal_id=principal_id, memory_ids=list(members))
            )

        @app.post("/v1/feedback")
        async def correct_injection(body: ConversationCorrection):
            return await owned_spine.submit_feedback(
                FeedbackRequest(principal_id=principal_id, historical=True, **body.model_dump())
            )

        @app.get("/v1/approval-queue")
        async def read_queue(
            thread_id: UUID | None = None,
            birthplace: Literal["thread", "seed", "symphony", "curator"] | None = None,
        ):
            return await owned_spine.approval_queue(
                principal_id,
                thread_id=thread_id,
                birthplace=birthplace,
            )

        @app.get("/v1/curation")
        async def read_curator_activity():
            return await owned_spine.curator_activity(principal_id)

        @app.get("/v1/seeds/jump-start")
        async def seed_jump_start() -> AgentFileOffers:
            return discover_agent_files(discovery_root, principal_id=configured.principal_id)

        @app.post("/v1/seeds")
        async def ingest_seed(upload: SeedUploadRequest):
            try:
                data = upload.model_dump(mode="json", exclude_none=True)
                if upload.batch_uid == seed_batch_uid(upload.source_name, upload.markdown):
                    data["batch_uid"] = str(
                        seed_batch_uid(
                            upload.source_name, upload.markdown, principal_id=principal_id
                        )
                    )
                return await owned_spine.seed_document(
                    {
                        **data,
                        **configured.fact_limits(),
                        "principal_id": principal_id,
                        "machine_id": machine_id,
                    }
                )
            except SpineProblemError as exc:
                raise HTTPException(exc.status_code, exc.problem.detail) from exc
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc
            except SpineClientError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"Seed ingestion failed: {exc}",
                ) from exc

    def configure_visualization_routes(app: FastAPI) -> None:
        @app.post("/v1/rack/compaction-backtest")
        async def backtest_compaction(request: Request) -> dict:
            if not memory:
                raise HTTPException(404, "Memory is not connected.")
            body = await request.json()
            return await owned_spine.compaction_backtest(
                body.get("memory_size"), body.get("preview", False)
            )

        from harness.visualization import mount_visualization_routes

        configure_extraction_routes(app)
        mount_visualization_routes(
            app,
            jobs_reader=(lambda: owned_spine.jobs(configured.machine_id)) if memory else None,
            request_in_flight=job_scheduler.holds_run,
            home=home,
            journal=journal,
            root=discovery_root,
            graph_reader=(lambda: read_memory_graph(None)) if memory else None,
            curator_reader=(lambda: owned_spine.curator_activity(principal_id)) if memory else None,
            progress_reader=(lambda after: owned_spine.curator_progress(principal_id, after))
            if memory
            else None,
            spend_reader=(lambda: read_spend_table_snapshot(None)) if memory else None,
            spend_revision=lambda: receipt_revision,
            retention=timedelta(hours=configured.visualization_retention_hours),
        )

    app = create_app(
        web_dist,
        missing_web_message=missing_web_message,
        routes={MessageType.MEMORY_PANEL_UPDATE: panel.handle} if memory else {},
        memory_enabled=memory,
        run_loop=loop,
        envelope_factory=factory,
        vitals_snapshot_reader=read_vitals_snapshot,
        thread_vitals_snapshot_reader=read_thread_vitals_snapshot,
        spend_table_snapshot_reader=read_spend_table_snapshot if memory else None,
        model_policy_reader=explain_model_policy,
        memory_graph_reader=read_memory_graph if memory else None,
        scorer_console_reader=read_scorer_console if memory else None,
        scorer_config_writer=force_scorer if memory else None,
        scorer_simulator=simulate_scorer if memory else None,
        scorer_auditioner=audition_scorer if memory else None,
        scorer_retrainer=retrain_scorer if memory else None,
        scorer_job_starter=start_retrain_job if memory else None,
        scorer_job_reader=read_retrain_job if memory else None,
        scorer_proposal_activator=activate_scorer if memory else None,
        context_window_reader=context_windows.snapshot,
        overwhelm_reader=overwhelm.snapshot,
        recipe_graph_reader=owned_symphony_experience.recipe_snapshot,
        tool_inventory_reader=lambda thread_id: inventory(context_factory(thread_id)),
        before_static_mount=configure_visualization_routes,
        palace_name=configured.osimos_palace_name,
    )

    if memory:
        app.router.add_event_handler("startup", transcript_sync.start)
        app.router.add_event_handler("shutdown", transcript_sync.stop)
        app.router.add_event_handler("shutdown", owned_spine.aclose)
    app.router.add_event_handler("shutdown", owned_symphony_experience.close)

    async def close_workspace_toolsets() -> None:
        for toolset in tuple(workspace_toolsets.values()):
            await toolset.close()

    app.router.add_event_handler("shutdown", close_workspace_toolsets)
    app.router.add_event_handler("shutdown", completion_router.aclose)
    return app


def _vitals_accounting(receipt_queue: SpendReceiptQueue) -> VitalsAccounting:
    snapshot = receipt_queue.snapshot()
    return VitalsAccounting(
        status=snapshot.status,
        pending_lines=snapshot.pending_lines,
        oldest_queued_at=snapshot.oldest_queued_at,
        source="harness.receipt_queue",
    )


def _required_identity(value: str, name: str) -> str:
    if not value.strip():
        raise ValueError(f"{name} must not be blank")
    return value


def _build_web(web_root: Path = DEFAULT_WEB_ROOT) -> None:
    """Produce the built static shell that the daemon serves."""
    try:
        subprocess.run(["npm", "ci"], cwd=web_root, check=True)
        subprocess.run(["npm", "run", "build"], cwd=web_root, check=True)
    except FileNotFoundError as exc:
        raise SystemExit("npm is required for `harness dev`") from exc
    except subprocess.CalledProcessError as exc:
        raise SystemExit("web install/build failed; daemon not started") from exc


def serve_dev_app() -> FastAPI:
    return protect_entry(create_dev_app(), osimos_home())


def main() -> None:
    """Run the required `harness dev` developer command."""
    from harness._shared.installation import installation_conflict

    if conflict := installation_conflict():
        raise SystemExit(conflict)
    parser = argparse.ArgumentParser(prog="harness")
    parser.add_argument("command", choices=("dev",))
    args = parser.parse_args()

    if args.command == "dev":
        from harness.onboarding import OnboardingError

        try:
            check_profile_package(osimos_home())
            direct = HarnessSettings()
            if direct.osimos_palace_mode != "standalone" and (
                direct.spine_token or "osimos_palace_mode" in direct.model_fields_set
            ):
                require_memory_package()
        except OnboardingError as exc:
            raise SystemExit(str(exc)) from None
        _build_web()
        uvicorn.run(
            "harness.daemon:serve_dev_app",
            factory=True,
            host="127.0.0.1",
            port=8765,
            reload=True,
            reload_dirs=[str(DEFAULT_WEB_ROOT.parent / "src")],
        )


if __name__ == "__main__":
    main()
