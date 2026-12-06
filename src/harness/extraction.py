"""M2H archive extraction over M2D durable transcripts."""

import asyncio
import inspect
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from harness import memory_installed

if memory_installed():
    from spine.extraction.contracts import ConversationExtraction, SegmentMessage

from harness.agent import HarnessAgent
from harness.memory_outbox import MemoryOutbox, palace_refused
from harness.spine_client import (
    ExtractionRequest,
    ExtractionResponse,
    ExtractorSettingsError,
    ExtractorSettingsUnchanged,
    ProjectBackfillRequest,
    QueueCard,
    SpineClient,
    SpineClientError,
    SpineProblemError,
    ThreadProject,
)
from harness.transcript import TranscriptJournal

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ThreadEndResult:
    thread_id: UUID
    final_post: str
    working_summary: str
    open_loops: list[str]
    cards: list[QueueCard]
    duplicate_count: int
    already_extracted: bool
    # v2.133: every fact drawn, with its source messages, for the compaction record.
    facts: list[dict[str, object]] = field(default_factory=list)
    model: str | None = None
    fallback_from: str | None = None


class ExtractionService:
    def __init__(
        self,
        *,
        journal: TranscriptJournal,
        agent: HarnessAgent,
        spine: SpineClient,
        principal_id: str,
        machine_id: str,
        outbox: MemoryOutbox | None = None,
    ) -> None:
        self._journal = journal
        self._agent = agent
        self._spine = spine
        self._principal_id = principal_id
        self._machine_id = machine_id
        self._outbox = outbox

    async def replay(self, payload: Mapping[str, object]) -> None:
        """M4BW: a queued compaction batch reaches the Palace's queue now, through its law."""
        if "segment" in payload:
            segment = ConversationExtraction.model_validate(payload["segment"])
            blocked = payload.get("blocked_configuration")
            if blocked and blocked == await self._spine.extractor_configuration(
                segment.principal_id
            ):
                raise ExtractorSettingsUnchanged()
            try:
                result = await self._spine.conversation_extraction(segment)
            except ExtractorSettingsError as exc:
                self._journal.append_deferred_extraction(
                    segment.thread, segment.tail, waiting_reason=exc.public_message
                )
                raise
            source = "\n".join(f"[{m.id}]\n{m.text}" for m in segment.messages)
            self._journal.append_deferred_extraction(segment.thread, segment.tail, result)
            try:
                await self.notify_compaction(
                    payload["event_uid"], segment.thread_id, source, result
                )
            except SpineClientError:
                logger.warning(
                    "Deferred facts recorded; Memory could not start compaction optimization."
                )
            return
        request = ExtractionRequest.model_validate(payload["request"])
        try:
            response = await self._create_extraction(request)
        except SpineProblemError as exc:
            # A terminal delivery refusal moves the batch out of the outbox.
            # Its compaction record must stop waiting at the same time.
            if request.candidate_ids and palace_refused(exc) and exc.status_code != 402:
                self._journal.append_admission_outcomes(
                    str(request.thread_id), self._delivery_refusals(request, exc)
                )
            raise
        if request.candidate_ids:
            self._journal.append_admission_outcomes(
                str(request.thread_id), self._outcomes(request, response)
            )

    async def notify_compaction(self, event_uid, thread_id, source, result):
        record = {
            "policy": result.policy,
            "machine_id": self._machine_id,
            "source": source,
            "facts": [
                {**fact, "memory_id": outcome["memory_id"]}
                for fact in result.facts
                if (outcome := fact.get("outcome", {})).get("status") == "admitted"
                and outcome.get("memory_id")
            ],
        }
        notify = self._spine.notify_compaction
        try:
            inspect.signature(notify).bind(event_uid, thread_id, record=record)
        except TypeError:
            await notify(event_uid, thread_id)
        else:
            await notify(event_uid, thread_id, record=record)

    @staticmethod
    def _delivery_refusals(request: ExtractionRequest, exc: SpineProblemError) -> dict[str, dict]:
        return {
            str(key): {
                "candidate_id": str(key),
                "status": "refused",
                "source": "delivery",
                "reason": exc.problem.detail or exc.problem.title or f"HTTP {exc.status_code}",
            }
            for key in request.candidate_ids or []
        }

    @staticmethod
    def _outcomes(request: ExtractionRequest, response: ExtractionResponse) -> dict[str, dict]:
        outcomes = response.outcomes or []
        if [item.candidate_id for item in outcomes] != request.candidate_ids:
            raise SpineClientError("The Palace did not account for every submitted fact.")
        return {
            str(item.candidate_id): item.model_dump(mode="json", exclude_none=True)
            for item in outcomes
        }

    async def archive(self, thread_id: UUID, *, reason="close", cutoff=None) -> ThreadEndResult:
        text_id = str(thread_id)
        # Capture a stable tail even when a background turn appends during the read.
        while True:
            tail = self._journal.transcript_tail(text_id)
            current = self._journal.current_thread(text_id)
            messages = current.messages if current else ()
            if tail == self._journal.transcript_tail(text_id):
                break
        if not messages or tail is None:
            return ThreadEndResult(thread_id, "", "", [], [], 0, False)
        final_post = _final_assistant_post(messages)
        if self._journal.extracted_tail(text_id) == tail:
            pending = await self._spine.approval_queue(
                self._principal_id,
                thread_id=thread_id,
                birthplace="thread",
            )
            return ThreadEndResult(thread_id, final_post, "", [], pending.cards, 0, True)
        if cutoff is not None and not self._journal.idle_thread_ids(cutoff, only=text_id):
            return ThreadEndResult(thread_id, final_post, "", [], [], 0, False)
        project, location = self._journal.thread_feet(text_id)
        segment = ConversationExtraction(
            principal_id=self._principal_id,
            machine_id=self._machine_id,
            thread=text_id,
            host="harness",
            reason=reason,
            tail=tail,
            project_key=project,
            location=location,
            messages=[
                SegmentMessage(
                    id=m["message_id"],
                    role=m["role"],
                    text=m.get("content") or "",
                    location=m.get("location"),
                    image=m.get("image"),
                    events=m.get("events"),
                )
                for m in messages
            ],
        )
        result = await self.submit(segment)
        return ThreadEndResult(
            thread_id,
            final_post,
            result.working_summary,
            result.open_loops,
            [QueueCard.model_validate(c.model_dump()) for c in result.cards],
            result.duplicate_count,
            result.already_extracted,
            result.facts,
            result.model,
            result.fallback_from,
        )

    async def submit(self, segment):
        result = await self._spine.conversation_extraction(segment)
        self._journal.append_extraction(
            segment.thread,
            tail_message_id=segment.tail,
            working_summary=result.working_summary,
            open_loops=result.open_loops,
            item_uids=[card.item_uid for card in result.cards],
        )
        return result

    async def backfill_projects(self) -> None:
        """F147: memories born before their thread's project was recorded take it now."""
        entries = await asyncio.to_thread(self._journal.catalog)
        threads = []
        for entry in entries:
            try:
                thread_id = UUID(entry.thread_id)
            except ValueError:
                continue
            if entry.project_key is not None:
                threads.append(ThreadProject(thread_id=thread_id, project_key=entry.project_key))
        if not threads:
            return
        try:
            result = await self._spine.backfill_projects(
                ProjectBackfillRequest(principal_id=self._principal_id, threads=threads)
            )
        except SpineClientError:
            logger.warning("memory project backfill skipped; retrying at next start", exc_info=True)
            return
        logger.info("memory project backfill: %d memories took their project", result.updated)

    async def _create_extraction(self, request: ExtractionRequest) -> ExtractionResponse:
        if request.candidate_ids is not None:
            return await self._spine.create_extraction(request)
        try:
            try:
                response = await self._spine.create_extraction(request)
            except SpineProblemError as exc:
                if exc.status_code != 422 or "verdict targets" not in str(exc.problem.detail):
                    raise
                # INCIDENT M3EX-22: the Palace refused a machine-proposed target; every fact
                # still reaches the owner, as a new card.
                request = request.model_copy(
                    update={
                        "candidates": [
                            candidate.model_copy(update={"verdict": "new", "target_ids": []})
                            for candidate in request.candidates
                        ]
                    }
                )
                response = await self._spine.create_extraction(request)
        except SpineClientError:
            pending = await self._spine.approval_queue(
                self._principal_id,
                thread_id=request.thread_id,
                birthplace="thread",
            )
            cards = _matching_thread_cards(pending.cards, request)
            if len(cards) != len(request.candidates) or not cards:
                raise
            response = ExtractionResponse(
                cards=cards,
                duplicate_count=max(0, len(request.candidates) - len(cards)),
            )
        return response


