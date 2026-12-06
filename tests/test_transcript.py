from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import stat
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.messages import (
    BinaryContent,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)

import harness.transcript as transcript_module
from harness.envelope import (
    Envelope,
    EnvelopeFactory,
    ImageInput,
    MessageType,
    StopReason,
    ThreadSnapshotResponsePayload,
)
from harness.jobs import JobScheduler
from harness.model_policy import ModelCatalogUnavailable, ThreadModelResolution
from harness.run_loop import RunLoop
from harness.run_protocol import RunEmitter, TurnOutcome, UsageSnapshot
from harness.transcript import (
    DamagedConversation,
    JournalCloudRecord,
    TranscriptJournal,
    TranscriptJournalUnavailable,
)


def ulid(number: int) -> str:
    return f"{number:026d}"


def png_input(data: bytes = b"\x89PNG\r\n\x1a\nowner-image") -> ImageInput:
    return ImageInput(
        kind="image",
        media_type="image/png",
        data_base64=base64.b64encode(data).decode("ascii"),
    )


@dataclass
class Ids:
    value: int = 100

    def next(self) -> str:
        self.value += 1
        return ulid(self.value)


@dataclass
class Sink:
    messages: list[Envelope] = field(default_factory=list)

    async def __call__(self, message: Envelope) -> None:
        self.messages.append(message)


class RecordingRunner:
    def __init__(self) -> None:
        self.histories: list[tuple[object, ...]] = []

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        del thread_id, prompt, model_resolution
        self.histories.append(tuple(message_history))
        await emit.text("durable answer")
        await emit.thinking("durable thought")
        await emit.event({"event_kind": "tool_result", "ok": True})
        return TurnOutcome(
            StopReason.END_TURN,
            (*message_history, "complete"),
            UsageSnapshot(requests=1, input_tokens=4, output_tokens=2),
            cacheable_prefix_tokens=6,
        )


class BlockingRunner:
    def __init__(self) -> None:
        self.first_started = asyncio.Event()
        self.release_first = asyncio.Event()

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        del thread_id, emit, model_resolution
        if prompt == "first":
            self.first_started.set()
            await self.release_first.wait()
        return TurnOutcome(StopReason.END_TURN, (*message_history, prompt))


class NeverRunner:
    def __init__(self) -> None:
        self.called = False

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        del thread_id, prompt, message_history, emit, model_resolution
        self.called = True
        raise AssertionError("runner must not start after a transcript failure")


class CatchingRunner:
    def __init__(self) -> None:
        self.first_started = asyncio.Event()
        self.release_first = asyncio.Event()
        self.prompts: list[str] = []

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
        self.prompts.append(prompt)
        if prompt == "first":
            self.first_started.set()
            await self.release_first.wait()
            try:
                await emit.text("capture will fail")
            except RuntimeError:
                pass
        return TurnOutcome(StopReason.END_TURN, (*message_history, prompt))


class PromptOrderRunner:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
    ) -> TurnOutcome:
        del thread_id, emit, model_resolution
        self.prompts.append(prompt)
        return TurnOutcome(StopReason.END_TURN, (*message_history, prompt))


class Resolver:
    def __init__(self) -> None:
        self.initial = ThreadModelResolution(
            model="openrouter:vendor/initial",
            context_tokens=64_000,
            policy="pinned:openrouter:vendor/initial",
        )
        self.changed = ThreadModelResolution(
            model="openrouter:vendor/changed",
            context_tokens=128_000,
            policy="human_command",
        )

    async def resolve(self, thread_id: str) -> ThreadModelResolution:
        del thread_id
        return self.initial

    async def resolve_named(self, thread_id: str, model: str) -> ThreadModelResolution:
        del thread_id
        assert model == self.changed.model
        return self.changed


class FailingResolver(Resolver):
    async def resolve(self, thread_id: str) -> ThreadModelResolution:
        del thread_id
        raise RuntimeError("model resolution failed")


class BlockingFirstResolver(Resolver):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0
        self.first_started = asyncio.Event()
        self.release_first = asyncio.Event()

    async def resolve(self, thread_id: str) -> ThreadModelResolution:
        del thread_id
        self.calls += 1
        if self.calls == 1:
            self.first_started.set()
            await self.release_first.wait()
        return self.initial


def factory(ids: Ids) -> EnvelopeFactory:
    return EnvelopeFactory(
        machine_id="machine-1",
        agent_id="agent-1",
        id_factory=ids.next,
        clock=lambda: datetime(2026, 8, 2, 12, tzinfo=UTC),
    )


def records(journal: TranscriptJournal, thread_id: str) -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in journal.path_for_thread(thread_id).read_text(encoding="utf-8").splitlines()
    ]


