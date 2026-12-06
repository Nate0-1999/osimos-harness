import base64
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from harness import memory_installed
from harness.envelope import ImageInput
from harness.extraction import ExtractionIdleScheduler, ExtractionService
from harness.spine_client import (
    MemoryKind,
    MemoryStatus,
    MemoryUnit,
    QueueCard,
    QueueResponse,
    SpineTransportError,
)
from harness.transcript import TranscriptJournal

if memory_installed():
    from spine.extraction.contracts import ConversationResult

ITEM_UID = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
MEMORY_ID = UUID("60000000-0000-4000-8000-000000000001")
NOW = datetime(2026, 8, 8, 22, tzinfo=UTC)


class FakeSpine:
    def __init__(
        self, *, fail_create: bool = False, pending: list[QueueCard] | None = None
    ) -> None:
        self.requests = []
        self.fail_create = fail_create
        self.pending = pending or []

    async def conversation_extraction(self, request):
        self.requests.append(request)
        if self.fail_create:
            raise SpineTransportError
        return ConversationResult(
            thread=request.thread, tail=request.tail, cards=[], duplicate_count=1
        )

    async def approval_queue(self, principal_id: str, *, thread_id=None, birthplace=None):
        return QueueResponse(cards=self.pending)

    async def extraction_idle_cutoff(self):
        return datetime.now(UTC) - timedelta(hours=2)


def _thread_card(
    thread_id: UUID, *, body: str = "Thread-born memory candidates require owner consent."
) -> QueueCard:
    return QueueCard(
        item_uid=ITEM_UID,
        candidate=MemoryUnit(
            memory_id=MEMORY_ID,
            principal_id="owner",
            label="Queue consent",
            body=body,
            kind=MemoryKind.PROCEDURE,
            keywords=["queue", "consent"],
            project_key=None,
            thread_origin=str(thread_id),
            origin_thread_id=thread_id,
            origin_path=None,
            pin=False,
            status=MemoryStatus.CANDIDATE,
            revision=1,
            stats={},
            bias=0,
            embedding_model="fixture",
            created_at=NOW,
            updated_at=NOW,
        ),
        birthplace="thread",
        birthplace_thread_id=thread_id,
        batch_uid=None,
        source_name=None,
        source_sha256=None,
        verdict="new",
        neighbors=[],
        target_ids=[],
        state="pending",
        created_at=NOW,
    )