class ExtractionIdleScheduler:
    """Retryable cheap-model fallback for transcripts abandoned without archive."""

    def __init__(
        self,
        service: ExtractionService,
        journal: TranscriptJournal,
        *,
        interval_seconds: float = 300,
    ) -> None:
        self._service = service
        self._journal = journal
        self._interval_seconds = interval_seconds
        self._task: asyncio.Task[None] | None = None

    async def run_once(self) -> None:
        cutoff = await self._service._spine.extraction_idle_cutoff()
        if cutoff is None:
            return
        for thread_id in self._journal.idle_thread_ids(cutoff):
            try:
                await self._service.archive(UUID(thread_id), reason="idle", cutoff=cutoff)
            except Exception:
                logger.warning(
                    "idle extraction failed thread=%s; will retry", thread_id, exc_info=True
                )

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self.run_once()
            except SpineClientError:
                logger.debug("Memory idle clock unavailable", exc_info=True)
            await asyncio.sleep(self._interval_seconds)


def _matching_thread_cards(cards: list[QueueCard], request: ExtractionRequest) -> list[QueueCard]:
    return [
        card
        for card in cards
        if card.birthplace_thread_id == request.thread_id
        and any(
            card.candidate.label == candidate.label
            and card.candidate.body == candidate.body
            and card.candidate.kind == candidate.kind
            and card.candidate.keywords == candidate.keywords
            and card.candidate.project_key == candidate.project_key
            and card.verdict == candidate.verdict
            and card.target_ids == candidate.target_ids
            for candidate in request.candidates
        )
    ]


def _final_assistant_post(messages: list[dict[str, object]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "assistant":
            content = message.get("content")
            if isinstance(content, str):
                return content
    return ""