def test_journal_is_private_append_only_and_path_safe(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that journal is private append only and path safe; this
    prevents drift in the private append-only journal contract.
    """
    root = tmp_path / "state" / "transcripts"
    thread_id = "../../not-a-path"
    journal = TranscriptJournal(
        root,
        clock=lambda: datetime(2026, 8, 2, 10, tzinfo=UTC),
    )
    message = {
        "message_id": ulid(1),
        "run_id": ulid(2),
        "role": "user",
        "content": "hello λ",
        "state": "queued",
    }
    journal.append_message(thread_id, message, parent_id=None)
    event = factory(Ids()).create(
        MessageType.ERROR,
        {"code": "example"},
        thread_id=thread_id,
    )
    journal.append_event(thread_id, event)

    reopened = TranscriptJournal(root)
    reopened.append_message(thread_id, {**message, "state": "end_turn"}, parent_id=None)

    path = journal.path_for_thread(thread_id)
    rows = records(journal, thread_id)
    assert path.parent == root.resolve()
    assert list(root.glob("*.jsonl")) == [path]
    assert [row["record_type"] for row in rows] == ["message", "event", "message"]
    assert rows[0]["message"]["content"] == "hello λ"  # type: ignore[index]
    assert rows[0]["message"]["parentId"] is None  # type: ignore[index]
    assert rows[1]["event"]["type"] == "error"  # type: ignore[index]
    assert path.read_bytes().endswith(b"\n")
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_reopened_journal_projects_old_and_new_turn_authors(tmp_path):
    """ADR-016 preserves each turn's recorded author in the reopened conversation."""
    journal = TranscriptJournal(tmp_path)
    thread = "mixed-authors"
    ids = Ids()
    parent = None
    for agent in ("nocturne", "osimos"):
        prompt, run = ids.next(), ids.next()
        journal.append_message(
            thread, {"message_id": prompt, "role": "user", "content": "hello"}, parent_id=parent
        )
        journal.append_message(
            thread,
            {"message_id": run, "run_id": run, "role": "assistant", "content": "hello back"},
            parent_id=prompt,
        )
        event = EnvelopeFactory(machine_id="machine", agent_id=agent, id_factory=ids.next).create(
            MessageType.RUN_STARTED, {"run_id": run, "prompt_id": prompt}, thread_id=thread
        )
        journal.append_event(thread, event)
        parent = run
    reader = RunLoop(
        RecordingRunner(), factory(ids), transcript_journal=TranscriptJournal(tmp_path)
    )
    sink = Sink()
    await reader.request_snapshot(thread, sink)
    await wait_for_type(sink, MessageType.THREAD_SNAPSHOT, 1)
    messages = sink.messages[0].payload.messages
    assert [m.get("agent_id") for m in messages if m["role"] == "assistant"] == [
        "nocturne",
        "osimos",
    ]
    assert all("agent_id" not in m for m in messages if m["role"] == "user")


def test_image_attachment_is_exact_once_while_every_message_revision_stays_compact(
    tmp_path: Path,
) -> None:
    """A-052 is defended by storing exact image bytes in one immutable attachment row while
    every user-state revision keeps only the compact view; this bounds journal amplification.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    thread_id = "thread-image"
    prompt_id = ulid(1)
    image = png_input()

    view = journal.append_image_attachment(thread_id, prompt_id, image)
    assert journal.append_image_attachment(thread_id, prompt_id, image) == view
    with pytest.raises(TranscriptJournalUnavailable, match="changes image attachment"):
        journal.append_image_attachment(
            thread_id,
            prompt_id,
            png_input(b"\x89PNG\r\n\x1a\ndifferent-image"),
        )
    compact = {
        "message_id": prompt_id,
        "run_id": ulid(2),
        "role": "user",
        "content": "Inspect this",
        "state": "queued",
        "image": view.model_dump(mode="json"),
    }
    journal.append_message(thread_id, compact, parent_id=None)
    journal.append_message(
        thread_id,
        {**compact, "state": "end_turn", "model_visible": True},
        parent_id=None,
    )

    rows = records(journal, thread_id)
    attachment_rows = [row for row in rows if row["record_type"] == "attachment"]
    message_rows = [row for row in rows if row["record_type"] == "message"]
    assert len(attachment_rows) == 1
    assert attachment_rows[0]["image"]["data_base64"] == image.data_base64  # type: ignore[index]
    assert all("data_base64" not in json.dumps(row) for row in message_rows)
    restored = journal.read_image_attachment(thread_id, prompt_id)
    assert restored is not None
    assert restored.data == image.decoded_bytes()
    assert restored.view == view


@pytest.mark.parametrize("conflicting", [False, True])
def test_two_journals_atomically_keep_one_attachment_per_prompt(
    tmp_path: Path,
    conflicting: bool,
) -> None:
    """A-052 is defended by holding the file lock across attachment compare and append; this
    prevents two daemon instances from duplicating or racing one prompt attachment. M3GD /
    SPEC B.6 r14: exercised refusal: "Conversation journal for thread {thread_id} changes
    image attachment {prompt_id}. Restore the journal from a verified backup before starting
    Osimos.".
    """
    first_locked = threading.Event()
    release_first = threading.Event()
    second_opened = threading.Event()

    class PausingJournal(TranscriptJournal):
        def _append_encoded_locked(self, descriptor: int, encoded: bytes) -> None:
            first_locked.set()
            if not release_first.wait(2):
                raise TimeoutError("attachment race test did not release the first writer")
            super()._append_encoded_locked(descriptor, encoded)

    class ObservedJournal(TranscriptJournal):
        def _open_append_descriptor(self, thread_id: str) -> int:
            descriptor = super()._open_append_descriptor(thread_id)
            second_opened.set()
            return descriptor

    root = tmp_path / "transcripts"
    first = PausingJournal(root)
    second = ObservedJournal(root)
    thread_id = "thread-image-race"
    prompt_id = ulid(1)
    first_image = png_input(b"\x89PNG\r\n\x1a\nfirst")
    second_image = png_input(b"\x89PNG\r\n\x1a\nsecond") if conflicting else first_image

    with ThreadPoolExecutor(max_workers=2) as workers:
        first_result = workers.submit(
            first.append_image_attachment,
            thread_id,
            prompt_id,
            first_image,
        )
        assert first_locked.wait(2)
        second_result = workers.submit(
            second.append_image_attachment,
            thread_id,
            prompt_id,
            second_image,
        )
        assert second_opened.wait(2)
        assert not second_result.done()
        release_first.set()
        assert first_result.result(timeout=2) == first_image.view()
        if conflicting:
            with pytest.raises(TranscriptJournalUnavailable, match="changes image attachment"):
                second_result.result(timeout=2)
        else:
            assert second_result.result(timeout=2) == first_image.view()

    rows = records(first, thread_id)
    attachment_rows = [row for row in rows if row["record_type"] == "attachment"]
    assert len(attachment_rows) == 1
    restored = TranscriptJournal(root).read_image_attachment(thread_id, prompt_id)
    assert restored is not None
    assert restored.data == first_image.decoded_bytes()


@pytest.mark.parametrize("damage", ["missing", "digest"])
def test_image_hydration_fails_closed_on_missing_or_digest_mismatched_attachment(
    tmp_path: Path,
    damage: str,
) -> None:
    """A-052 is defended by failing image hydration on missing bytes or a mismatched digest; this
    prevents compact metadata from standing in for unverified provider history. M3GD / SPEC
    B.6 r14: exercised refusals: "Conversation journal for thread {thread_id or 'unknown'}
    cannot match image attachment {message_id} to its compact view. Restore the journal from a
    verified backup before starting Osimos."; "Conversation journal for thread {thread_id}
    has a digest-mismatched image attachment {prompt_id}. Restore the journal from a verified
    backup before starting Osimos.".
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    thread_id = "thread-image"
    prompt_id = ulid(1)
    image = png_input()
    view = image.view()
    if damage == "digest":
        journal.append_image_attachment(thread_id, prompt_id, image)
    journal.append_message(
        thread_id,
        {
            "message_id": prompt_id,
            "run_id": ulid(2),
            "role": "user",
            "content": "Inspect this",
            "state": "end_turn",
            "model_visible": True,
            "image": view.model_dump(mode="json"),
        },
        parent_id=None,
    )

    if damage == "digest":
        rows = records(journal, thread_id)
        rows[0]["image"]["sha256"] = "0" * 64  # type: ignore[index]
        journal.path_for_thread(thread_id).write_text(
            "".join(f"{json.dumps(row)}\n" for row in rows),
            encoding="utf-8",
        )
    with pytest.raises(TranscriptJournalUnavailable, match="image|attachment"):
        journal.hydrate_threads()


def test_journal_refuses_a_git_worktree_root(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that journal refuses a git worktree root; this prevents
    drift in the private append-only journal contract. M3GD / SPEC B.6 r14: exercised refusal:
    "transcript root must not live inside a git worktree".
    """
    (tmp_path / ".git").mkdir()

    with pytest.raises(ValueError, match="must not live inside a git worktree"):
        TranscriptJournal(tmp_path / "state" / "transcripts")


def test_journal_refuses_a_symlinked_thread_file(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that journal refuses a symlinked thread file; this
    prevents drift in the private append-only journal contract. M3GD / SPEC B.6 r14: exercised
    refusal: "transcript path must be a regular file".
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    target = tmp_path / "target.txt"
    target.write_text("do not touch", encoding="utf-8")
    journal.path_for_thread("thread-1").symlink_to(target)

    with pytest.raises(ValueError, match="must be a regular file"):
        journal.append_message(
            "thread-1",
            {"message_id": ulid(1), "role": "user"},
            parent_id=None,
        )

    assert target.read_text(encoding="utf-8") == "do not touch"


def test_journal_refuses_root_replaced_by_a_directory_symlink(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that journal refuses root replaced by a directory
    symlink; this prevents drift in the private append-only journal contract.
    """
    root = tmp_path / "transcripts"
    journal = TranscriptJournal(root)
    target = tmp_path / "target-worktree"
    (target / ".git").mkdir(parents=True)
    root.rmdir()
    root.symlink_to(target, target_is_directory=True)

    with pytest.raises(ValueError, match="root must be a real directory"):
        journal.append_message(
            "thread-1",
            {"message_id": ulid(1), "role": "user"},
            parent_id=None,
        )

    assert list(target.glob("*.jsonl")) == []


def test_preflight_refuses_a_preexisting_symlinked_root(tmp_path: Path) -> None:
    """ADR-016 requires the journal root itself to remain private and path safe; this prevents
    the startup preflight from changing permissions or writing through a directory symlink.
    M3GD / SPEC B.6 r14: exercised refusals: "Conversation journal is not writable at
    {self._root}. Fix that directory's permissions, then run `osimos up` again.";
    "transcript root must be a real directory".
    """
    root = tmp_path / "transcripts"
    target = tmp_path / "outside"
    target.mkdir(mode=0o755)
    root.symlink_to(target, target_is_directory=True)

    with pytest.raises(TranscriptJournalUnavailable, match="not writable"):
        TranscriptJournal(root)

    assert stat.S_IMODE(target.stat().st_mode) == 0o755
    assert list(target.iterdir()) == []


def test_failed_partial_append_is_rolled_back(tmp_path: Path, monkeypatch) -> None:
    """ADR-016 is defended by verifying that failed partial append is rolled back; this
    prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    real_write = transcript_module.os.write
    calls = 0

    def fail_after_partial(descriptor: int, value: bytes | memoryview) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            return real_write(descriptor, value[: max(1, len(value) // 2)])
        raise OSError("disk full")

    monkeypatch.setattr(transcript_module.os, "write", fail_after_partial)
    with pytest.raises(OSError, match="disk full"):
        journal.append_message(
            "thread-1",
            {"message_id": ulid(1), "role": "user"},
            parent_id=None,
        )
    monkeypatch.setattr(transcript_module.os, "write", real_write)

    path = journal.path_for_thread("thread-1")
    assert path.read_bytes() == b""
    journal.append_message(
        "thread-1",
        {"message_id": ulid(1), "role": "user"},
        parent_id=None,
    )
    assert len(records(journal, "thread-1")) == 1


def test_startup_preflight_fsyncs_and_removes_its_probe(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """F030 and ADR-016 require a reversible write and fsync probe before healthy startup;
    this proves the mandatory journal can durably accept history without leaving residue.
    """
    real_fsync = transcript_module.os.fsync
    synced_modes: list[int] = []

    def recording_fsync(descriptor: int) -> None:
        synced_modes.append(os.fstat(descriptor).st_mode)
        real_fsync(descriptor)

    monkeypatch.setattr(transcript_module.os, "fsync", recording_fsync)
    journal = TranscriptJournal(tmp_path / "transcripts")

    assert len(synced_modes) == 2
    assert any(stat.S_ISREG(mode) for mode in synced_modes)
    assert any(stat.S_ISDIR(mode) for mode in synced_modes)
    assert list(journal.root.iterdir()) == []


@pytest.mark.parametrize("mode", [0o500, 0o300])
def test_startup_preflight_refuses_a_read_only_journal_with_plain_remedy(
    tmp_path: Path,
    mode: int,
) -> None:
    """F030, v2.39, and B.6 rule 12 require startup to fail before serving when the journal is
    read only; this prevents accepting a conversation whose history cannot be written. M3GD /
    SPEC B.6 r14: exercised refusals: "transcript root is not owner-writable" and
    "Conversation journal cannot be read or searched at".
    """
    root = tmp_path / "transcripts"
    root.mkdir(mode=mode)
    try:
        with pytest.raises(TranscriptJournalUnavailable) as raised:
            TranscriptJournal(root)
    finally:
        root.chmod(0o700)

    assert ("cannot be read" if mode == 0o300 else "is not writable") in str(raised.value)
    assert "Fix that directory's permissions" in str(raised.value)
    assert "`osimos up`" in str(raised.value)
    assert list(root.iterdir()) == []


def test_preexisting_incomplete_tail_is_separated_from_new_records(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that preexisting incomplete tail is separated from new
    records; this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    path = journal.path_for_thread("thread-1")
    path.write_bytes(b'{"incomplete":')

    journal.append_message(
        "thread-1",
        {"message_id": ulid(1), "role": "user"},
        parent_id=None,
    )

    assert json.loads(path.read_bytes())["record_type"] == "message"
    (fragment,) = path.parent.glob("*.incomplete-*")
    assert fragment.read_bytes() == b'{"incomplete":'


def test_restart_scans_past_an_incomplete_tail_to_the_last_valid_message(
    tmp_path: Path,
) -> None:
    """ADR-016 is defended by verifying that restart scans past an incomplete tail to the last
    valid message; this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message(
        "thread-1",
        {"message_id": ulid(1), "role": "user"},
        parent_id=None,
    )
    path = journal.path_for_thread("thread-1")
    with path.open("ab") as transcript:
        transcript.write(b'{"incomplete":')

    reopened = TranscriptJournal(journal.root)

    assert reopened.next_parent_id("thread-1") == ulid(1)


def test_non_tail_revisions_do_not_move_restart_continuity_backward(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that non tail revisions do not move restart continuity
    backward; this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    for number in range(1, 5):
        journal.append_message(
            "thread-1",
            {"message_id": ulid(number), "role": "user"},
            parent_id=ulid(number - 1) if number > 1 else None,
        )
    journal.append_message(
        "thread-1",
        {"message_id": ulid(100), "role": "assistant"},
        parent_id=ulid(2),
        advance_tail=False,
    )
    journal.append_message(
        "thread-1",
        {"message_id": ulid(3), "role": "user"},
        parent_id=ulid(100),
        advance_tail=False,
    )

    assert journal.next_parent_id("thread-1") == ulid(4)
    assert TranscriptJournal(journal.root).next_parent_id("thread-1") == ulid(4)
    assert records(journal, "thread-1")[-1]["tail_message_id"] == ulid(4)


@pytest.mark.asyncio
async def test_startup_hydrates_every_journal_thread(tmp_path: Path) -> None:
    """F030 requires every catalogued transcript to come from the journal after restart; this
    prevents the selected browser thread from being the only conversation that survives.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    expected: dict[str, list[dict[str, object]]] = {}
    for offset, thread_id in enumerate(("thread-one", "thread-two"), start=1):
        prompt_id = ulid(offset * 10)
        run_id = ulid(offset * 10 + 1)
        user = {
            "message_id": prompt_id,
            "run_id": run_id,
            "role": "user",
            "content": f"prompt {offset}",
            "state": "end_turn",
        }
        assistant = {
            "message_id": run_id,
            "run_id": run_id,
            "role": "assistant",
            "content": f"answer {offset}",
            "thinking": "",
            "events": [],
            "partial": False,
        }
        journal.append_message(thread_id, user, parent_id=None)
        journal.append_message(thread_id, assistant, parent_id=prompt_id)
        expected[thread_id] = [
            {**user, "parentId": None},
            {**assistant, "parentId": prompt_id},
        ]

    loop = RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    for thread_id, messages in expected.items():
        sink = Sink()
        await loop.request_snapshot(thread_id, sink)
        snapshot = sink.messages[0].payload
        assert isinstance(snapshot, ThreadSnapshotResponsePayload)
        assert snapshot.messages == messages
        assert snapshot.active_run is None
        assert snapshot.project_key is None
    await loop.close()


def test_explicit_archive_survives_restart_without_hiding_idle_extractions(tmp_path: Path) -> None:
    """SPEC D.2 / FL-124: archive hides navigation, preserves history, and a new prompt reopens."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    message = {
        "message_id": ulid(1),
        "run_id": ulid(2),
        "role": "user",
        "content": "Keep this conversation",
        "state": "end_turn",
    }
    journal.append_message("thread-1", message, parent_id=None)
    journal.append_extraction(
        "thread-1",
        tail_message_id=ulid(1),
        working_summary="",
        open_loops=[],
        item_uids=[],
    )
    assert journal.catalog()[0].archived is False
    journal.append_archive("thread-1")
    restored = TranscriptJournal(journal.root)
    assert restored.catalog()[0].archived is True
    assert len(restored.read_messages("thread-1")) == 1
    restored.append_message(
        "thread-1",
        {**message, "message_id": ulid(3), "run_id": ulid(4)},
        parent_id=ulid(1),
    )
    assert restored.catalog()[0].archived is False
    assert len(restored.read_messages("thread-1")) == 2


def test_catalog_title_skips_slash_commands(tmp_path: Path) -> None:
    """SPEC D.2 082: a thread is named by its first ordinary prompt, never a command line."""

    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message(
        "thread-titled",
        {"message_id": ulid(1), "role": "user", "content": "/model openai/gpt-4.1-mini"},
        parent_id=None,
    )
    assert journal.catalog()[0].title == "New thread"
    journal.append_message(
        "thread-titled",
        {"message_id": ulid(2), "role": "user", "content": "Fix the flaky test."},
        parent_id=ulid(1),
    )
    assert journal.catalog()[0].title == "Fix the flaky test."


def test_catalog_projects_one_unresolved_proposal_for_the_global_deck(tmp_path: Path) -> None:
    """M3DK keeps the Deck global after restart without inventing a second proposal store. [SPEC
    D.2 082]
    """

    journal = TranscriptJournal(tmp_path / "transcripts")
    prompt_id = ulid(1)
    run_id = ulid(2)
    journal.append_message(
        "thread-deck",
        {
            "message_id": prompt_id,
            "run_id": run_id,
            "role": "user",
            "content": "Is it ready?",
            "state": "end_turn",
        },
        parent_id=None,
    )
    journal.append_message(
        "thread-deck",
        {
            "message_id": run_id,
            "run_id": run_id,
            "role": "assistant",
            "content": "Ready.",
            "thinking": "",
            "events": [
                {
                    "event_kind": "proposed_response",
                    "proposal_run_id": run_id,
                    "primary": "Ship it.",
                    "alternatives": ["Show proof."],
                    "created_at": "2026-08-28T12:00:00+00:00",
                }
            ],
            "partial": False,
        },
        parent_id=prompt_id,
    )

    assert journal.catalog()[0].proposed_response == {
        "proposal_run_id": run_id,
        "primary": "Ship it.",
        "alternatives": ["Show proof."],
        "created_at": "2026-08-28T12:00:00+00:00",
        "assistant_text": "Ready.",
    }

    journal.append_message(
        "thread-deck",
        {
            "message_id": ulid(3),
            "run_id": ulid(4),
            "role": "user",
            "content": "Ship it.",
            "state": "end_turn",
            "proposed_response": {"proposal_run_id": run_id},
        },
        parent_id=run_id,
    )
    assert journal.catalog()[0].proposed_response is None


@pytest.mark.asyncio
async def test_project_context_only_thread_hydrates_before_its_first_prompt(tmp_path: Path) -> None:
    """F028, ADR-005, ADR-023, and B.6 r12 require project identity to survive restart from
    the journal; this prevents a pristine project thread from falling back to legacy None.
    """

    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_thread_context("thread-project", "build-test/api")

    hydrated = journal.hydrate_threads()
    assert len(hydrated) == 1
    assert hydrated[0].messages == ()
    assert hydrated[0].project_key == "build-test/api"
    assert TranscriptJournal(journal.root).catalog()[0].title == "New thread"

    restarted = RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    sink = Sink()
    await restarted.request_snapshot("thread-project", sink)
    snapshot = sink.messages[0].payload
    assert isinstance(snapshot, ThreadSnapshotResponsePayload)
    assert snapshot.project_key == "build-test/api"
    assert restarted.project_key("thread-project") == "build-test/api"
    await restarted.close()


@pytest.mark.asyncio
async def test_successful_image_turn_rehydrates_binary_content_in_text_then_image_order(
    tmp_path: Path,
) -> None:
    """A-052 is defended by rebuilding successful image provider history from journal bytes;
    this preserves the exact text-then-BinaryContent turn across restart.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    thread_id = "thread-image"
    prompt_id = ulid(1)
    run_id = ulid(2)
    image = png_input()
    view = journal.append_image_attachment(thread_id, prompt_id, image)
    journal.append_message(
        thread_id,
        {
            "message_id": prompt_id,
            "run_id": run_id,
            "role": "user",
            "content": "What is shown?",
            "state": "end_turn",
            "model_visible": True,
            "image": view.model_dump(mode="json"),
        },
        parent_id=None,
    )
    journal.append_message(
        thread_id,
        {
            "message_id": run_id,
            "run_id": run_id,
            "role": "assistant",
            "content": "A screenshot.",
            "thinking": "",
            "events": [],
            "partial": False,
        },
        parent_id=prompt_id,
    )
    runner = RecordingRunner()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=TranscriptJournal(journal.root))
    sink = Sink()

    await loop.submit(
        thread_id=thread_id,
        prompt_id=ulid(3),
        prompt="Continue",
        sink=sink,
    )
    await wait_for_done(sink, 1)

    request = runner.histories[0][0]
    assert isinstance(request, ModelRequest)
    part = request.parts[0]
    assert isinstance(part, UserPromptPart)
    assert isinstance(part.content, list)
    assert part.content[0] == "What is shown?"
    assert isinstance(part.content[1], BinaryContent)
    assert part.content[1].data == image.decoded_bytes()
    assert part.content[1].media_type == "image/png"
    await loop.close()


def test_journal_refuses_a_thread_that_changes_project_context(tmp_path: Path) -> None:
    """F028 and SPEC C.4 require project to remain part of immutable thread identity; this
    prevents contradictory journal rows from choosing a project by append order. M3GD / SPEC
    B.6 r14: exercised refusal: "Conversation journal for thread {candidate} changes project
    context. Restore the journal from a verified backup before starting Osimos.".
    """

    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_thread_context("thread-project", "build-test")
    journal.append_thread_context("thread-project", "another-project")

    with pytest.raises(TranscriptJournalUnavailable, match="changes project context"):
        journal.hydrate_threads()


def test_startup_refuses_unrecoverable_parent_history(tmp_path: Path) -> None:
    """ADR-016 and v2.39 make history mandatory and fail closed on unrecoverable gaps; this
    prevents a damaged transcript from silently becoming an apparently empty conversation.
    M3GD / SPEC B.6 r14: exercised refusal: "Conversation journal for thread {thread_id} is
    missing a parent message. Restore the journal from a verified backup before starting
    Osimos.".
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message(
        "thread-1",
        {"message_id": ulid(2), "role": "assistant", "partial": True},
        parent_id=ulid(1),
    )

    RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    with pytest.raises(TranscriptJournalUnavailable, match="missing a parent message"):
        journal.hydrate_threads()
    assert journal.catalog()[0].damage


@pytest.mark.parametrize("damage", ["torn-tail", "binary-tail", "cut-middle", "non-text", "array"])
def test_startup_catalog_survives_an_unreadable_journal_row(tmp_path, damage):
    """A-121: one interrupted save must leave other conversations available at startup."""
    journal = TranscriptJournal(tmp_path / "journals")
    for thread in ("orchard", "garden"):
        journal.append_message(
            thread, {"message_id": "root", "role": "user", "content": thread}, parent_id=None
        )
    journal.append_message(
        "orchard", {"message_id": "reply", "role": "assistant", "content": "Pear"}, parent_id="root"
    )
    path = journal.path_for_thread("orchard")
    root, reply = path.read_bytes().splitlines(keepends=True)
    if damage in ("torn-tail", "binary-tail"):
        raw = root + (reply[: len(reply) // 2] if damage == "torn-tail" else b"\xff\x00")
    elif damage == "cut-middle":
        journal.append_archive("orchard")
        archive = path.read_bytes().splitlines(keepends=True)[-1]
        raw = root + reply[: len(reply) // 2] + b"\n" + archive
    else:
        raw = root + (b"[]\n" if damage == "array" else b"\xff\xfe\x80\n") + reply
    path.write_bytes(raw)

    restarted = TranscriptJournal(journal.root)
    restarted.hydrate_threads(isolate_damage=True)
    entries = {entry.thread_id: entry for entry in restarted.catalog()}
    assert entries["garden"].title == "garden"
    assert not entries["garden"].damage
    assert entries["orchard"].title == "orchard"
    if damage in ("torn-tail", "binary-tail"):
        assert not entries["orchard"].damage
        assert entries["orchard"].recovered_save
        assert [m["message_id"] for m in restarted.current_thread("orchard").messages] == ["root"]
        (fragment,) = path.parent.glob(f"{path.name}.incomplete-*")
        assert path.read_bytes() == root
        assert fragment.read_bytes() == raw[len(root) :]
        exported = restarted.cloud_records()
        restored = TranscriptJournal(tmp_path / "restore")
        restored.restore_cloud_records(exported)
        assert restored.path_for_thread("orchard").read_bytes() == root
        assert restored.cloud_records() == exported
        assert not list(restored.root.glob("*.incomplete-*"))
    else:
        assert entries["orchard"].damage
        with pytest.raises(
            TranscriptJournalUnavailable, match="Conversation journal contains an unreadable row."
        ):
            restarted.hydrate_threads()
        with pytest.raises(DamagedConversation):
            restarted.append_archive("orchard")
        assert path.read_bytes() == raw


@pytest.mark.parametrize("ending", ["valid-no-newline", "unfinished"])
def test_verified_rows_reach_every_reader_after_the_next_save_and_restart(tmp_path, ending):
    """A-121: recovery must retain the saved bindings and history used outside the chat."""
    from harness.visualization import agent_profile, work_observation

    journal = TranscriptJournal(tmp_path / "journals")
    tid = "orchard"
    workspace = tmp_path / "project"
    workspace.mkdir()
    journal.append_thread_context(
        tid, str(workspace), workspace_root=str(workspace), current_location=str(workspace)
    )
    journal.append_message(
        tid,
        {"message_id": "root", "role": "user", "content": "Orchard", "run_id": "run"},
        parent_id=None,
    )
    prompt = journal.bind_front_prompt(tid, "local", "window", "native")
    journal.bind_subscription(tid, {"provider": "test"})
    journal.append_compaction_policy(tid, {"strategy": "drop"})
    journal.append_compaction_record(tid, {"facts": []})
    journal.append_plan_compaction(tid, plan="saved")
    path = journal.path_for_thread(tid)
    valid = path.read_bytes()
    path.write_bytes(valid[:-1] if ending == "valid-no-newline" else valid + b'{"text":"\xe2\x82')

    restarted = TranscriptJournal(journal.root)
    restarted.hydrate_threads(isolate_damage=True)
    assert path.read_bytes() == valid
    incident = restarted.catalog()[0].recovered_save
    assert bool(incident) == (ending == "unfinished")
    restarted.append_message(
        tid, {"message_id": "next", "role": "user", "content": "Pear"}, parent_id="root"
    )
    journal = TranscriptJournal(journal.root)
    assert journal.catalog()[0].recovered_save == incident
    assert journal.front_prompts(tid) == {"native": prompt}
    assert journal.front_thread(tid, "local") == "window"
    assert journal.subscription_binding(tid)["provider"] == "test"
    assert journal.compaction_records(tid)[0]["facts"] == []
    assert journal.compaction_policy(tid) == {"strategy": "drop"}
    assert journal.plan_compaction(tid)["plan"] == "saved"
    assert [m["message_id"] for m in journal.read_messages(tid)] == ["root", "next"]
    assert journal.next_parent_id(tid) == "next"
    assert work_observation(journal, tmp_path, workspace)["agents"][0]["thread_id"] == tid
    folds = {}
    agent_profile(journal, tmp_path, folds, tid)
    assert folds[tid]["tasks"]["run"] == "Orchard"


@pytest.mark.parametrize(
    "line",
    [
        {"captured_at": "not-a-timestamp"},
        {"thread_id": "orchard"},
        {"record_type": "message"},
        {"thread_id": "orchard", "record_type": "compaction_history"},
        {"thread_id": "orchard", "record_type": "message", "message": None},
        {"thread_id": "orchard", "record_type": "thread_archive", "captured_at": "bad"},
        123,
        "text",
    ],
)
@pytest.mark.parametrize("delimiter", [b"", b"\n"])
def test_invalid_record_stays_local_to_its_file(tmp_path, line, delimiter):
    """A-121: distinguish incomplete saves from damaged completed records before startup."""
    tail = json.dumps(line).encode() + delimiter
    for catalog_first in (False, True):
        journal = TranscriptJournal(
            tmp_path / ("catalog-first" if catalog_first else "hydrate-first")
        )
        for tid in ("orchard", "garden"):
            journal.append_message(
                tid, {"message_id": "root", "role": "user", "content": tid}, parent_id=None
            )
        path = journal.path_for_thread("orchard")
        prefix = path.read_bytes()
        path.write_bytes(prefix + tail)
        journal = TranscriptJournal(path.parent)
        if not catalog_first:
            hydrated = journal.hydrate_threads(isolate_damage=True)
            assert {t.thread_id for t in hydrated} == (
                {"garden"} if delimiter else {"garden", "orchard"}
            )
        entries = {e.thread_id: e for e in journal.catalog()}
        assert not entries["garden"].damage
        assert bool(entries["orchard"].damage) == bool(delimiter)
        assert bool(entries["orchard"].recovered_save) == (not delimiter)
        assert path.read_bytes() == (prefix + tail if delimiter else prefix)
        if not delimiter:
            (fragment,) = path.parent.glob("*.incomplete-*")
            assert fragment.read_bytes() == tail


@pytest.mark.parametrize("operation", ["hydrate_threads", "catalog", "cloud_records"])
def test_unreadable_file_refuses_startup_and_partial_backup(tmp_path, operation):
    """A-121: an unreadable file has no verifiable identity to isolate or omit from backup."""
    journal = TranscriptJournal(tmp_path / "journals")
    for tid in ("orchard", "garden"):
        journal.append_message(tid, {"message_id": "root"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    path.chmod(0)
    try:
        reopened = TranscriptJournal(path.parent)
        with pytest.raises(TranscriptJournalUnavailable) as refusal:
            if operation == "hydrate_threads":
                reopened.hydrate_threads(isolate_damage=True)
            else:
                getattr(reopened, operation)()
        assert str(refusal.value) == (
            f"Conversation journal cannot read {path.name}. "
            "Fix that file, then run `osimos up` again."
        )
    finally:
        path.chmod(0o600)


@pytest.mark.parametrize("identifiable", [True, False])
def test_unexpected_projection_failure_logs_only_filename_and_type(
    tmp_path, monkeypatch, caplog, identifiable
):
    """A-121: leave a diagnostic for a projection failure without logging conversation text."""
    journal = TranscriptJournal(tmp_path / "journals")
    path = journal.path_for_thread("orchard")
    if identifiable:
        journal.append_message("orchard", {"message_id": "root"}, parent_id=None)
    else:
        path.touch()

    def broken_projection(filename, rows):
        raise AttributeError("private conversation content")

    monkeypatch.setattr(journal, "_project_rows", broken_projection)
    entries = journal.catalog()
    assert [e.thread_id for e in entries if e.damage] == (["orchard"] if identifiable else [])
    assert caplog.record_tuples == [
        ("harness.transcript", logging.WARNING, f"Cannot interpret {path.name} (AttributeError)")
    ]
    assert caplog.records[0].exc_info is None


def test_read_only_torn_journal_still_lists_its_title(tmp_path):
    """A-121: lack of write access to one journal must not prevent startup."""
    journal = TranscriptJournal(tmp_path / "journals")
    for tid in ("orchard", "garden"):
        journal.append_message(
            tid, {"message_id": "root", "role": "user", "content": tid}, parent_id=None
        )
    path = journal.path_for_thread("orchard")
    raw = path.read_bytes() + b"{"
    path.write_bytes(raw)
    path.chmod(0o400)
    with pytest.raises(TranscriptJournalUnavailable, match="Conversation journal cannot repair"):
        journal.hydrate_threads()
    assert [t.thread_id for t in journal.hydrate_threads(isolate_damage=True)] == ["garden"]
    entries = {e.thread_id: e for e in TranscriptJournal(path.parent).catalog()}
    assert entries["orchard"].damage and entries["orchard"].title == "orchard"
    assert not entries["garden"].damage and path.read_bytes() == raw
    assert stat.S_IMODE(path.stat().st_mode) == 0o400


@pytest.mark.parametrize("initial", [b"", b"\n", b'{"thread_id":'])
def test_first_write_can_be_retried_after_a_tear(tmp_path, initial):
    """A-121: an interrupted first write must not swallow the user's retry."""
    journal = TranscriptJournal(tmp_path / "journals")
    journal.append_message("garden", {"message_id": "ok"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    path.write_bytes(initial)
    assert [entry.thread_id for entry in journal.catalog()] == ["garden"]
    if initial in (b"", b"\n"):
        assert path.read_bytes() == initial
        return
    journal.append_message("orchard", {"message_id": "retry"}, parent_id=None)
    reopened = TranscriptJournal(path.parent)
    assert {t.thread_id for t in reopened.hydrate_threads(isolate_damage=True)} == {
        "garden",
        "orchard",
    }
    assert reopened.current_thread("orchard").messages[0]["message_id"] == "retry"
    (fragment,) = path.parent.glob("*.incomplete-*")
    assert fragment.read_bytes() == initial


def test_deeply_nested_damage_stays_out_of_background_and_visual_readers(tmp_path):
    """A-121: Work, Profiler and idle extraction stay available beside damaged history."""
    from harness.visualization import agent_profile, work_observation

    journal = TranscriptJournal(tmp_path / "journals")
    workspace = str(tmp_path / "project")
    journal.append_thread_context(
        "orchard", workspace, workspace_root=workspace, current_location=workspace
    )
    journal.append_message("orchard", {"message_id": "root"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    assert [
        agent["thread_id"] for agent in work_observation(journal, tmp_path, tmp_path)["agents"]
    ] == ["orchard"]
    raw = path.read_bytes() + b"[" * 2000 + b"]" * 2000 + b"\n"
    path.write_bytes(raw)
    journal = TranscriptJournal(path.parent)
    assert journal.catalog()[0].damage
    assert journal.idle_thread_ids(datetime.now(UTC)) == []
    with pytest.raises(DamagedConversation):
        journal.append_message("orchard", {"message_id": "next"}, parent_id="root")
    assert not work_observation(journal, tmp_path, tmp_path)["agents"]
    assert agent_profile(journal, tmp_path, {}, "orchard")["runs"] == []
    assert path.read_bytes() == raw


def test_image_append_repairs_an_invalid_final_record_under_its_lock(tmp_path):
    """A-052 / A-121: keep the exact image and the original unsaved bytes through a restart."""
    journal = TranscriptJournal(tmp_path / "journals")
    journal.append_message("orchard", {"message_id": "root"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    with path.open("ab") as handle:
        handle.write(b'{"record_type":"message"}')
    image = png_input()
    view = journal.append_image_attachment("orchard", "p", image)
    attachment = TranscriptJournal(path.parent).read_image_attachment("orchard", "p")
    assert attachment.view == view and attachment.data == image.decoded_bytes()
    (fragment,) = path.parent.glob("*.incomplete-*")
    assert fragment.read_bytes() == b'{"record_type":"message"}'


def test_recovery_refuses_to_write_a_different_file(tmp_path, monkeypatch):
    """A-121: preserve the original bytes if the write descriptor names a different inode."""
    journal = TranscriptJournal(tmp_path / "journals")
    journal.append_message("orchard", {"message_id": "root"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    raw = path.read_bytes() + b"{"
    path.write_bytes(raw)
    monkeypatch.setattr(os.path, "samestat", lambda *_: False)
    with pytest.raises(
        TranscriptJournalUnavailable, match="Conversation journal changed during recovery."
    ):
        journal.catalog()
    assert path.read_bytes() == raw
    assert list(path.parent.iterdir()) == [path]


def test_damage_cannot_be_appended_backed_up_as_complete_or_replaced(tmp_path):
    """A-121: preserve original bytes and check restore input strictly before publication."""
    journal = TranscriptJournal(tmp_path / "journals")
    journal.append_message("orchard", {"message_id": "root", "role": "user"}, parent_id=None)
    full = journal.cloud_records()
    path = journal.path_for_thread("orchard")
    original = path.read_bytes()
    journal.append_message("orchard", {"message_id": "leaf"}, parent_id="missing")
    damaged = path.read_bytes()
    invalid = tuple(
        JournalCloudRecord("orchard", i, raw.decode(), hashlib.sha256(raw).hexdigest())
        for i, raw in enumerate(damaged.splitlines(), 1)
    )
    assert journal.has_local_history()
    with pytest.raises(TranscriptJournalUnavailable, match="missing a parent"):
        TranscriptJournal(journal.root).append_archive("orchard")
    for operation in (
        lambda: journal.append_message("orchard", {"message_id": "later"}, parent_id="root"),
        lambda: journal.append_image_attachment("orchard", "image", png_input()),
        lambda: journal.rewind("orchard", None),
        lambda: journal.bind_subscription("orchard", {}),
        lambda: journal.current_thread("orchard"),
    ):
        with pytest.raises(DamagedConversation, match="verified backup"):
            operation()
    with pytest.raises(
        DamagedConversation, match="Backup is incomplete while a conversation is damaged."
    ):
        journal.cloud_records()
    with pytest.raises(TranscriptJournalUnavailable, match="refuses to overwrite"):
        journal.restore_cloud_records(full)
    assert path.read_bytes() == damaged
    empty = TranscriptJournal(tmp_path / "restored")
    with pytest.raises(TranscriptJournalUnavailable, match="missing a parent"):
        empty.restore_cloud_records(invalid)
    assert empty.catalog() == ()
    assert empty.restore_cloud_records(full) == 1
    assert empty.path_for_thread("orchard").read_bytes() == original
    assert empty.current_thread("orchard").messages[0]["message_id"] == "root"


@pytest.mark.asyncio
async def test_scheduled_job_cannot_resume_damaged_history(tmp_path):
    """A-121: a scheduled job naming a damaged journal fails before it can invoke its runner."""
    journal = TranscriptJournal(tmp_path / "journals")
    journal.append_message("orchard", {"message_id": "leaf"}, parent_id="missing")
    path = journal.path_for_thread("orchard")
    before = path.read_bytes()
    runner = NeverRunner()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal)
    spine = AsyncMock()
    jobs = JobScheduler(
        spine=spine,
        settings=SimpleNamespace(osimos_home=tmp_path, machine_id="test"),
        loop=loop,
        definitions={},
        toolset_for=None,
    )
    await jobs._execute(
        {"job_id": "scheduled", "run_id": ulid(1), "thread_id": "orchard"},
        SimpleNamespace(name="Check orchard", bundle=None, folder=str(tmp_path)),
    )
    result = spine.job_write.await_args.args[-1]
    assert result["state"] == "failed" and "verified backup" in result["verdict"]
    assert not runner.called and path.read_bytes() == before


@pytest.mark.parametrize("extra", [{"record_type": "event"}, {"record_type": None}, {}])
def test_conflicting_journal_identities_stop_startup(tmp_path, extra):
    """A-121: keep the daemon-wide refusal when the damaged file claims two conversations."""
    journal = TranscriptJournal(tmp_path / "journals")
    journal.append_message("orchard", {"message_id": "root"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    with path.open("ab") as stream:
        stream.write(json.dumps({"thread_id": "other", **extra}).encode() + b"\n")
    before = path.read_bytes()
    with pytest.raises(
        TranscriptJournalUnavailable,
        match="Conversation journal identity cannot be isolated. Restore from a verified backup.",
    ):
        RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    assert path.read_bytes() == before


def test_complete_record_is_fsynced_before_append_returns(tmp_path: Path, monkeypatch) -> None:
    """ADR-016 is defended by verifying that complete record is fsynced before append returns;
    this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    real_fsync = transcript_module.os.fsync
    synced: list[int] = []

    def recording_fsync(descriptor: int) -> None:
        synced.append(descriptor)
        real_fsync(descriptor)

    monkeypatch.setattr(transcript_module.os, "fsync", recording_fsync)
    journal.append_message(
        "thread-1",
        {"message_id": ulid(1), "role": "user"},
        parent_id=None,
    )

    assert synced


@pytest.mark.asyncio
async def test_prompt_is_captured_before_model_resolution_failure(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that prompt is captured before model resolution
    failure; this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    loop = RunLoop(
        RecordingRunner(),
        factory(Ids()),
        model_resolver=FailingResolver(),
        transcript_journal=journal,
    )

    with pytest.raises(RuntimeError, match="model resolution failed"):
        await loop.submit(
            thread_id="thread-1",
            prompt_id=ulid(1),
            prompt="persist me first",
        )

    assert [row["content"] for row in journal.read_messages("thread-1")] == ["persist me first"]
    reopened = TranscriptJournal(journal.root)
    assert reopened.next_parent_id("thread-1") is None
    assert reopened.current_thread("thread-1").messages == ()
    await loop.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("position", ["first", "queued"])
async def test_capture_error_still_answers_and_drains_fifo(tmp_path, monkeypatch, position):
    """ADR-016: a failed capture must allow the affected turn and its successor to complete."""
    from harness.checkpoints import WorkspaceCheckpoints

    store = WorkspaceCheckpoints(tmp_path / "checkpoints")
    journal = TranscriptJournal(tmp_path / "journal")
    runner, sink = BlockingRunner(), Sink()
    loop = RunLoop(runner, factory(Ids()), checkpoints=store, transcript_journal=journal)
    await loop.request_snapshot("thread", sink, workspace_root=str(tmp_path))
    failed_id = ulid(1 if position == "first" else 2)

    async def capture(path, message):
        if failed_id in message:
            raise OSError("injected capture failure")
        return "abc", None

    monkeypatch.setattr(store, "capture", capture)
    await loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first")
    await runner.first_started.wait()
    await loop.submit(thread_id="thread", prompt_id=ulid(2), prompt="queued")
    await loop.submit(thread_id="thread", prompt_id=ulid(3), prompt="last")
    runner.release_first.set()
    try:
        await wait_for_done(sink, 3)
        messages = journal.current_thread("thread").messages
        user = next(m for m in messages if m["message_id"] == failed_id)
        assert "checkpoint" not in user
        answer = next(m for m in messages if m["message_id"] == user["run_id"])
        (notice,) = [
            e["message"] for e in answer["events"] if e["event_kind"] == "checkpoint_skipped"
        ]
        assert "This turn has no rewind point because" in notice and "\n" not in notice
        assert not loop._threads["thread"].queued
        await loop.rewind("thread", ulid(3), "conversation")
    finally:
        await loop.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["removed", "replaced", "active"])
@pytest.mark.parametrize("queued", [False, True])
async def test_checkpoint_completion_rechecks_its_reserved_turn(
    tmp_path, monkeypatch, change, queued
):
    """ADR-016: a superseded capture cannot publish a rewind or consume another reserved turn."""
    from harness.checkpoints import WorkspaceCheckpoints

    store = WorkspaceCheckpoints(tmp_path / "checkpoints")
    entered, release = asyncio.Event(), asyncio.Event()

    async def capture(path, message):
        if ulid(2) in message:
            entered.set()
            await release.wait()
        return "abc", None

    monkeypatch.setattr(store, "capture", capture)
    runner, sink = BlockingRunner(), Sink()
    loop = RunLoop(runner, factory(Ids()), checkpoints=store)
    await loop.request_snapshot("thread", sink, workspace_root=str(tmp_path))
    state = loop._threads["thread"]
    stale = dict(thread_id="thread", prompt_id=ulid(2), prompt="stale")
    if queued:
        await loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first")
        await runner.first_started.wait()
        driver = state.active.task
        await loop.submit(**stale)
        runner.release_first.set()
    else:
        driver = asyncio.create_task(loop.submit(**stale))
    await asyncio.wait_for(entered.wait(), 2)
    async with loop._lock:
        turn = state.queued[0]
        if change == "active":
            state.active = SimpleNamespace(task=None)
        else:
            state.queued.popleft()
            if change == "replaced":
                state.queued.append(replace(turn, prompt_id=ulid(3)))
        reserved = tuple(state.queued)
    try:
        release.set()
        await driver
        assert tuple(state.queued) == reserved
        assert "checkpoint" not in turn.user_message
        assert sum(m.type is MessageType.RUN_STARTED for m in sink.messages) == int(queued)
    finally:
        state.active = None
        await loop.close()


@pytest.mark.asyncio
async def test_shutdown_waits_for_first_checkpoint(tmp_path, monkeypatch):
    """ADR-016: the daemon must drain a first checkpoint before releasing its working state."""
    from harness.checkpoints import WorkspaceCheckpoints

    store = WorkspaceCheckpoints(tmp_path / "checkpoints")
    entered, release = asyncio.Event(), asyncio.Event()

    async def capture(path, message):
        entered.set()
        await release.wait()
        return "abc", None

    monkeypatch.setattr(store, "capture", capture)
    loop = RunLoop(RecordingRunner(), factory(Ids()), checkpoints=store)
    await loop.request_snapshot("thread", Sink(), workspace_root=str(tmp_path))
    submitting = asyncio.create_task(
        loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first")
    )
    await entered.wait()
    closing = asyncio.create_task(loop.close())
    closing_again = asyncio.create_task(loop.close())
    try:
        done, _ = await asyncio.wait({closing, closing_again}, timeout=0.05)
        assert not done
    finally:
        release.set()
        await asyncio.gather(closing, closing_again)
        with pytest.raises(RuntimeError, match="closed"):
            await submitting


@pytest.mark.asyncio
async def test_shutdown_drains_a_queued_turns_checkpoint(tmp_path, monkeypatch):
    """ADR-016: an in-flight FIFO checkpoint must not outlive the daemon that owns it."""
    from harness.checkpoints import WorkspaceCheckpoints

    store = WorkspaceCheckpoints(tmp_path / "checkpoints")
    entered, release = asyncio.Event(), asyncio.Event()

    async def capture(path, message):
        if ulid(2) in message:
            entered.set()
            await release.wait()
        return "abc", None

    monkeypatch.setattr(store, "capture", capture)
    runner, sink = BlockingRunner(), Sink()
    loop = RunLoop(runner, factory(Ids()), checkpoints=store)
    await loop.request_snapshot("thread", sink, workspace_root=str(tmp_path))
    await loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first")
    await runner.first_started.wait()
    await loop.submit(thread_id="thread", prompt_id=ulid(2), prompt="queued")
    runner.release_first.set()
    await asyncio.wait_for(entered.wait(), 2)
    closing = asyncio.create_task(loop.close())
    try:
        await asyncio.wait({closing}, timeout=0.05)
        assert not closing.done()
    finally:
        release.set()
        await closing
    assert sum(m.type is MessageType.RUN_STARTED for m in sink.messages) == 1


@pytest.mark.asyncio
async def test_another_thread_finishes_while_a_checkpoint_waits(tmp_path, monkeypatch):
    """ADR-016: a slow checkpoint on one project cannot block another thread's answer."""
    from harness.checkpoints import WorkspaceCheckpoints

    store = WorkspaceCheckpoints(tmp_path / "checkpoints")
    entered, release = asyncio.Event(), asyncio.Event()
    original = store.capture

    async def delayed(path, message):
        if path.endswith("/slow"):
            entered.set()
            await release.wait()
        return await original(path, message)

    monkeypatch.setattr(store, "capture", delayed)
    loop = RunLoop(RecordingRunner(), factory(Ids()), checkpoints=store)
    sinks = [Sink(), Sink()]
    for name, sink in zip(("slow", "fast"), sinks, strict=True):
        (tmp_path / name).mkdir()
        await loop.request_snapshot(name, sink, workspace_root=str(tmp_path / name))
    slow = asyncio.create_task(loop.submit(thread_id="slow", prompt_id=ulid(1), prompt="slow"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        async with asyncio.timeout(1):
            await loop.submit(thread_id="fast", prompt_id=ulid(2), prompt="fast")
            await wait_for_done(sinks[1], 1)
        assert not slow.done()
    finally:
        release.set()
        await slow
        await loop.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", ["size", "time"])
async def test_skipped_checkpoint_still_answers_and_can_recover(tmp_path, monkeypatch, limit):
    """ADR-016: a failed snapshot must neither strand a turn nor offer a partial rewind."""
    from harness.checkpoints import WorkspaceCheckpoints

    workspace = tmp_path / "many-projects"
    workspace.mkdir()
    file = workspace / "work"
    file.write_bytes(b"a" * 512)
    checkpoints = WorkspaceCheckpoints(tmp_path / "checkpoints")
    checkpoints.max_bytes = 256 if limit == "size" else 1024
    checkpoints.timeout_seconds = 0.5
    if limit == "time":
        # A real clean filter pauses git add after the shadow index is locked.
        (workspace / ".gitattributes").write_text("work filter=slow\n")
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "filter.slow.clean")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "sleep 1.5 && cat")
    journal = TranscriptJournal(tmp_path / "journal")
    sink = Sink()
    loop = RunLoop(
        RecordingRunner(), factory(Ids()), transcript_journal=journal, checkpoints=checkpoints
    )
    await loop.request_snapshot("thread", sink, workspace_root=str(workspace))
    for n in (1, 2):
        prompt_id = ulid(n)
        started = asyncio.get_running_loop().time()
        await loop.submit(thread_id="thread", prompt_id=prompt_id, prompt="answer", sink=sink)
        await wait_for_done(sink, n)
        if limit == "time":
            assert asyncio.get_running_loop().time() - started < 1.5
        user, answer = journal.current_thread("thread").messages[-2:]
        assert "checkpoint" not in user
        assert answer["content"] == "durable answer"
        (notice,) = [
            e["message"] for e in answer["events"] if e["event_kind"] == "checkpoint_skipped"
        ]
        live_text = [
            m.payload.text
            for m in sink.messages
            if m.type is MessageType.RUN_DELTA
            and m.payload.kind == "text"
            and m.payload.run_id == user["run_id"]
        ]
        assert live_text == [notice + "\n\n", "durable answer"]
        assert "no rewind point" in notice
        assert ("size limit" if limit == "size" else "time limit") in notice
        if limit == "size":
            assert (workspace.name in notice) == (n == 1)
        with pytest.raises(ValueError, match="This turn has no workspace checkpoint"):
            await loop.rewind("thread", prompt_id, "both")

    (workspace / ".gitattributes").unlink(missing_ok=True)
    file.write_text("small")
    (workspace / ".gitignore").write_text("ignored\n")
    (workspace / "ignored").write_bytes(b"x" * 2048)
    await loop.submit(thread_id="thread", prompt_id=ulid(3), prompt="again", sink=sink)
    await wait_for_done(sink, 3)
    file.write_text("changed")
    await loop.rewind("thread", ulid(3), "files")
    assert file.read_text() == "small"
    await loop.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", ["catalog", "cancel", "shutdown", "prepare", "start_publication"]
)
async def test_retry_after_failed_submit_runs_once(tmp_path, monkeypatch, failure):
    """SPEC D.2 082 preserves a browser resend after an outage or interruption during acceptance."""
    from harness.checkpoints import WorkspaceCheckpoints

    journal = TranscriptJournal(tmp_path / "journal")
    runner, sink = RecordingRunner(), Sink()
    checkpoints = WorkspaceCheckpoints(tmp_path / "checkpoints")
    workspace = tmp_path / "project"
    workspace.mkdir()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal, checkpoints=checkpoints)
    await loop.request_snapshot("thread", sink, workspace_root=str(workspace))
    first = await loop.submit(thread_id="thread", prompt_id=ulid(9), prompt="first", sink=sink)
    await wait_for_done(sink, 1)
    journal.bind_subscription(
        "thread",
        {"source": "s", "environment": "e", "native_project": "project", "native_thread": "native"},
    )
    binding = journal.subscription_binding("thread")
    assert binding["native_thread"] == "native"
    prompt = dict(thread_id="thread", prompt_id=ulid(1), prompt="same message", sink=sink)

    with monkeypatch.context() as patch:

        def fail(*args):
            raise RuntimeError("temporarily unavailable")

        async def interrupt(*args):
            raise asyncio.CancelledError()

        async def unavailable(thread_id):
            raise ModelCatalogUnavailable("catalog unavailable")

        async def close_during_lookup(thread_id):
            await loop.close()

        if failure == "prepare":
            patch.setattr(loop, "_open_symphony_draft_ids", fail)
        elif failure == "shutdown":
            patch.setattr(loop, "_resolution_for_thread", close_during_lookup)
        elif failure == "start_publication":
            patch.setattr(loop, "_publish_locked", interrupt)
        else:
            patch.setattr(
                loop, "_resolution_for_thread", interrupt if failure == "cancel" else unavailable
            )
        with pytest.raises((RuntimeError, ModelCatalogUnavailable, asyncio.CancelledError)):
            await loop.submit(**prompt)

    assert journal.subscription_binding("thread") == binding
    reopened = TranscriptJournal(journal.root)
    assert reopened.subscription_binding("thread") == binding
    assert reopened.next_parent_id("thread") == first
    if failure == "shutdown":
        loop = RunLoop(runner, factory(Ids(300)), transcript_journal=reopened)
    await loop.submit(**prompt)
    await wait_for_done(sink, 2)
    assert len(runner.histories) == 2
    assert all(row["message_id"] != row["parentId"] for row in journal.read_messages("thread"))
    await loop.close()
    reopened = TranscriptJournal(journal.root)
    restarted = RunLoop(
        runner, factory(Ids(500)), transcript_journal=reopened, checkpoints=checkpoints
    )
    expected = [
        "first",
        "durable answer",
        "same message",
        "durable answer",
    ]
    assert [m["content"] for m in reopened.current_thread("thread").messages] == expected
    assert reopened.subscription_binding("thread") == binding
    await restarted.submit(thread_id="thread", prompt_id=ulid(3), prompt="follow up", sink=sink)
    await wait_for_done(sink, 3)
    assert [m.parts[0].content for m in runner.histories[-1]] == expected
    await restarted.rewind("thread", ulid(3), "conversation")
    assert reopened.subscription_binding("thread") is None
    assert TranscriptJournal(journal.root).subscription_binding("thread") is None
    await restarted.close()


@pytest.mark.asyncio
async def test_control_interrupted_queue_publication_keeps_accepted_turn(tmp_path, monkeypatch):
    """SPEC C.7 and D.2 082 run an accepted queue entry once when its acknowledgement is lost."""
    journal = TranscriptJournal(tmp_path / "journal")
    runner, sink = BlockingRunner(), Sink()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal)
    await loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first", sink=sink)
    await asyncio.wait_for(runner.first_started.wait(), 1)
    publish = loop._publish_locked

    async def interrupted(thread_id, event):
        await publish(thread_id, event)
        raise asyncio.CancelledError()

    second = dict(thread_id="thread", prompt_id=ulid(2), prompt="second", sink=sink)
    with monkeypatch.context() as patch:
        patch.setattr(loop, "_publish_locked", interrupted)
        with pytest.raises(asyncio.CancelledError):
            await loop.submit(**second)
    known = await loop.submit(**second)
    runner.release_first.set()
    await wait_for_done(sink, 2)
    messages = journal.current_thread("thread").messages
    assert [m["content"] for m in messages if m["role"] == "user"] == ["first", "second"]
    assert messages[-1]["run_id"] == known
    await loop.close()


@pytest.mark.asyncio
async def test_interrupted_lookup_preserves_concurrently_captured_successor(tmp_path):
    """SPEC D.2 082 keeps a second captured prompt when the first lookup is cancelled."""
    journal = TranscriptJournal(tmp_path / "journal")
    resolver, sink = BlockingFirstResolver(), Sink()
    loop = RunLoop(
        RecordingRunner(), factory(Ids()), model_resolver=resolver, transcript_journal=journal
    )
    first = asyncio.create_task(loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first"))
    await asyncio.wait_for(resolver.first_started.wait(), 1)
    second = asyncio.create_task(
        loop.submit(thread_id="thread", prompt_id=ulid(2), prompt="second", sink=sink)
    )
    await asyncio.sleep(0)
    assert journal.next_parent_id("thread") == ulid(2)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    await wait_for_done(sink, 1)
    rows = [
        json.loads(line) for line in journal.path_for_thread("thread").read_bytes().splitlines()
    ]
    failed_run = rows[0]["message"]["run_id"]
    assert [
        (row["run_id"], row["tail_message_id"])
        for row in rows
        if row["record_type"] == "unstarted_run"
    ] == [(failed_run, ulid(2))]
    await loop.submit(thread_id="thread", prompt_id=ulid(1), prompt="first", sink=sink)
    await wait_for_done(sink, 2)
    assert [m["content"] for m in journal.current_thread("thread").messages] == [
        "second",
        "durable answer",
        "first",
        "durable answer",
    ]
    await loop.close()


@pytest.mark.asyncio
async def test_unanswered_message_preserves_later_model_history(tmp_path):
    """D.2 082 and ADR-016 keep a later completed exchange available after a restart."""
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message(
        "thread",
        dict(
            message_id=ulid(1), run_id=ulid(10), role="user", state="queued", content="unanswered"
        ),
        parent_id=None,
    )
    loop = RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    sink = Sink()
    await loop.submit(thread_id="thread", prompt_id=ulid(2), prompt="later", sink=sink)
    await wait_for_done(sink, 1)
    await loop.close()
    runner, sink = RecordingRunner(), Sink()
    restarted = RunLoop(
        runner, factory(Ids(500)), transcript_journal=TranscriptJournal(journal.root)
    )
    await restarted.submit(thread_id="thread", prompt_id=ulid(3), prompt="follow up", sink=sink)
    await wait_for_done(sink, 1)
    assert [m.parts[0].content for m in runner.histories[0]] == ["later", "durable answer"]
    assert journal.current_thread("thread").messages[0]["content"] == "unanswered"
    await restarted.close()


def test_append_rejects_self_parent_without_writing(tmp_path):
    """SPEC D.2 082 refuses "A conversation message cannot be its own parent." before a write."""
    journal = TranscriptJournal(tmp_path / "journal")
    message = {"message_id": ulid(1), "role": "user"}
    journal.append_message("thread", message, parent_id=None)
    path = journal.path_for_thread("thread")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="own parent"):
        journal.append_message("thread", message, parent_id=ulid(1))
    assert path.read_bytes() == before
    assert journal.next_parent_id("thread") == ulid(1)


@pytest.mark.asyncio
@pytest.mark.parametrize("position", ["tail", "earlier"])
async def test_reserved_message_id_is_refused_before_capture(tmp_path, monkeypatch, position):
    """SPEC D.2 082: "This message ID already belongs to a run." Refuse only this input."""
    journal = TranscriptJournal(tmp_path / "journal")
    runner, sink = RecordingRunner(), Sink()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal)
    ids = []
    for i in (1, 2):
        ids.append(await loop.submit(thread_id="thread", prompt_id=ulid(i), prompt="ok", sink=sink))
        await wait_for_done(sink, i)
    path = journal.path_for_thread("thread")
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(loop, "_capture_message", lambda *a, **kw: pytest.fail("reached capture"))
        with pytest.raises(ValueError, match="ID already belongs to a run"):
            await loop.submit(
                thread_id="thread",
                prompt_id=ids[-1 if position == "tail" else 0],
                prompt="invalid",
                sink=sink,
            )
    assert path.read_bytes() == before
    await loop.submit(thread_id="other", prompt_id=ulid(3), prompt="still available", sink=sink)
    await wait_for_done(sink, 3)
    await loop.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("later", [False, True])
async def test_retry_of_restored_queue_entry_runs_once(tmp_path, later):
    """SPEC D.2 082 preserves later exchanges and answers an interrupted queued prompt on retry."""
    journal = TranscriptJournal(tmp_path / "journal")
    prompt = dict(thread_id="thread", prompt_id=ulid(1), prompt="waiting")
    journal.append_message(
        "thread",
        dict(message_id=ulid(1), run_id=ulid(9), role="user", content="waiting", state="queued"),
        parent_id=None,
    )
    runner, sink = RecordingRunner(), Sink()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=TranscriptJournal(journal.root))
    if later:
        await loop.submit(thread_id="thread", prompt_id=ulid(2), prompt="later", sink=sink)
        await wait_for_done(sink, 1)
    retry = await loop.submit(**prompt, sink=sink)
    assert retry != ulid(9)
    assert await loop.submit(**prompt, sink=sink) == retry
    await wait_for_done(sink, 1 + int(later))
    assert await loop.submit(**prompt, sink=sink) == retry
    await loop.close()
    reopened = TranscriptJournal(journal.root).current_thread("thread")
    expected = ["later", "durable answer"] if later else []
    assert [m["content"] for m in reopened.messages] == expected + ["waiting", "durable answer"]
    assert len(runner.histories) == 1 + int(later)


@pytest.mark.parametrize(
    "retry_text", ["hello", pytest.param("different message", id="control-conflicting-text")]
)
def test_startup_recovers_legacy_resend_without_rewriting(tmp_path, retry_text):
    """SPEC D.2 082 reconciles the old duplicate retry using its recorded non-root parent."""
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message("other", {"message_id": "other-root"}, parent_id=None)
    journal.append_message("thread", {"message_id": "original-root"}, parent_id=None)
    user = dict(message_id=ulid(1), run_id=ulid(10), role="user", content="hello", state="queued")
    journal.append_message("thread", user, parent_id="original-root")
    row = records(journal, "thread")[-1]
    path = journal.path_for_thread("thread")
    with path.open("a") as stream:
        for state in ("queued", "running", "end_turn"):
            row["message"].update(
                parentId=ulid(1), run_id=ulid(11), state=state, content=retry_text
            )
            if state != "queued":
                row["message"]["checkpoint"] = {"parent_id": ulid(1), "commit": "preserved"}
            stream.write(json.dumps(row) + "\n")
        # This is an old on-disk fixture, including the answer written before the damage was found.
        stream.write(
            json.dumps(
                {
                    **row,
                    "tail_message_id": ulid(11),
                    "message": {
                        "message_id": ulid(11),
                        "run_id": ulid(11),
                        "role": "assistant",
                        "content": "answer",
                        "partial": False,
                        "parentId": ulid(1),
                    },
                }
            )
            + "\n"
        )
    before = path.read_bytes()
    reopened = TranscriptJournal(journal.root)
    if retry_text != "hello":
        RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=reopened)
        with pytest.raises(TranscriptJournalUnavailable, match="contains a history cycle"):
            reopened.hydrate_threads()
        assert reopened.current_thread("other").messages[0]["message_id"] == "other-root"
        assert path.read_bytes() == before
        return
    RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=reopened)
    assert reopened.current_thread("other").messages[0]["message_id"] == "other-root"
    root, prompt, answer = reopened.current_thread("thread").messages
    assert prompt["parentId"] == root["message_id"]
    assert prompt["checkpoint"] == {"parent_id": root["message_id"], "commit": "preserved"}
    assert prompt["state"] == "end_turn" and prompt["run_id"] == answer["run_id"]
    assert path.read_bytes() == before


@pytest.mark.asyncio
async def test_capture_failure_poison_stops_unjournaled_work(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """ADR-016 is defended by verifying that capture failure poison stops unjournaled work; this
    prevents drift in the private append-only journal contract. M3GD / SPEC B.6 r14: exercised
    refusals: "run loop is unavailable after transcript capture failure"; "transcript capture
    failed; run loop is now unavailable".
    """
    journal = TranscriptJournal(tmp_path / "transcripts")

    def fail_event(thread_id: str, envelope: Envelope) -> None:
        del thread_id, envelope
        raise OSError("read-only filesystem")

    monkeypatch.setattr(journal, "append_event", fail_event)
    runner = NeverRunner()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal)
    sink = Sink()

    with pytest.raises(RuntimeError, match="transcript capture failed"):
        await loop.submit(
            thread_id="thread-1",
            prompt_id=ulid(1),
            prompt="first",
            sink=sink,
        )
    with pytest.raises(RuntimeError, match="unavailable after transcript capture failure"):
        await loop.submit(
            thread_id="thread-1",
            prompt_id=ulid(2),
            prompt="must not queue",
        )

    assert runner.called is False
    assert sink.messages == []
    await loop.close()


@pytest.mark.asyncio
async def test_in_run_capture_poison_cannot_be_caught_to_start_queued_work(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """ADR-016 is defended by verifying that in run capture poison cannot be caught to start
    queued work; this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    append_event = journal.append_event
    failed = False

    def fail_first_delta(thread_id: str, envelope: Envelope) -> None:
        nonlocal failed
        if not failed and envelope.type is MessageType.RUN_DELTA:
            failed = True
            raise OSError("transient disk failure")
        append_event(thread_id, envelope)

    monkeypatch.setattr(journal, "append_event", fail_first_delta)
    runner = CatchingRunner()
    sink = Sink()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal)
    await loop.submit(thread_id="thread-1", prompt_id=ulid(1), prompt="first", sink=sink)
    await asyncio.wait_for(runner.first_started.wait(), 1)
    await loop.submit(thread_id="thread-1", prompt_id=ulid(2), prompt="second", sink=sink)

    runner.release_first.set()
    for _ in range(100):
        if loop._capture_failure is not None:
            break
        await asyncio.sleep(0)
    else:
        raise AssertionError("capture failure did not poison the run loop")
    for _ in range(10):
        await asyncio.sleep(0)

    assert runner.prompts == ["first"]
    assert all(
        message.payload.kind != "text"
        for message in sink.messages
        if message.type is MessageType.RUN_DELTA
    )  # type: ignore[union-attr]
    with pytest.raises(RuntimeError, match="unavailable after transcript capture failure"):
        await loop.submit(thread_id="thread-1", prompt_id=ulid(3), prompt="third")
    await loop.close()


@pytest.mark.asyncio
async def test_same_thread_resolution_is_serialized_in_capture_order(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that same thread resolution is serialized in capture
    order; this prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    resolver = BlockingFirstResolver()
    runner = PromptOrderRunner()
    loop = RunLoop(
        runner,
        factory(Ids()),
        model_resolver=resolver,
        transcript_journal=journal,
    )

    first = asyncio.create_task(
        loop.submit(thread_id="thread-1", prompt_id=ulid(1), prompt="first")
    )
    await asyncio.wait_for(resolver.first_started.wait(), 1)
    second = asyncio.create_task(
        loop.submit(thread_id="thread-1", prompt_id=ulid(2), prompt="second")
    )
    for _ in range(10):
        await asyncio.sleep(0)

    captured = [
        row["message"] for row in records(journal, "thread-1") if row["record_type"] == "message"
    ]
    assert [message["message_id"] for message in captured] == [ulid(1), ulid(2)]
    assert captured[1]["parentId"] == ulid(1)  # type: ignore[index]
    assert resolver.calls == 1

    resolver.release_first.set()
    first_run, _ = await asyncio.gather(first, second)
    for _ in range(100):
        final_rows = records(journal, "thread-1")
        done_count = sum(
            row["record_type"] == "event" and row["event"]["type"] == "run.done"  # type: ignore[index]
            for row in final_rows
        )
        if runner.prompts == ["first", "second"] and done_count == 2:
            break
        await asyncio.sleep(0)
    assert runner.prompts == ["first", "second"]
    second_versions = [
        row["message"]
        for row in final_rows
        if row["record_type"] == "message" and row["message"]["message_id"] == ulid(2)  # type: ignore[index]
    ]
    assert second_versions[-1]["parentId"] == first_run  # type: ignore[index]
    await loop.close()


@pytest.mark.asyncio
async def test_fifo_capture_has_no_dangling_parent_links(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that fifo capture has no dangling parent links; this
    prevents drift in the private append-only journal contract.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    runner = BlockingRunner()
    loop = RunLoop(runner, factory(Ids()), transcript_journal=journal)

    first_run = await loop.submit(
        thread_id="thread-1",
        prompt_id=ulid(1),
        prompt="first",
    )
    await asyncio.wait_for(runner.first_started.wait(), 1)
    second_run = await loop.submit(
        thread_id="thread-1",
        prompt_id=ulid(2),
        prompt="second",
    )
    await loop.submit(
        thread_id="thread-1",
        prompt_id=ulid(3),
        prompt="third",
    )

    before_release = records(journal, "thread-1")
    messages = [row["message"] for row in before_release if row["record_type"] == "message"]
    second = [message for message in messages if message["message_id"] == ulid(2)]
    third = [message for message in messages if message["message_id"] == ulid(3)]
    assert {message["parentId"] for message in second} == {first_run}
    assert {message["parentId"] for message in third} == {ulid(2)}
    captured_ids = {message["message_id"] for message in messages}
    assert all(
        message["parentId"] is None or message["parentId"] in captured_ids for message in messages
    )

    runner.release_first.set()
    for _ in range(100):
        after_release = records(journal, "thread-1")
        if (
            sum(
                row["record_type"] == "event" and row["event"]["type"] == "run.done"  # type: ignore[index]
                for row in after_release
            )
            == 3
        ):
            break
        await asyncio.sleep(0)
    else:
        raise AssertionError("queued runs did not finish")
    final_third = [
        row["message"]
        for row in after_release
        if row["record_type"] == "message" and row["message"]["message_id"] == ulid(3)  # type: ignore[index]
    ]
    assert final_third[-1]["parentId"] == second_run  # type: ignore[index]
    await loop.close()


@pytest.mark.asyncio
async def test_capture_does_not_depend_on_a_live_subscriber(tmp_path: Path) -> None:
    """ADR-016 is defended by verifying that capture does not depend on a live subscriber; this
    prevents drift in the private append-only journal contract.
    """
    thread_id = "detached-thread"
    journal = TranscriptJournal(tmp_path / "transcripts")
    loop = RunLoop(
        RecordingRunner(),
        factory(Ids()),
        transcript_journal=journal,
    )

    await loop.submit(
        thread_id=thread_id,
        prompt_id=ulid(1),
        prompt="continue while detached",
    )
    for _ in range(100):
        rows = records(journal, thread_id)
        if any(
            row["record_type"] == "event" and row["event"]["type"] == "run.done"  # type: ignore[index]
            for row in rows
        ):
            break
        await asyncio.sleep(0)
    else:
        raise AssertionError("detached run was not durably terminalized")

    assert any(row["record_type"] == "message" for row in rows)
    assert any(
        row["record_type"] == "event" and row["event"]["type"] == "run.delta"  # type: ignore[index]
        for row in rows
    )
    await loop.close()


@pytest.mark.asyncio
async def test_run_loop_rehydrates_exact_transcript_and_model_recency_on_restart(
    tmp_path: Path,
) -> None:
    """F030, ADR-016, and B.6 rule 12 require journal authority across daemon restarts; this
    proves exact readable messages, the selected model, and ordinary text recency survive
    while local control turns stay outside provider history.
    """
    thread_id = "thread/with/path-separators"
    prompt_id = ulid(1)
    command_prompt_id = ulid(2)
    ids = Ids()
    journal = TranscriptJournal(
        tmp_path / "transcripts",
        clock=lambda: datetime(2026, 8, 2, 11, tzinfo=UTC),
    )
    resolver = Resolver()
    loop = RunLoop(
        RecordingRunner(),
        factory(ids),
        model_resolver=resolver,
        clock=lambda: datetime(2026, 8, 2, 11, 30, tzinfo=UTC),
        transcript_journal=journal,
    )
    sink = Sink()

    first_run = await loop.submit(
        thread_id=thread_id,
        prompt_id=prompt_id,
        prompt="hello",
        sink=sink,
    )
    await wait_for_done(sink, 1)
    command_run = await loop.submit(
        thread_id=thread_id,
        prompt_id=command_prompt_id,
        prompt=f"/model {resolver.changed.model}",
        sink=sink,
    )
    await wait_for_done(sink, 2)
    await loop.close()

    rows = records(journal, thread_id)
    message_rows = [row for row in rows if row["record_type"] == "message"]
    event_rows = [row for row in rows if row["record_type"] == "event"]
    assert message_rows
    assert all("parentId" in row["message"] for row in message_rows)  # type: ignore[operator]
    assert all(row["thread_id"] == thread_id for row in rows)
    assert {row["version"] for row in rows} == {1}

    by_message: dict[str, list[dict[str, object]]] = {}
    for row in message_rows:
        message = row["message"]
        assert isinstance(message, dict)
        by_message.setdefault(str(message["message_id"]), []).append(message)
    assert {message["parentId"] for message in by_message[prompt_id]} == {None}
    assert {message["parentId"] for message in by_message[first_run]} == {prompt_id}
    assert {message["parentId"] for message in by_message[command_prompt_id]} == {first_run}
    assert {message["parentId"] for message in by_message[command_run]} == {command_prompt_id}
    assert by_message[first_run][-1]["content"] == "durable answer"
    assert by_message[first_run][-1]["thinking"] == "durable thought"
    assert by_message[first_run][-1]["partial"] is False

    event_types = [row["event"]["type"] for row in event_rows]  # type: ignore[index]
    assert [row["event"]["id"] for row in event_rows] == [  # type: ignore[index]
        message.id for message in sink.messages
    ]
    assert "run.started" in event_types
    assert "run.usage" in event_types
    assert event_types.count("run.done") == 2
    nested_events = [
        row["event"]["payload"]["event"]  # type: ignore[index]
        for row in event_rows
        if row["event"]["type"] == "run.delta"  # type: ignore[index]
        and row["event"]["payload"]["kind"] == "event"  # type: ignore[index]
    ]
    assert {event["event_kind"] for event in nested_events} == {
        "tool_result",
        "model_change",
    }
    delta_kinds = {
        row["event"]["payload"]["kind"]  # type: ignore[index]
        for row in event_rows
        if row["event"]["type"] == "run.delta"  # type: ignore[index]
    }
    assert delta_kinds == {"text", "thinking", "event"}

    restarted_runner = RecordingRunner()
    restarted = RunLoop(
        restarted_runner,
        factory(Ids(value=500)),
        model_resolver=Resolver(),
        transcript_journal=TranscriptJournal(journal.root),
    )
    restart_sink = Sink()
    before_snapshot = journal.path_for_thread(thread_id).read_bytes()
    await restarted.request_snapshot(thread_id, restart_sink)
    await wait_for_type(restart_sink, MessageType.THREAD_SNAPSHOT, 1)
    snapshot = restart_sink.messages[0].payload
    assert isinstance(snapshot, ThreadSnapshotResponsePayload)
    assert snapshot.messages == [
        by_message[prompt_id][-1],
        by_message[first_run][-1],
        by_message[command_prompt_id][-1],
        by_message[command_run][-1],
    ]
    assert snapshot.active_run is None
    assert snapshot.resolved_model == resolver.changed.model
    assert journal.path_for_thread(thread_id).read_bytes() == before_snapshot

    await restarted.submit(
        thread_id=thread_id,
        prompt_id=ulid(3),
        prompt="after restart",
        sink=restart_sink,
    )
    await wait_for_done(restart_sink, 1)
    assert len(restarted_runner.histories) == 1
    model_history = restarted_runner.histories[0]
    assert len(model_history) == 2
    assert isinstance(model_history[0], ModelRequest)
    assert isinstance(model_history[0].parts[0], UserPromptPart)
    assert model_history[0].parts[0].content == "hello"
    assert isinstance(model_history[1], ModelResponse)
    assert isinstance(model_history[1].parts[0], TextPart)
    assert model_history[1].parts[0].content == "durable answer"
    restarted_rows = records(journal, thread_id)
    continued = [
        row["message"]
        for row in restarted_rows
        if row["record_type"] == "message" and row["message"]["message_id"] == ulid(3)  # type: ignore[index]
    ]
    assert {message["parentId"] for message in continued} == {command_run}  # type: ignore[index]
    await restarted.close()


async def wait_for_done(sink: Sink, count: int) -> None:
    await wait_for_type(sink, MessageType.RUN_DONE, count)


async def wait_for_type(sink: Sink, message_type: MessageType, count: int) -> None:
    for _ in range(100):
        if sum(message.type is message_type for message in sink.messages) >= count:
            return
        await asyncio.sleep(0)
    raise AssertionError(f"expected {count} {message_type} messages")


@pytest.mark.parametrize(
    "damage,message",
    [
        ("newline", "Palace transcript row contains a newline."),
        ("digest", "Palace transcript row has a changed digest."),
        ("json", "Palace transcript row is not JSON."),
        ("identity", "Palace transcript row changes thread identity."),
        ("sequence", "has a sequence gap."),
        ("existing", "Conversation resurrection refuses to overwrite existing local transcripts."),
    ],
)
def test_cloud_restore_walls_write_nothing(tmp_path: Path, damage: str, message: str) -> None:
    """SPEC D.2 082: reject damaged restore input before overwriting any owner history. M3GD /
    SPEC B.6 r14: exercised refusals: "Conversation resurrection refuses to overwrite existing
    local transcripts."; "Palace transcript for thread {thread_id} has a sequence gap.";
    "Palace transcript row changes thread identity."; "Palace transcript row contains a
    newline."; "Palace transcript row has a changed digest."; "Palace transcript row is not
    JSON.".
    """
    import hashlib

    journal = TranscriptJournal(tmp_path / "journal")
    raw = '{"thread_id":"thread-1"}'
    if damage == "newline":
        raw += "\n"
    elif damage == "json":
        raw = "{"
    elif damage == "identity":
        raw = '{"thread_id":"other-thread"}'
    record = JournalCloudRecord("thread-1", 1, raw, hashlib.sha256(raw.encode()).hexdigest())
    if damage == "digest":
        record = replace(record, sha256="0" * 64)
    elif damage == "sequence":
        record = replace(record, sequence=2)
    elif damage == "existing":
        journal.append_message("thread-1", {"message_id": "first"}, parent_id=None)
    before = {p.name: p.read_bytes() for p in journal.root.iterdir()}
    with pytest.raises(TranscriptJournalUnavailable, match=message):
        journal.restore_cloud_records((record,))
    assert {p.name: p.read_bytes() for p in journal.root.iterdir()} == before


def test_m3fd_reinstall_restores_threads_beside_empty_and_unscoped_journals(tmp_path: Path) -> None:
    """M3FD / F088: empty leftovers cannot block preserved, identifiable thread history."""
    root = tmp_path / "transcripts"
    journal = TranscriptJournal(root)
    for thread in ("first", "second"):
        journal.append_message(
            thread, {"message_id": thread, "role": "user", "content": thread}, parent_id=None
        )
    for thread, raw in (
        ("empty", ""),
        ("unscoped", "{}\n[]\n{\n"),
        ("scoped-empty", '{"thread_id":"scoped-empty","record_type":"event"}\n'),
    ):
        journal.path_for_thread(thread).write_text(raw)
    before = {path.name: path.read_bytes() for path in root.iterdir()}

    restored = {thread.thread_id: thread for thread in TranscriptJournal(root).hydrate_threads()}

    assert set(restored) == {"first", "second", "scoped-empty"}
    assert restored["scoped-empty"].messages == ()
    assert all(restored[thread].messages[0]["content"] == thread for thread in ("first", "second"))
    assert {path.name: path.read_bytes() for path in root.iterdir()} == before


@pytest.mark.parametrize(
    "damage,message",
    [
        ("empty-message", "contains an unreadable transcript"),
        ("tail", "has no durable tail"),
        ("cycle", "contains a history cycle"),
        ("project", "has an invalid project context"),
        ("feet-missing", "has incomplete thread feet"),
        ("feet-relative", "has invalid thread feet"),
        ("move-unbound", "moves an unbound thread"),
        ("move-outside", "moves outside thread workspace"),
    ],
)
def test_damaged_history_does_not_resume_or_rewrite(
    tmp_path: Path,
    damage: str,
    message: str,
) -> None:
    """SPEC D.2 082 / M3TL: damaged history cannot grant a different workspace on restart. M3GD /
    SPEC B.6 r14: exercised refusals: "Conversation journal contains an unreadable transcript.
    Restore the journal from a verified backup before starting Osimos."; "Conversation
    journal for thread {candidate} has an invalid project context. Restore the journal from a
    verified backup before starting Osimos."; "Conversation journal for thread {thread_id}
    contains a history cycle. Restore the journal from a verified backup before starting
    Osimos."; "Conversation journal for thread {thread_id} has no durable tail. Restore the
    journal from a verified backup before starting Osimos."; "Conversation journal has
    incomplete thread feet"; "Conversation journal has invalid thread feet"; "Conversation
    journal moves an unbound thread"; "Conversation journal moves outside thread workspace".
    """
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message("thread-1", {"message_id": "first", "role": "user"}, parent_id=None)
    rows = records(journal, "thread-1")
    if damage == "empty-message":
        rows[0]["message"] = None
    elif damage == "tail":
        rows[0].pop("tail_message_id")
    elif damage == "cycle":
        rows[0]["message"]["parentId"] = "first"
    elif damage.startswith("move"):
        if damage == "move-outside":
            rows.append(
                {
                    "thread_id": "thread-1",
                    "record_type": "thread_context",
                    "project_key": "/workspace",
                    "workspace_root": "/workspace",
                    "current_location": "/workspace",
                }
            )
        rows.append(
            {
                "thread_id": "thread-1",
                "record_type": "thread_location",
                "current_location": "/elsewhere",
            }
        )
    else:
        context = {
            "thread_id": "thread-1",
            "record_type": "thread_context",
            "project_key": "/workspace",
        }
        if damage == "project":
            context["project_key"] = None
        elif damage == "feet-missing":
            context["workspace_root"] = "/workspace"
        else:
            context.update(workspace_root="relative", current_location="relative")
        rows.append(context)
    path = journal.path_for_thread("thread-1")
    path.write_text("\n".join(map(json.dumps, rows)) + "\n")
    before = path.read_bytes()
    with pytest.raises(TranscriptJournalUnavailable, match=message):
        journal.hydrate_threads()
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "damage,message",
    [
        ("duplicate", "duplicates image attachment"),
        ("missing-view", "drops image view"),
        ("invalid-view", "has an invalid image view"),
        ("attachment-keys", "has an invalid image attachment"),
        ("attachment-bytes", "has an invalid image attachment"),
    ],
)
def test_attachment_walls_preserve_the_damaged_evidence(
    tmp_path: Path,
    damage: str,
    message: str,
) -> None:
    """A-052: never silently replace an attachment or detach its immutable message view. M3GD /
    SPEC B.6 r14: exercised refusals: "Conversation journal for thread {candidate} duplicates
    image attachment {attachment.prompt_id}. Restore the journal from a verified backup before
    starting Osimos."; "Conversation journal for thread {thread_id or 'unknown'} drops image
    view {message_id}. Restore the journal from a verified backup before starting Osimos.";
    "Conversation journal for thread {thread_id or 'unknown'} has an invalid image view for
    {message_id}. Restore the journal from a verified backup before starting Osimos.";
    "Conversation journal for thread {thread_id} has an invalid image attachment {prompt_id}.
    Restore the journal from a verified backup before starting Osimos."; "Conversation
    journal for thread {thread_id} has an invalid image attachment. Restore the journal from a
    verified backup before starting Osimos.".
    """
    journal = TranscriptJournal(tmp_path / "journal")
    view = journal.append_image_attachment("thread-1", "first", png_input())
    journal.append_message(
        "thread-1",
        {"message_id": "first", "role": "user", "image": view.model_dump(mode="json")},
        parent_id=None,
    )
    rows = records(journal, "thread-1")
    if damage == "duplicate":
        rows.insert(1, rows[0])
    elif damage == "missing-view":
        rows[1]["message"].pop("image")
    elif damage == "invalid-view":
        rows[1]["message"]["image"]["byte_count"] = "wrong type"
    elif damage == "attachment-keys":
        rows[0]["image"].pop("sha256")
    else:
        rows[0]["image"]["data_base64"] = "not base64"
    path = journal.path_for_thread("thread-1")
    path.write_text("\n".join(map(json.dumps, rows)) + "\n")
    before = path.read_bytes()
    with pytest.raises(TranscriptJournalUnavailable, match=message):
        journal.hydrate_threads()
    assert path.read_bytes() == before


def test_zero_byte_append_rolls_back(tmp_path: Path, monkeypatch) -> None:
    """SPEC D.2 082: 'incomplete transcript append' cannot acknowledge unpersisted history."""
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message("thread-1", {"message_id": "first"}, parent_id=None)
    path = journal.path_for_thread("thread-1")
    before = path.read_bytes()
    monkeypatch.setattr(transcript_module.os, "write", lambda *_: 0)
    with pytest.raises(OSError, match="incomplete transcript append"):
        journal.append_message("thread-1", {"message_id": "second"}, parent_id="first")
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "thread_id,prompt_id,message",
    [
        ("", "first", "thread_id must not be blank"),
        ("thread-1", "", "prompt_id must not be blank"),
    ],
)
def test_attachment_identity_is_required_before_write(
    tmp_path: Path,
    thread_id: str,
    prompt_id: str,
    message: str,
) -> None:
    """A-052: every persisted attachment has a restorable thread and message identity. M3GD /
    SPEC B.6 r14: exercised refusals: "prompt_id must not be blank"; "thread_id must not be
    blank".
    """
    journal = TranscriptJournal(tmp_path / "journal")
    with pytest.raises(ValueError, match=message):
        journal.append_image_attachment(thread_id, prompt_id, png_input())
    assert list(journal.root.iterdir()) == []


def test_cloud_export_does_not_claim_corrupt_utf8_is_restorable(tmp_path: Path) -> None:
    """A-121: an undecodable completed row blocks publishing an unrestorable journal. M3GD / SPEC
    B.6 r14: exercised refusal: "Conversation journal for thread {transcript.thread_id} is not
    UTF-8.".
    """
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message("thread-1", {"message_id": "first"}, parent_id=None)
    with journal.path_for_thread("thread-1").open("ab") as stream:
        stream.write(b"\xff\n")
    with pytest.raises(DamagedConversation, match="Backup is incomplete"):
        journal.cloud_records()


@pytest.mark.parametrize(
    "operation,message",
    [
        ("root", "Conversation journal cannot be read at"),
        ("file", "Conversation journal cannot read"),
    ],
)
def test_unreadable_journal_reports_the_unavailable_capture_boundary(
    tmp_path: Path,
    monkeypatch,
    operation: str,
    message: str,
) -> None:
    """SPEC D.2 082: report permission failure before accepting new journal history. M3GD / SPEC
    B.6 r14: exercised refusals: "Conversation journal cannot be read at {self._root}. Fix
    that directory, then run `osimos up` again."; "Conversation journal cannot read
    {filename}. Fix that file, then run `osimos up` again.".
    """
    journal = TranscriptJournal(tmp_path / "journal")
    journal.append_message("thread-1", {"message_id": "first"}, parent_id=None)

    def denied(*_, **__):
        raise PermissionError("denied")

    if operation == "root":
        monkeypatch.setattr(transcript_module.os, "listdir", denied)
    else:
        original = transcript_module.os.open

        def open_file(path, *args, **kwargs):
            if str(path).endswith(".jsonl"):
                return denied()
            return original(path, *args, **kwargs)

        monkeypatch.setattr(transcript_module.os, "open", open_file)
    with pytest.raises(TranscriptJournalUnavailable, match=message):
        journal.hydrate_threads()


@pytest.mark.parametrize("operation", ["hydrate", "tail", "append"])
def test_non_file_transcript_is_never_read_or_modified(tmp_path: Path, operation: str) -> None:
    """SPEC D.2 082: 'non-file transcript' / 'regular file' protects special file targets. M3GD /
    SPEC B.6 r14: exercised refusals: "Conversation journal contains a non-file transcript.
    Replace it with a verified journal file, then run `osimos up` again."; "transcript path
    must be a regular file".
    """
    journal = TranscriptJournal(tmp_path / "journal")
    path = journal.path_for_thread("thread-1")
    path.mkdir()
    with pytest.raises((ValueError, OSError, TranscriptJournalUnavailable)) as caught:
        if operation == "hydrate":
            journal.hydrate_threads()
        elif operation == "tail":
            journal.next_parent_id("thread-1")
        else:
            journal._open_append_descriptor("thread-1")
    assert any(
        text in str(caught.value) for text in ("non-file transcript", "regular file", "directory")
    )
    assert path.is_dir() and list(path.iterdir()) == []


@pytest.mark.parametrize("operation", ["read-symlink", "append-symlink", "append-fifo"])
def test_descriptor_open_cannot_follow_a_replaced_journal(tmp_path: Path, operation: str) -> None:
    """SPEC D.2 082 quotes 'transcript path must be a regular file' and 'Conversation journal
    contains a non-file transcript. Replace it with a verified journal file, then run
    `osimos up` again.': descriptor checks protect a swapped leaf.
    """
    journal = TranscriptJournal(tmp_path / "journals")
    path = journal.path_for_thread("thread")
    outside = tmp_path / "outside"
    outside.write_text("keep")
    if operation.endswith("symlink"):
        path.symlink_to(outside)
    else:
        os.mkfifo(path)
    with pytest.raises((ValueError, TranscriptJournalUnavailable)) as caught:
        if operation.startswith("read"):
            journal._read_file_rows(path.name)
        else:
            journal._open_append_descriptor("thread")
    assert "regular file" in str(caught.value) or "non-file transcript" in str(caught.value)
    assert outside.read_text() == "keep"


@pytest.mark.parametrize("kind", ["parent", "provider"])
@pytest.mark.parametrize(
    "action",
    [
        "read_messages",
        "read_image_attachment",
        "compaction_records",
        "current_thread",
        "thread_feet",
        "conversation_title",
        "next_parent_id",
        "transcript_tail",
        "extracted_tail",
        "front_prompts",
        "front_thread",
        "subscription_binding",
        "compaction_policy",
        "plan_compaction",
        "append_archive",
        "append_message",
        "append_image_attachment",
        "cloud_records",
    ],
)
def test_independent_journal_reserves_damaged_history(tmp_path, kind, action):
    """A-121: a second consumer must refuse work and preserve both kinds of damaged history."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message(
        "orchard", {"message_id": "u", "role": "user", "content": "Orchard"}, parent_id=None
    )
    journal.append_message(
        "orchard",
        {"message_id": "a", "role": "assistant", "content": "A", "run_id": "run", "partial": False},
        parent_id="u" if kind == "provider" else "missing",
    )
    if kind == "provider":
        journal.append_compaction_history("orchard", "run", [{"kind": "invalid-message"}])
    journal.append_message("garden", {"message_id": "g", "role": "user"}, parent_id=None)
    path = journal.path_for_thread("orchard")
    before = path.read_bytes()
    fresh = TranscriptJournal(journal.root)
    args = {
        "read_image_attachment": ("orchard", "u"),
        "front_thread": ("orchard", "env"),
        "append_message": ("orchard", {"message_id": "later"}),
        "cloud_records": (),
        "append_image_attachment": ("orchard", "pic", png_input()),
    }.get(action, ("orchard",))
    with pytest.raises(
        (DamagedConversation, TranscriptJournalUnavailable),
        match="verified backup|Backup is incomplete",
    ):
        getattr(fresh, action)(*args, **({"parent_id": "a"} if action == "append_message" else {}))
    assert path.read_bytes() == before
    assert fresh.current_thread("garden").messages[0]["message_id"] == "g"


@pytest.mark.asyncio
async def test_restore_updates_catalog_and_live_and_restarted_snapshot(tmp_path):
    """A-121: a complete restored file supplies the same real history live and after restart."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message(
        "orchard", {"message_id": "u", "role": "user", "content": "Orchard"}, parent_id=None
    )
    path = journal.path_for_thread("orchard")
    saved = path.read_bytes()
    journal.append_message("orchard", {"message_id": "bad"}, parent_id="lost")
    loop = RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    assert journal.catalog()[0].damage
    assert next(iter(path.parent.glob("*.jsonl"))) == path
    staged = tmp_path / "verified"
    staged.write_bytes(saved)
    staged.replace(path)
    assert not journal.catalog()[0].damage
    assert journal.current_thread("orchard").messages[0]["content"] == "Orchard"
    assert len(journal.cloud_records()) == 1
    for reader in [
        loop,
        RunLoop(
            RecordingRunner(), factory(Ids()), transcript_journal=TranscriptJournal(journal.root)
        ),
    ]:
        sink = Sink()
        await reader.request_snapshot("orchard", sink)
        assert sink.messages[-1].payload.messages[0]["content"] == "Orchard"
    journal.append_archive("orchard")
    assert path.read_bytes().startswith(saved)


def test_provider_damage_is_visible_before_and_after_startup(tmp_path):
    """A-121: "Invalid conversation model history. Restore from a verified backup."
    keeps an invalid checkpoint out of the catalog before and after startup.
    """
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message("orchard", {"message_id": "u", "role": "user"}, parent_id=None)
    journal.append_message(
        "orchard", {"message_id": "a", "role": "assistant", "run_id": "r"}, parent_id="u"
    )
    journal.append_compaction_history("orchard", "r", [{"kind": "invalid-message"}])
    before = journal.catalog()[0]
    RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    assert journal.catalog()[0].damage
    assert before.damage


@pytest.mark.parametrize("content", ["/model", "", [{"type": "image"}]])
def test_damaged_catalog_keeps_the_healthy_display_name(tmp_path, content):
    """A-121: a picture or slash command keeps the same recognizable navigation title."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message(
        "orchard", {"message_id": "u", "role": "user", "content": content}, parent_id=None
    )
    title = journal.catalog()[0].title
    journal.append_message("orchard", {"message_id": "bad"}, parent_id="missing")
    RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)
    assert journal.catalog()[0].title == title


def test_fifo_stops_daemon_startup(tmp_path):
    """A-121: the daemon cannot assign a special-file failure to a verified journal identity."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    os.mkfifo(journal.path_for_thread("orchard"))
    with pytest.raises(TranscriptJournalUnavailable, match="non-file"):
        RunLoop(RecordingRunner(), factory(Ids()), transcript_journal=journal)


def test_direct_mutations_cannot_change_a_damaged_provider_journal(tmp_path):
    """A-121: every direct writer, including bindings and worker records, preserves the original."""
    journal = TranscriptJournal(tmp_path / "transcripts")
    journal.append_message("orchard", {"message_id": "u", "role": "user"}, parent_id=None)
    journal.append_message(
        "orchard", {"message_id": "a", "role": "assistant", "run_id": "r"}, parent_id="u"
    )
    journal.append_compaction_history("orchard", "r", [{"kind": "invalid-message"}])
    path = journal.path_for_thread("orchard")
    before = path.read_bytes()
    error = factory(Ids()).create(MessageType.ERROR, {"code": "fixture", "message": "Fixture"})
    for method, args, kwargs in [
        ("append_event", (error,), {}),
        ("append_thread_context", (str(tmp_path),), {}),
        ("append_thread_location", (str(tmp_path),), {}),
        ("rewind", (None,), {}),
        ("record_unstarted_run", ("r", None), {}),
        (
            "append_extraction",
            (),
            dict(tail_message_id="a", working_summary="", open_loops=[], item_uids=[]),
        ),
        ("append_compaction_history", ("r", []), {}),
        ("bind_front_window", ("env",), {}),
        ("bind_front_prompt", ("env", "native", "m"), {}),
        ("bind_subscription", ({},), {}),
        ("append_compaction_record", ({},), {}),
        ("append_admission_outcomes", ({},), {}),
        ("append_plan_compaction", (), {}),
        ("append_compaction_policy", ({},), {}),
        ("append_worker_return", ("worker", "result", []), {}),
        ("append_return_cut", ({}, "result"), {}),
    ]:
        with pytest.raises(
            (DamagedConversation, TranscriptJournalUnavailable), match="verified backup"
        ):
            getattr(TranscriptJournal(journal.root), method)("orchard", *args, **kwargs)
        assert path.read_bytes() == before, method
    journal.append_message("healthy", {"message_id": "h", "role": "user"}, parent_id=None)
    assert TranscriptJournal(journal.root).idle_thread_ids(datetime.now(UTC)) == ["healthy"]