def _journal(root: Path, thread_id: str, now: datetime) -> TranscriptJournal:
    journal = TranscriptJournal(root, clock=lambda: now)
    journal.append_message(
        thread_id,
        {"message_id": "01K1M2A0000000000000000001", "role": "user", "content": "Keep it."},
        parent_id=None,
    )
    journal.append_message(
        thread_id,
        {
            "message_id": "01K1M2A0000000000000000002",
            "role": "assistant",
            "content": "I will preserve consent.",
        },
        parent_id="01K1M2A0000000000000000001",
    )
    return journal


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_archive_reads_durable_transcript_and_is_idempotent_per_tail(tmp_path: Path) -> None:
    """A-033 is defended by verifying that archive reads durable transcript and is idempotent
    per tail; this prevents drift in the thread extraction trigger and idempotency contract.
    """
    thread_id = uuid4()
    journal = _journal(tmp_path / "transcripts", str(thread_id), datetime.now(UTC))
    spine = FakeSpine()
    # Symphony progress appends snapshots of the same assistant message.
    latest = journal.read_messages(str(thread_id))[-1]
    latest["events"] = [{"event_kind": "symphony_result", "result": "accepted work"}]
    journal.append_message(str(thread_id), latest, parent_id=latest.get("parentId"))
    service = ExtractionService(
        journal=journal,
        agent=None,
        spine=spine,
        principal_id="owner",
        machine_id="mac",
    )

    first = await service.archive(thread_id)
    second = await service.archive(thread_id)

    assert first.final_post == "I will preserve consent."
    assert first.duplicate_count == 1
    assert first.already_extracted is False
    assert second.already_extracted is True
    extracted = [m.model_dump() for m in spine.requests[0].messages]
    assert len(extracted) == 2
    assert extracted[-1]["events"] == latest["events"]
    assert len(journal.read_messages(str(thread_id))) == 3
    assert len(spine.requests) == 1
    assert spine.requests[0].reason == "close"
    assert journal.extracted_tail(str(thread_id)) == journal.transcript_tail(str(thread_id))


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_archive_exposes_only_compact_image_metadata_to_extraction(tmp_path: Path) -> None:
    """A-052 is defended by proving extraction sees the compact image view but never the
    attachment bytes; this prevents durable image data from being copied into model prompts.
    """
    thread_id = uuid4()
    journal = TranscriptJournal(tmp_path / "transcripts")
    prompt_id = "01K1M2A0000000000000000001"
    image = ImageInput(
        kind="image",
        media_type="image/png",
        data_base64=base64.b64encode(b"\x89PNG\r\n\x1a\nimage").decode("ascii"),
    )
    view = journal.append_image_attachment(str(thread_id), prompt_id, image)
    journal.append_message(
        str(thread_id),
        {
            "message_id": prompt_id,
            "role": "user",
            "content": "Inspect this.",
            "image": view.model_dump(mode="json"),
        },
        parent_id=None,
    )
    journal.append_message(
        str(thread_id),
        {
            "message_id": "01K1M2A0000000000000000002",
            "role": "assistant",
            "content": "I inspected it.",
        },
        parent_id=prompt_id,
    )
    spine = FakeSpine()
    service = ExtractionService(
        journal=journal,
        agent=None,
        spine=spine,
        principal_id="owner",
        machine_id="mac",
    )

    await service.archive(thread_id)

    extracted_messages = [m.model_dump() for m in spine.requests[0].messages]
    assert extracted_messages[0]["image"] == view.model_dump(mode="json")
    assert image.data_base64 not in spine.requests[0].model_dump_json()
    assert "data_base64" not in spine.requests[0].model_dump_json()


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_idle_scheduler_uses_same_archive_path(tmp_path: Path) -> None:
    """A-033 is defended by verifying that idle scheduler uses same archive path; this prevents
    drift in the thread extraction trigger and idempotency contract.
    """
    thread_id = uuid4()
    old = datetime.now(UTC) - timedelta(hours=4)
    journal = _journal(tmp_path / "transcripts", str(thread_id), old)
    spine = FakeSpine()
    service = ExtractionService(
        journal=journal,
        agent=None,
        spine=spine,
        principal_id="owner",
        machine_id="mac",
    )
    scheduler = ExtractionIdleScheduler(service, journal)

    await scheduler.run_once()

    assert [r.reason for r in spine.requests] == ["idle"]
    assert journal.extracted_tail(str(thread_id)) == journal.transcript_tail(str(thread_id))


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_archive_transport_failure_stays_loud_without_exact_candidate(
    tmp_path: Path,
) -> None:
    """F022 requires archive failure to remain visible when the thread queue contains no
    candidate that proves the attempted extraction became durable.
    """
    thread_id = uuid4()
    journal = _journal(tmp_path / "transcripts", str(thread_id), datetime.now(UTC))
    spine = FakeSpine(
        fail_create=True,
        pending=[_thread_card(thread_id, body="A different extraction tail.")],
    )
    service = ExtractionService(
        journal=journal,
        agent=None,  # type: ignore[arg-type]
        spine=spine,  # type: ignore[arg-type]
        principal_id="owner",
        machine_id="mac",
    )

    with pytest.raises(SpineTransportError):
        await service.archive(thread_id)

    assert journal.extracted_tail(str(thread_id)) is None


@pytest.mark.asyncio
async def test_startup_backfill_sends_each_thread_project_and_survives_an_older_palace(
    tmp_path: Path,
) -> None:
    """F147: memories born before M3PL take their thread's project from this journal; a Palace
    without the backfill leaves startup untouched and the next start tries again."""
    from harness.spine_client import ProjectBackfillResponse

    journal = TranscriptJournal(tmp_path / "transcripts")
    project_thread, typed_thread, bare_thread = uuid4(), uuid4(), uuid4()
    root = tmp_path / "repo"
    root.mkdir()
    journal.append_thread_context(
        str(project_thread), str(root), workspace_root=str(root), current_location=str(root)
    )
    journal.append_thread_context(str(typed_thread), "old/typed-project")
    for thread in (project_thread, typed_thread, bare_thread):
        journal.append_message(
            str(thread), {"message_id": ITEM_UID, "role": "user", "content": "hi"}, parent_id=None
        )

    class BackfillSpine(FakeSpine):
        async def backfill_projects(self, request):
            self.requests.append(request)
            if self.fail_create:
                raise SpineTransportError
            return ProjectBackfillResponse(updated=2)

    spine = BackfillSpine()
    service = ExtractionService(
        journal=journal, agent=None, spine=spine, principal_id="owner", machine_id="mac"
    )
    await service.backfill_projects()
    [request] = spine.requests
    assert request.principal_id == "owner"
    assert {(t.thread_id, t.project_key) for t in request.threads} == {
        (project_thread, str(root)),
        (typed_thread, "old/typed-project"),
    }

    older = BackfillSpine(fail_create=True)
    await ExtractionService(
        journal=journal, agent=None, spine=older, principal_id="owner", machine_id="mac"
    ).backfill_projects()
    assert len(older.requests) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_archive_waits_for_memory_and_keeps_a_timed_out_tail(tmp_path):
    """A-033 and A-079 keep a slow archive retryable without running the host model."""
    import httpx

    from harness.spine_client import SpineClient, SpineTimeoutError

    thread = uuid4()
    journal = _journal(tmp_path, str(thread), datetime.now(UTC))
    requests = []

    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout("slow extractor", request=request)

    async with SpineClient(
        "http://memory", "test", transport=httpx.MockTransport(timeout)
    ) as client:
        service = ExtractionService(
            journal=journal, agent=None, spine=client, principal_id="owner", machine_id="mac"
        )
        with pytest.raises(SpineTimeoutError):
            await service.archive(thread)
    assert requests[0].url.path == "/v1/conversation-extractions"
    assert requests[0].extensions["timeout"]["read"] >= 360
    assert journal.extracted_tail(str(thread)) is None


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_idle_relay_submits_only_the_retained_branch_after_a_rewind(tmp_path):
    """A-033 and A-057 apply the stored transcript's idle rule when backup is off."""
    thread = uuid4()
    now = datetime.now(UTC)
    stamp = now - timedelta(days=3)
    journal = TranscriptJournal(tmp_path, clock=lambda: stamp)
    journal.append_message(
        str(thread), dict(message_id="root", role="user", content="Retained."), parent_id=None
    )
    stamp = now
    journal.append_message(
        str(thread),
        dict(message_id="withdrawn", role="assistant", content="Withdrawn."),
        parent_id="root",
    )
    journal.rewind(str(thread), "root")
    cutoff = now - timedelta(days=1)
    assert journal.idle_thread_ids(cutoff) == [str(thread)]
    fake = FakeSpine()
    service = ExtractionService(
        journal=journal, agent=None, spine=fake, principal_id="local", machine_id="mac"
    )
    result = await service.archive(thread, reason="idle", cutoff=cutoff)
    assert [m.id for m in fake.requests[0].messages] == ["root"]
    assert not result.final_post


@pytest.mark.asyncio
@pytest.mark.usefixtures("memory_package")
async def test_daemon_archive_names_a_missing_memory_key(tmp_path):
    """A-033 gives the owner the missing setting and leaves archive eligible."""
    import httpx

    from harness.config import HarnessSettings
    from harness.daemon import create_dev_app
    from harness.spine_client import SpineClient

    thread = uuid4()
    journal = _journal(tmp_path / "journal", str(thread), NOW)

    def missing(req):
        return httpx.Response(
            503,
            json=dict(
                status=503,
                title="Unavailable",
                detail="Memory extraction needs SPINE_OPENAI_API_KEY.",
            ),
        )

    settings = HarnessSettings(
        _env_file=None,
        osimos_home=tmp_path / "data",
        spine_url="http://memory",
        spine_token="fixture",
        principal_id="local",
    )
    async with SpineClient(
        "http://memory", "fixture", transport=httpx.MockTransport(missing)
    ) as memory:
        app = create_dev_app(settings=settings, spine=memory, transcript_journal=journal)
        async with httpx.AsyncClient(
            base_url="http://host", transport=httpx.ASGITransport(app=app)
        ) as host:
            r = await host.post(f"/v1/threads/{thread}/archive")
            assert (
                r.status_code == 503
                and r.json()["detail"]
                == "Memory's model key is not set. Set SPINE_OPENAI_API_KEY in Memory."
            )
    assert journal.extracted_tail(str(thread)) is None
