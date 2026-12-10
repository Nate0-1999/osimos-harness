"""Local append-only capture for thread messages and daemon events."""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import shutil
import stat
import threading
import uuid
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from errno import ELOOP, ENOENT, ENOTDIR
from itertools import pairwise
from pathlib import Path
from typing import Any

from pydantic_ai.messages import (
    BinaryContent,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserContent,
    UserPromptPart,
)

from harness.commands import model_command_text, remember_command_text
from harness.envelope import Envelope, ImageInput, ImageView, StopReason, generate_ulid
from harness.project_path import validate_artificial_project_path

logger = logging.getLogger(__name__)


class TranscriptJournalUnavailable(RuntimeError):
    """The mandatory conversation journal cannot safely accept history."""


class _FilePermissionDenied(TranscriptJournalUnavailable):
    def __init__(self, message: str, rows: list[bytes]) -> None:
        super().__init__(message)
        self.rows = rows


class _ConflictingIdentity(TranscriptJournalUnavailable):
    def __init__(self) -> None:
        super().__init__(
            "Conversation journal identity cannot be isolated. Restore from a verified backup."
        )


# Only while interpreting one file's bytes, outside directory and lock operations.
_ROW_ERRORS = (
    TranscriptJournalUnavailable,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    OverflowError,
    RecursionError,
)


class DamagedConversation(RuntimeError):
    """Work is refused for this conversation alone."""


@dataclass(frozen=True, slots=True)
class ImageAttachment:
    """One validated immutable image attachment reconstructed from the journal."""

    prompt_id: str
    view: ImageView
    data: bytes


@dataclass(frozen=True, slots=True)
class HydratedTranscript:
    """One authoritative current thread reconstructed from append-only rows."""

    thread_id: str
    messages: tuple[dict[str, Any], ...]
    resolved_model: str | None
    project_key: str | None
    attachments: Mapping[str, ImageAttachment]
    project_label: str | None = None
    workspace_root: str | None = None
    current_location: str | None = None
    compaction_histories: Mapping[str, list[Any]] = field(default_factory=dict)
    repository: str | None = None
    model_history: tuple[object, ...] = ()
    title: str | None = None

    def conversation_title(self, fallback: str | None = None) -> str:
        return self.title or _conversation_title(self.messages, fallback)


def _conversation_title(messages, fallback: str | None = None) -> str:
    placeholder = "Restored conversation" if messages else "New thread"
    for message in messages:
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            if content.lstrip().startswith("/"):
                placeholder = "New thread"  # M3W5B-34: a slash command never names the thread.
                continue
            return " ".join(content.split())[:80]
    return placeholder if fallback is None else fallback


def _model_history(messages, checkpoints, attachments) -> tuple[object, ...]:
    history: list[object] = []
    for user, assistant in pairwise(messages):
        if (
            user.get("role") != "user"
            or assistant.get("role") != "assistant"
            or assistant.get("parentId") != user.get("message_id")
        ):
            continue
        checkpoint = checkpoints.get(assistant.get("run_id"))
        if checkpoint is not None:
            history = list(ModelMessagesTypeAdapter.validate_python(checkpoint))
            continue
        prompt = user.get("content")
        answer = assistant.get("content")
        if (
            user.get("state") != StopReason.END_TURN.value
            or assistant.get("partial") is not False
            or user.get("model_visible") is False
            or not isinstance(prompt, str)
            or not isinstance(answer, str)
            or model_command_text(prompt) is not None
            or remember_command_text(prompt) is not None
        ):
            continue
        user_content: str | list[UserContent] = prompt
        if "image" in user:
            prompt_id = user.get("message_id")
            if not isinstance(prompt_id, str):  # pragma: no cover - journal validation
                continue
            attachment = attachments.get(prompt_id)
            if attachment is None:  # pragma: no cover - journal validation
                continue
            user_content = [
                prompt,
                BinaryContent(
                    data=attachment.data,
                    media_type=attachment.view.media_type,
                ),
            ]
        history.extend(
            (
                # SD-072: a restored turn keeps its folders for the next compaction.
                ModelRequest(
                    [UserPromptPart(user_content)], metadata={"location": user.get("location")}
                ),
                ModelResponse([TextPart(answer)], metadata={"location": assistant.get("location")}),
            )
        )
    return tuple(history)


@dataclass(frozen=True, slots=True)
class JournalCloudRecord:
    thread_id: str
    sequence: int
    journal_line: str
    sha256: str


@dataclass(frozen=True, slots=True)
class TranscriptCatalogEntry:
    thread_id: str
    title: str
    created_at: str
    updated_at: str
    project_key: str | None
    project_label: str | None = None
    workspace_root: str | None = None
    current_location: str | None = None
    proposed_response: Mapping[str, Any] | None = None
    archived: bool = False
    # FL-205 / FL-206: the model, thinking level and strategy in force, filled from the run loop
    # where it is served.
    model: str | None = None
    effort: str | None = None
    policy: str | None = None
    damage: str | None = None
    recovered_save: str | None = None


class TranscriptJournal:
    """Durably append self-contained JSON records to one file per thread."""

    def __init__(
        self,
        root: Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._root = Path(os.path.abspath(root.expanduser()))
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        self._next_parent_ids: dict[str, str | None] = {}
        self._damaged: dict[str, TranscriptCatalogEntry] = {}
        self._restored: set[str] = set()
        self._checked: dict[str, tuple[int, int, int]] = {}
        # M3EX-37: a file's catalog entry is reused until its size or mtime changes.
        self._catalog_cache: dict[
            str, tuple[tuple[int, int, int], TranscriptCatalogEntry | None]
        ] = {}
        self._reject_git_ancestor()
        self._preflight()
        self._restore_stage = self._root.with_name(f".{self._root.name}.restore")
        if self._restore_stage.is_dir() and not self._restore_stage.is_symlink():
            # Finish local cleanup even when backup is Off or new conversations exist.
            self.restore_cloud_records(())

    @property
    def root(self) -> Path:
        return self._root

    def path_for_thread(self, thread_id: str) -> Path:
        """Map an opaque thread id to a traversal-safe stable filename."""

        return self._root / self._filename_for_thread(thread_id)

    def require_available(self, thread_id: str) -> None:
        filename = self._filename_for_thread(thread_id)
        with self._lock:
            try:
                stamp = self._stamp((self._root / filename).lstat())
            except FileNotFoundError:
                stamp = None
            if stamp is not None and stamp != self._checked.get(filename):
                self._inspect(filename)
                self._checked[filename] = stamp
            if entry := self._damaged.get(filename):
                # WALL files / A-121: keep work away from an identified damaged journal.
                raise DamagedConversation(entry.damage)

    @staticmethod
    def _stamp(status: os.stat_result) -> tuple[int, int, int]:
        return status.st_ino, status.st_size, status.st_ctime_ns

    def _inspect(
        self, filename: str
    ) -> tuple[HydratedTranscript | None, TranscriptCatalogEntry | None]:
        try:
            rows = self._read_file_rows(filename)
        except _FilePermissionDenied as exc:
            rows = exc.rows
        else:
            try:
                transcript, entry = self._project_rows(filename, rows)
            except _ROW_ERRORS as exc:
                if not isinstance(exc, TranscriptJournalUnavailable):
                    logger.warning("Cannot interpret %s (%s)", filename, type(exc).__name__)
            else:
                if transcript is not None and self._damaged.pop(filename, None) is not None:
                    self._restored.add(transcript.thread_id)
                    self._next_parent_ids.pop(transcript.thread_id, None)
                    self._catalog_cache.pop(filename, None)
                return transcript, entry
        # Check all surviving identity evidence before quarantining the file.
        entry = self._damaged_entry(filename, rows)
        if entry is not None:
            self._damaged[filename] = entry
        self._catalog_cache.pop(filename, None)
        return None, entry

    def take_restored_thread(self, thread_id: str) -> HydratedTranscript | None:
        """Reload a restored identity into the running daemon before it handles new work."""
        with self._lock:
            if thread_id not in self._restored:
                return None
            transcript = self.current_thread(thread_id)
            self._restored.discard(thread_id)
            return transcript

    def append_message(
        self,
        thread_id: str,
        message: Mapping[str, Any],
        *,
        parent_id: str | None,
        advance_tail: bool = True,
    ) -> None:
        """Append one immutable snapshot of a C.7 transcript message."""

        captured = deepcopy(dict(message))
        captured["parentId"] = parent_id
        message_id = self._message_id(captured)
        if parent_id == message_id:
            # WALL files / D.2 082: a self-parent makes the durable branch unreadable.
            raise ValueError("A conversation message cannot be its own parent.")
        with self._lock:
            if thread_id not in self._next_parent_ids:
                self._next_parent_ids[thread_id] = self._read_last_tail_id(thread_id)
            tail_message_id = message_id if advance_tail else self._next_parent_ids[thread_id]
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "message",
                    "message": captured,
                    "tail_message_id": tail_message_id,
                },
            )
            self._next_parent_ids[thread_id] = tail_message_id

    def append_image_attachment(
        self,
        thread_id: str,
        prompt_id: str,
        image: ImageInput,
    ) -> ImageView:
        """Append exact image bytes once before its compact prompt message. [A-052]"""

        self._require_thread_id(thread_id)
        self._require_prompt_id(prompt_id)
        validated = ImageInput.model_validate(image.model_dump(mode="json"))
        view = validated.view()
        with self._lock:
            descriptor = self._open_append_descriptor(thread_id)
            locked = False
            try:
                # Uniqueness is a file invariant, not a process invariant. Keep
                # one exclusive advisory lock across read, compare, and append.
                fcntl.flock(descriptor, fcntl.LOCK_EX)
                locked = True
                transcript = self._hydrate_rows(
                    self._filename_for_thread(thread_id),
                    self._read_descriptor_rows(descriptor, self._filename_for_thread(thread_id)),
                )
                existing = None if transcript is None else transcript.attachments.get(prompt_id)
                if existing is not None:
                    if existing.view != view or existing.data != validated.decoded_bytes():
                        # WALL files / A-052: preserve exact image bytes and their message link.
                        raise TranscriptJournalUnavailable(
                            f"Conversation journal for thread {thread_id} changes image "
                            f"attachment {prompt_id}. Restore the journal from a verified backup "
                            "before starting Osimos."
                        )
                    return existing.view
                encoded = self._encode_record(
                    thread_id,
                    {
                        "version": 1,
                        "record_type": "attachment",
                        "prompt_id": prompt_id,
                        "image": {
                            **view.model_dump(mode="json"),
                            "data_base64": validated.data_base64,
                        },
                    },
                )
                self._append_encoded_locked(descriptor, encoded)
            finally:
                if locked:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                os.close(descriptor)
        return view

    def read_image_attachment(
        self,
        thread_id: str,
        prompt_id: str,
    ) -> ImageAttachment | None:
        """Read one journal-backed image for the local authenticated owner surface."""

        self.require_available(thread_id)
        self._require_thread_id(thread_id)
        self._require_prompt_id(prompt_id)
        with self._lock:
            return self._existing_attachments(thread_id).get(prompt_id)

    def append_event(self, thread_id: str, envelope: Envelope) -> None:
        """Append one daemon-authored C.7 event, whether or not a client is attached."""

        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "event",
                    "event": envelope.model_dump(mode="json"),
                },
            )

    def append_thread_context(
        self,
        thread_id: str,
        project_key: str,
        *,
        project_label: str | None = None,
        workspace_root: str | None = None,
        current_location: str | None = None,
        repository: str | None = None,
    ) -> None:
        """Append immutable thread feet before exposing the thread."""

        canonical = validate_artificial_project_path(project_key)
        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "thread_context",
                    "project_key": canonical,
                    "project_label": project_label,
                    "workspace_root": workspace_root,
                    "current_location": current_location,
                    "repository": repository,
                },
            )

    def append_thread_location(self, thread_id: str, current_location: str) -> None:
        """Append a successful movement so restart restores this thread alone."""

        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "thread_location",
                    "current_location": current_location,
                },
            )

    def next_parent_id(self, thread_id: str) -> str | None:
        """Return only the durable tail message id; never hydrate thread state."""

        self._require_thread_id(thread_id)
        self.require_available(thread_id)
        with self._lock:
            if thread_id not in self._next_parent_ids:
                self._next_parent_ids[thread_id] = self._read_last_tail_id(thread_id)
            return self._next_parent_ids[thread_id]

    def read_messages(self, thread_id: str) -> list[dict[str, Any]]:
        """Read the immutable message snapshots for an extraction pass."""

        self.require_available(thread_id)
        self._require_thread_id(thread_id)
        path = self.path_for_thread(thread_id)
        try:
            with path.open("rb") as stream:
                rows = stream.readlines()
        except FileNotFoundError:
            return []
        messages: list[dict[str, Any]] = []
        for raw in rows:
            try:
                row = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if (
                not isinstance(row, dict)
                or row.get("thread_id") != thread_id
                or (row.get("record_type") != "message")
            ):
                continue
            message = row.get("message")
            if isinstance(message, dict):
                messages.append(deepcopy(message))
        return messages

    def rewind(self, thread_id: str, parent_id: str | None) -> HydratedTranscript:
        """Move the durable branch cursor; every abandoned message remains in the journal."""
        return self._move_cursor(thread_id, parent_id, record_type="rewind")

    def record_unstarted_run(self, thread_id: str, run_id: str, tail_id: str | None) -> None:
        """Withdraw this run while preserving the conversation's native session."""
        self._move_cursor(thread_id, tail_id, record_type="unstarted_run", run_id=run_id)

    def _move_cursor(
        self, thread_id: str, tail_id: str | None, **record: str
    ) -> HydratedTranscript:
        with self._lock:
            self._append(
                thread_id,
                {"version": 1, **record, "tail_message_id": tail_id},
            )
            self._next_parent_ids[thread_id] = tail_id
            transcript = self._hydrate_file(self._filename_for_thread(thread_id))
            # WALL ADR-016: an appended branch cursor must rehydrate its durable journal.
            assert transcript is not None
            return transcript

    def thread_feet(self, thread_id: str) -> tuple[str | None, str | None]:
        """Read the durable project and latest location for compaction provenance."""

        self.require_available(thread_id)
        filename = self._filename_for_thread(thread_id)
        transcript = self._hydrate_file(filename)
        if transcript is None:
            return None, None
        return transcript.project_key, transcript.current_location

    def conversation_title(self, thread_id: str) -> str:
        """Read this branch's catalog title without substituting a navigation placeholder."""
        self.require_available(thread_id)
        transcript = self._hydrate_file(self._filename_for_thread(thread_id))
        return transcript.conversation_title(fallback="") if transcript else ""

    def current_thread(self, thread_id: str) -> HydratedTranscript | None:
        """Read one conversation at its current durable branch cursor."""
        with self._lock:
            self.require_available(thread_id)
            if not self.path_for_thread(thread_id).exists():
                return None
            return self._hydrate_file(self._filename_for_thread(thread_id))

    def hydrate_threads(
        self,
        *,
        isolate_damage: bool = False,
    ) -> tuple[HydratedTranscript, ...]:
        """Reconstruct every current transcript branch from durable journal rows."""

        with self._lock:
            try:
                root_descriptor = self._open_root_descriptor()
                try:
                    filenames = sorted(os.listdir(root_descriptor))
                finally:
                    os.close(root_descriptor)
            except TranscriptJournalUnavailable:
                raise
            except OSError as exc:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal cannot be read at {self._root}. "
                    "Fix that directory, then run `osimos up` again."
                ) from exc

            hydrated: list[HydratedTranscript] = []
            for filename in filenames:
                if not self._is_transcript_filename(filename):
                    continue
                transcript = (
                    self._inspect(filename)[0] if isolate_damage else self._hydrate_file(filename)
                )
                if transcript is not None:
                    hydrated.append(transcript)
            return tuple(hydrated)

    def _damaged_entry(self, filename: str, rows: list[bytes]) -> TranscriptCatalogEntry | None:
        thread_id = None
        messages = []
        for raw in rows:
            try:
                row = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                continue
            if not isinstance(row, dict) or ("thread_id" not in row and "record_type" not in row):
                continue
            candidate = row.get("thread_id")
            if not isinstance(candidate, str) or not candidate.strip():
                continue
            try:
                claimed = self._filename_for_thread(candidate)
            except UnicodeEncodeError:
                continue
            if claimed != filename:
                # WALL files / A-121: conflicting identity is a whole-journal refusal.
                raise _ConflictingIdentity()
            thread_id = candidate
            message = row.get("message")
            if row.get("record_type") == "message" and isinstance(message, dict):
                messages.append(message)
        if thread_id is None:
            return None
        modified = datetime.fromtimestamp((self._root / filename).lstat().st_mtime, UTC)
        stamp = self._browser_timestamp(modified.isoformat())
        return TranscriptCatalogEntry(
            thread_id,
            _conversation_title(messages),
            stamp,
            stamp,
            None,
            damage="Damaged conversation. Restore its journal from a verified backup.",
        )

    def cloud_records(self) -> tuple[JournalCloudRecord, ...]:
        """Return exact, ordered fsynced lines for the optional Palace projection."""

        with self._lock:
            transcripts = self.hydrate_threads(isolate_damage=True)
            if self._damaged:
                # WALL files / A-121: a partial projection is not a verified recovery copy.
                raise DamagedConversation("Backup is incomplete while a conversation is damaged.")
            records: list[JournalCloudRecord] = []
            for transcript in sorted(transcripts, key=lambda item: item.thread_id):
                filename = self._filename_for_thread(transcript.thread_id)
                for sequence, raw in enumerate(self._read_file_rows(filename), start=1):
                    try:
                        line = raw.decode("utf-8")
                    except UnicodeDecodeError as exc:
                        # WALL files / D.2 082: reject an unsafe journal before appending.
                        raise TranscriptJournalUnavailable(
                            f"Conversation journal for thread {transcript.thread_id} is not UTF-8."
                        ) from exc
                    records.append(
                        JournalCloudRecord(
                            thread_id=transcript.thread_id,
                            sequence=sequence,
                            journal_line=line,
                            sha256=hashlib.sha256(raw).hexdigest(),
                        )
                    )
            return tuple(records)

    def has_local_history(self) -> bool:
        """A damaged journal still owns its identity during startup restore."""
        return bool(self.hydrate_threads(isolate_damage=True) or self._damaged)

    def restore_cloud_records(self, records: tuple[JournalCloudRecord, ...]) -> int:
        """Restore exact Palace rows only into a journal with no local conversations."""

        with self._lock:
            existing = [
                name for name in os.listdir(self._root) if self._is_transcript_filename(name)
            ]
            if existing and records:
                # WALL files / D.2 082: restore verified rows into an empty journal.
                raise TranscriptJournalUnavailable(
                    "Conversation resurrection refuses to overwrite existing local transcripts."
                )
            grouped: dict[str, list[JournalCloudRecord]] = {}
            for record in records:
                self._require_thread_id(record.thread_id)
                raw = record.journal_line.encode("utf-8")
                if "\n" in record.journal_line or "\r" in record.journal_line:
                    # WALL files / D.2 082: restore verified rows into an empty journal.
                    raise TranscriptJournalUnavailable("Palace transcript row contains a newline.")
                if hashlib.sha256(raw).hexdigest() != record.sha256:
                    # WALL files / D.2 082: restore verified rows into an empty journal.
                    raise TranscriptJournalUnavailable(
                        "Palace transcript row has a changed digest."
                    )
                try:
                    row = json.loads(record.journal_line)
                except json.JSONDecodeError as exc:
                    # WALL files / D.2 082: restore verified rows into an empty journal.
                    raise TranscriptJournalUnavailable(
                        "Palace transcript row is not JSON."
                    ) from exc
                if not isinstance(row, dict) or row.get("thread_id") != record.thread_id:
                    # WALL files / D.2 082: restore verified rows into an empty journal.
                    raise TranscriptJournalUnavailable(
                        "Palace transcript row changes thread identity."
                    )
                grouped.setdefault(record.thread_id, []).append(record)
            for thread_id, rows in grouped.items():
                if [row.sequence for row in rows] != list(range(1, len(rows) + 1)):
                    # WALL files / D.2 082: restore verified rows into an empty journal.
                    raise TranscriptJournalUnavailable(
                        f"Palace transcript for thread {thread_id} has a sequence gap."
                    )
            stage = self._restore_stage

            def discard_stage() -> None:
                # A crash can leave unrelated entries in the stage just before publication.
                if stage.is_dir() and not stage.is_symlink():
                    for entry in stage.iterdir():
                        if self._is_transcript_filename(entry.name):
                            continue
                        target = self._root / entry.name
                        if os.path.lexists(target):
                            # Both versions survived a crash (e.g. Finder recreated its file).
                            recovered = self._root / f".restore-recovered-{uuid.uuid4().hex}"
                            recovered.mkdir(mode=0o700)
                            target = recovered / entry.name
                        entry.rename(target)
                    shutil.rmtree(stage)

            with ExitStack() as cleanup:
                parent = os.open(self._root.parent, os.O_RDONLY | os.O_DIRECTORY)
                cleanup.callback(os.close, parent)
                # Serialize recovery of the same staging directory across starts.
                fcntl.flock(parent, fcntl.LOCK_EX)
                discard_stage()
                if not grouped:
                    return 0
                cleanup.callback(discard_stage)
                staged = TranscriptJournal(stage)
                for thread_id, rows in grouped.items():
                    path = staged.path_for_thread(thread_id)
                    with path.open("xb") as stream:
                        os.chmod(path, 0o600)
                        for row in rows:
                            stream.write(row.journal_line.encode("utf-8") + b"\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                staged.hydrate_threads()
                for entry in self._root.iterdir():
                    if not self._is_transcript_filename(entry.name):
                        entry.rename(stage / entry.name)
                directory = os.open(stage, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                # POSIX directory replacement also refuses a concurrent local append.
                os.replace(stage, self._root)
                os.fsync(parent)
            return sum(len(rows) for rows in grouped.values())

    def catalog(self) -> tuple[TranscriptCatalogEntry, ...]:
        """Derive browser navigation from journal rows, never a second history store.

        M3EX-37: the visualization samples this every 2 s; only files that changed since
        the last call are read again.
        """

        with self._lock:
            try:
                root_descriptor = self._open_root_descriptor()
                try:
                    stamps = {}
                    for filename in os.listdir(root_descriptor):
                        if self._is_transcript_filename(filename):
                            status = os.stat(
                                filename, dir_fd=root_descriptor, follow_symlinks=False
                            )
                            stamps[filename] = self._stamp(status)
                finally:
                    os.close(root_descriptor)
            except TranscriptJournalUnavailable:
                raise
            except OSError as exc:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal cannot be read at {self._root}. "
                    "Fix that directory, then run `osimos up` again."
                ) from exc
            for filename in set(self._catalog_cache) - set(stamps):
                del self._catalog_cache[filename]
            for filename, stamp in sorted(stamps.items()):
                cached = self._catalog_cache.get(filename)
                if cached is None or cached[0] != stamp:
                    self._catalog_cache[filename] = (stamp, self._inspect(filename)[1])
                    self._checked[filename] = stamp
            # Recovery can happen in the catalog read itself, or before a cold restart.
            recoveries = {}
            for fragment in self._root.glob("*.jsonl.incomplete-*"):
                filename, _, incident = fragment.name.partition(".incomplete-")
                recoveries[filename] = max(incident, recoveries.get(filename, ""))
            entries = [
                replace(entry, recovered_save=recoveries[name]) if name in recoveries else entry
                for name, (_, entry) in self._catalog_cache.items()
                if entry is not None
            ]
        return tuple(sorted(entries, key=lambda item: item.updated_at, reverse=True))

    def _project_rows(
        self, filename: str, raw_rows: list[bytes]
    ) -> tuple[HydratedTranscript | None, TranscriptCatalogEntry | None]:
        transcript = self._hydrate_rows(filename, raw_rows)
        if transcript is None:
            return None, None
        rows = [json.loads(raw) for raw in raw_rows]
        archived = False
        for row in rows:
            if row.get("record_type") == "thread_archive":
                archived = True
            elif (
                row.get("record_type") == "message" and row.get("message", {}).get("role") == "user"
            ):
                archived = False
        times = [row.get("captured_at") for row in rows if isinstance(row.get("captured_at"), str)]
        return transcript, TranscriptCatalogEntry(
            thread_id=transcript.thread_id,
            title=transcript.conversation_title(),
            created_at=self._browser_timestamp(times[0]),
            updated_at=self._browser_timestamp(times[-1]),
            project_key=transcript.project_key,
            project_label=transcript.project_label,
            workspace_root=transcript.workspace_root,
            current_location=transcript.current_location,
            proposed_response=self._outstanding_proposed_response(transcript.messages),
            archived=archived,
        )

    def append_archive(self, thread_id: str) -> None:
        """M3FX / FL-124: archive navigation without deleting its source conversation."""
        with self._lock:
            self._append(thread_id, {"version": 1, "record_type": "thread_archive"})

    def rename_thread(self, thread_id: str, title: str) -> None:
        with self._lock:
            self._append(thread_id, {"version": 1, "record_type": "thread_title", "title": title})

    @staticmethod
    def _outstanding_proposed_response(
        messages: tuple[dict[str, Any], ...],
    ) -> Mapping[str, Any] | None:
        """Project one current Deck card without creating another history store."""

        fired = {
            proposed["proposal_run_id"]
            for message in messages
            if message.get("role") == "user"
            if isinstance((proposed := message.get("proposed_response")), Mapping)
            if isinstance(proposed.get("proposal_run_id"), str)
        }
        latest: dict[str, Any] | None = None
        for message in messages:
            run_id = message.get("run_id")
            if (
                message.get("role") != "assistant"
                or message.get("partial") is not False
                or not isinstance(run_id, str)
                or run_id in fired
            ):
                continue
            events = message.get("events")
            if not isinstance(events, list):
                continue
            for event in events:
                if not isinstance(event, Mapping) or (
                    event.get("event_kind") != "proposed_response"
                    or event.get("proposal_run_id") != run_id
                    or not isinstance(event.get("primary"), str)
                    or not isinstance(event.get("alternatives"), list)
                    or not all(isinstance(item, str) for item in event["alternatives"])
                    or not isinstance(event.get("created_at"), str)
                ):
                    continue
                latest = {
                    "proposal_run_id": run_id,
                    "primary": event["primary"],
                    "alternatives": list(event["alternatives"]),
                    "created_at": event["created_at"],
                    "assistant_text": message.get("content", ""),
                }
        return latest

    @staticmethod
    def _browser_timestamp(value: str) -> str:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def transcript_tail(self, thread_id: str) -> str | None:
        """Return the durable tail identity used for idempotent archive extraction."""

        return self.next_parent_id(thread_id)

    def append_extraction(
        self,
        thread_id: str,
        *,
        tail_message_id: str,
        working_summary: str,
        open_loops: list[str],
        item_uids: list[str],
    ) -> None:
        """Journal a completed archive extraction against its exact durable tail."""

        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "extraction",
                    "tail_message_id": tail_message_id,
                    "working_summary": working_summary,
                    "open_loops": list(open_loops),
                    "item_uids": list(item_uids),
                },
            )

    def extracted_tail(self, thread_id: str) -> str | None:
        """Return the most recently completed extraction tail, if any."""

        self.require_available(thread_id)
        path = self.path_for_thread(thread_id)
        try:
            rows = path.read_bytes().splitlines()
        except FileNotFoundError:
            return None
        for raw in reversed(rows):
            try:
                row = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if row.get("record_type") == "extraction" and row.get("thread_id") == thread_id:
                tail = row.get("tail_message_id")
                return tail if isinstance(tail, str) and tail else None
        return None

    def append_compaction_history(self, thread_id: str, run_id: str, history: list[Any]) -> None:
        """Persist the compacted provider history without replacing the readable transcript."""
        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "compaction_history",
                    "run_id": run_id,
                    "history": history,
                },
            )

    def front_prompts(self, thread_id: str) -> dict[str, str]:
        """Map T3 message IDs to the ordinary prompt IDs that survive restart."""
        self.require_available(thread_id)
        with self._lock:
            if not self.path_for_thread(thread_id).exists():
                return {}
            rows = map(json.loads, self._read_file_rows(self._filename_for_thread(thread_id)))
            return {
                r["native_message"]: r["prompt_id"]
                for r in rows
                if r.get("record_type") == "t3_front"
            }

    def front_thread(self, thread_id: str, environment: str) -> str | None:
        self.require_available(thread_id)
        with self._lock:
            rows = self._read_file_rows(self._filename_for_thread(thread_id))
            for raw in reversed(rows):
                row = json.loads(raw)
                if (
                    row.get("record_type") in {"t3_front", "t3_window"}
                    and row["environment"] == environment
                ):
                    return row["native_thread"]
            return None

    def bind_front_window(self, thread_id: str, environment: str) -> None:
        """An existing journal keeps its identity when its T3 window is created."""
        with self._lock:
            if self.front_thread(thread_id, environment) is None:
                self._append(
                    thread_id,
                    {
                        "version": 1,
                        "record_type": "t3_window",
                        "native_thread": thread_id,
                        "environment": environment,
                    },
                )

    def bind_front_prompt(self, thread_id, environment, native_thread, native_message):
        with self._lock:
            prior = self.front_prompts(thread_id).get(native_message)
            if prior is not None:
                return prior
            prompt_id = generate_ulid()
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "t3_front",
                    "environment": environment,
                    "native_thread": native_thread,
                    "native_message": native_message,
                    "prompt_id": prompt_id,
                },
            )
            return prompt_id

    def bind_subscription(self, thread_id: str, binding: dict[str, str]) -> None:
        """A-095: persist native identities before a prompt can be accepted remotely."""
        with self._lock:
            self._append(thread_id, {"version": 1, "record_type": "subscription", **binding})

    def subscription_binding(self, thread_id: str) -> dict | None:
        self.require_available(thread_id)
        with self._lock:
            if not self.path_for_thread(thread_id).exists():
                return None
            rows = self._read_file_rows(self._filename_for_thread(thread_id))
            for raw in reversed(rows):
                row = json.loads(raw)
                kind = row.get("record_type")
                if kind == "subscription":
                    return row
                if kind == "rewind":
                    return None
                payload = row.get("event", {}).get("payload", {})
                change = payload.get("event", payload)
                if change.get("event_kind") == "model_change":
                    return None
        return None

    def append_compaction_record(self, thread_id: str, record: dict[str, Any]) -> None:
        """v2.133: a compaction's original span beside the facts drawn from it."""
        with self._lock:
            self._append(thread_id, {"version": 1, "record_type": "compaction_record", **record})

    def compaction_records(self, thread_id: str) -> list[dict[str, Any]]:
        """Every compaction record of a thread, oldest first."""
        self.require_available(thread_id)
        path = self.path_for_thread(thread_id)
        if not path.exists():
            return []
        with self._lock:
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        delayed = {
            row["run_id"]: row for row in rows if row.get("record_type") == "deferred_extraction"
        }
        outcomes = {}
        for row in rows:
            if row.get("record_type") == "admission_outcomes":
                outcomes.update(row["outcomes"])
        records = [row for row in rows if row.get("record_type") == "compaction_record"]
        for record in records:
            if record.get("run_id") in delayed:
                update = delayed[record["run_id"]]
                reason = update.get("waiting_reason")
                record.update(
                    facts=update["facts"], extraction_deferred=bool(reason), extraction_error=reason
                )
                if update.get("fallback_from"):
                    record.update(model=update["model"], fallback_from=update["fallback_from"])
            for fact in record.get("facts", []):
                if fact.get("candidate_id") in outcomes:
                    fact["outcome"] = outcomes[fact["candidate_id"]]
        return records

    def append_deferred_extraction(self, thread_id, run_id, result=None, *, waiting_reason=None):
        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "deferred_extraction",
                    "run_id": run_id,
                    "facts": result.facts if result else [],
                    **(
                        {"model": result.model, "fallback_from": result.fallback_from}
                        if result and result.fallback_from
                        else {}
                    ),
                    **({"waiting_reason": waiting_reason} if waiting_reason else {}),
                },
            )

    def append_admission_outcomes(self, thread_id: str, outcomes: dict) -> None:
        with self._lock:
            self._append(
                thread_id, {"version": 1, "record_type": "admission_outcomes", "outcomes": outcomes}
            )

    def compaction_policy(self, thread_id: str) -> dict[str, Any]:
        """Restore the owner's latest compaction choices from this thread's journal."""
        self.require_available(thread_id)
        path = self.path_for_thread(thread_id)
        if not path.exists():
            return {}
        with self._lock:
            for line in reversed(path.read_text(encoding="utf-8").splitlines()):
                row = json.loads(line)
                if row.get("record_type") == "compaction_policy":
                    # Owner 2026-10-07: summarize became the default; a saved choice keeps it.
                    if row["policy"].get("strategy") == "summarize":
                        return {**row["policy"], "strategy": "memories-then-drop"}
                    return row["policy"]
        return {}

    def plan_compaction(self, thread_id: str) -> dict[str, Any]:
        self.require_available(thread_id)
        path = self.path_for_thread(thread_id)
        if path.exists():
            with self._lock:
                for line in reversed(path.read_text(encoding="utf-8").splitlines()):
                    row = json.loads(line)
                    if row.get("record_type") == "plan_compaction":
                        return row
        return {}

    def append_plan_compaction(self, thread_id: str, **record) -> None:
        with self._lock:
            self._append(thread_id, {"version": 1, "record_type": "plan_compaction", **record})

    def append_compaction_policy(self, thread_id: str, policy: dict[str, Any]) -> None:
        """Version compaction controls without changing or deleting prior choices."""
        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "compaction_policy",
                    "policy": policy,
                },
            )

    def append_swarm(self, thread_id: str, edge: dict, details: dict) -> None:
        with self._lock:
            self._append(
                thread_id,
                {"version": 1, "record_type": "swarm_action", "edge": edge, "details": details},
            )

    def append_worker_return(
        self,
        thread_id: str,
        worker_id: str,
        result: str,
        history: list[Any],
        *,
        failed: bool = False,
    ) -> None:
        """D.2 153: full worker output stays here, never in the parent's provider history.
        A-090: a worker that failed leaves what failed as its result, and its work so far."""
        with self._lock:
            self._append(
                thread_id,
                {
                    "version": 1,
                    "record_type": "worker_failure" if failed else "worker_return",
                    "worker_id": worker_id,
                    "result": result,
                    "history": history,
                },
            )

    def append_return_cut(self, thread_id: str, cut: dict[str, Any], result: str) -> None:
        """FL-198: a return over its share is refused or sent back; its full text stays here."""
        with self._lock:
            self._append(
                thread_id,
                {"version": 1, "record_type": "return_cut", "cut": cut, "result": result},
            )

    def idle_thread_ids(self, cutoff: datetime, *, only: str | None = None) -> list[str]:
        """List transcript threads whose last captured message predates cutoff."""

        found: list[str] = []
        if not self._root.exists():
            return found
        paths = [self.path_for_thread(only)] if only else sorted(self._root.glob("*.jsonl"))
        for path in paths:
            try:
                rows = path.read_bytes().splitlines()
            except OSError:
                continue
            thread_id: str | None = None
            captured_by_message = {}
            for raw in rows:
                try:
                    row = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict) or row.get("record_type") != "message":
                    continue
                value = row.get("thread_id")
                captured = row.get("captured_at")
                if not isinstance(value, str) or not isinstance(captured, str):
                    continue
                try:
                    instant = datetime.fromisoformat(captured)
                except ValueError:
                    continue
                message = row.get("message")
                if isinstance(message, dict) and isinstance(message.get("message_id"), str):
                    thread_id = value
                    captured_by_message[message["message_id"]] = instant
            if thread_id is not None:
                try:
                    self.require_available(thread_id)
                except DamagedConversation:
                    continue
            tail = self.transcript_tail(thread_id) if thread_id is not None else None
            last_message_at = captured_by_message.get(tail)
            if (
                thread_id is not None
                and last_message_at is not None
                and last_message_at <= cutoff
                and self.extracted_tail(thread_id) != tail
            ):
                found.append(thread_id)
        return found

    def _append(self, thread_id: str, record: dict[str, object]) -> None:
        encoded = self._encode_record(thread_id, record)
        descriptor = self._open_append_descriptor(thread_id)
        locked = False
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            locked = True
            filename = self._filename_for_thread(thread_id)
            status = os.fstat(descriptor)
            if self._stamp(status) != self._checked.get(filename):
                # Direct writers can open a journal without the daemon's startup pass.
                if status.st_size:
                    self._hydrate_rows(filename, self._read_descriptor_rows(descriptor, filename))
            self._append_encoded_locked(descriptor, encoded)
            self._checked[filename] = self._stamp(os.fstat(descriptor))
        finally:
            if locked:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _encode_record(self, thread_id: str, record: dict[str, object]) -> bytes:
        captured_at = self._clock()
        row = {
            **record,
            "captured_at": captured_at.isoformat(),
            "thread_id": thread_id,
        }
        return (
            json.dumps(
                row,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            + b"\n"
        )

    def _append_encoded_locked(self, descriptor: int, encoded: bytes) -> None:
        file_size = os.fstat(descriptor).st_size
        if file_size and os.pread(descriptor, 1, file_size - 1) != b"\n":
            try:
                self._write_all(descriptor, b"\n")
                os.fsync(descriptor)
                file_size += 1
            except BaseException:
                os.ftruncate(descriptor, file_size)
                try:
                    os.fsync(descriptor)
                except OSError:
                    pass
                raise
        record_start = file_size
        try:
            self._write_all(descriptor, encoded)
            os.fsync(descriptor)
        except BaseException:
            os.ftruncate(descriptor, record_start)
            try:
                os.fsync(descriptor)
            except OSError:
                pass
            raise

    def _preflight(self) -> None:
        filename = f".journal-preflight-{uuid.uuid4().hex}"
        root_descriptor: int | None = None
        descriptor: int | None = None
        created = False
        failure: BaseException | None = None
        try:
            root_descriptor = self._open_root_descriptor()
            descriptor = os.open(
                filename,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=root_descriptor,
            )
            created = True
            os.fchmod(descriptor, 0o600)
            self._write_all(descriptor, b"osimos journal preflight\n")
            os.fsync(descriptor)
        except BaseException as exc:
            failure = exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if root_descriptor is not None:
                if created:
                    try:
                        os.unlink(filename, dir_fd=root_descriptor)
                    except BaseException as exc:
                        if failure is None:
                            failure = exc
                    else:
                        try:
                            os.fsync(root_descriptor)
                        except BaseException as exc:
                            if failure is None:
                                failure = exc
                os.close(root_descriptor)
        if failure is not None:
            if isinstance(failure, TranscriptJournalUnavailable):
                raise failure
            if not isinstance(failure, Exception):
                # WALL files / D.2 082: finish journal cleanup before propagating interruption.
                raise failure
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise TranscriptJournalUnavailable(
                f"Conversation journal is not writable at {self._root}. "
                "Fix that directory's permissions, then run `osimos up` again."
            ) from failure

    def _hydrate_file(self, filename: str) -> HydratedTranscript | None:
        return self._hydrate_rows(filename, self._read_file_rows(filename))

    def _hydrate_rows(
        self,
        filename: str,
        rows: list[bytes],
    ) -> HydratedTranscript | None:
        thread_id: str | None = None
        latest_messages: dict[str, dict[str, Any]] = {}
        recovered_runs: dict[str, str] = {}
        run_authors: dict[str, str] = {}
        attachments: dict[str, ImageAttachment] = {}
        message_image_rows: list[tuple[str, object, bool, object]] = []
        tail_message_id: str | None = None
        saw_tail = False
        saw_cursor_move = False
        saw_message_row = False
        resolved_model: str | None = None
        project_key: str | None = None
        project_label: str | None = None
        workspace_root: str | None = None
        current_location: str | None = None
        repository: str | None = None
        compaction_histories: dict[str, list[Any]] = {}

        unreadable = False
        title = None
        for raw in rows:
            try:
                row = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                unreadable = True
                continue
            if not isinstance(row, dict):
                unreadable = True
                continue
            candidate = row.get("thread_id")
            if not isinstance(candidate, str) or not candidate.strip():
                unreadable = True
                continue
            if self._filename_for_thread(candidate) != filename:
                # WALL files / A-121: an ambiguous journal identity stops startup.
                raise _ConflictingIdentity()
            if thread_id is None:
                thread_id = candidate
            elif candidate != thread_id:
                continue
            if not isinstance(row.get("record_type"), str) or not row["record_type"]:
                unreadable = True
                continue

            if row.get("record_type") == "message":
                saw_message_row = True
                message = row.get("message")
                if not isinstance(message, dict):
                    # WALL files / A-121: a malformed saved message invalidates this history.
                    raise TranscriptJournalUnavailable(
                        "Conversation journal contains an unreadable transcript. "
                        "Restore the journal from a verified backup before starting Osimos."
                    )
                try:
                    message_id = self._message_id(message)
                except ValueError:
                    unreadable = True
                    continue
                parent_id = message.get("parentId")
                if parent_id is not None and (not isinstance(parent_id, str) or not parent_id):
                    unreadable = True
                    continue
                if parent_id == message_id:
                    previous = latest_messages.get(message_id)
                    run = message.get("run_id")
                    if (
                        previous is not None
                        and "parentId" in previous
                        and previous["parentId"] != message_id
                        and previous.get("role") == message.get("role") == "user"
                        and isinstance(message.get("content"), str)
                        and previous.get("content") == message.get("content")
                        and isinstance(run, str)
                        and run
                        and (
                            recovered_runs.get(message_id) == previous.get("run_id") == run
                            or (
                                previous.get("state") == message.get("state") == "queued"
                                and isinstance(previous.get("run_id"), str)
                                and previous.get("run_id") != run
                                and tail_message_id == message_id
                            )
                        )
                    ):
                        # D.2 082: old retries copied their own ID from the tail. The
                        # preceding capture still supplies the parent for this run.
                        message["parentId"] = previous["parentId"]
                        checkpoint = message.get("checkpoint")
                        if (
                            isinstance(checkpoint, dict)
                            and checkpoint.get("parent_id") == message_id
                        ):
                            checkpoint["parent_id"] = previous["parentId"]
                        recovered_runs[message_id] = run
                message_image_rows.append(
                    (
                        message_id,
                        message.get("role"),
                        "image" in message,
                        deepcopy(message.get("image")),
                    )
                )
                latest_messages[message_id] = deepcopy(message)
                if "tail_message_id" in row:
                    candidate_tail = row["tail_message_id"]
                    if candidate_tail is None or isinstance(candidate_tail, str) and candidate_tail:
                        tail_message_id = candidate_tail
                        saw_tail = True
            elif row.get("record_type") == "rewind" or (
                row.get("record_type") == "unstarted_run" and "tail_message_id" in row
            ):
                tail_message_id = row["tail_message_id"]
                saw_tail = True
                saw_cursor_move = True
            elif row.get("record_type") == "compaction_history":
                compaction_histories[row["run_id"]] = row["history"]
            elif row.get("record_type") == "attachment":
                attachment = self._attachment_from_row(row, candidate)
                if attachment.prompt_id in attachments:
                    # WALL files / A-052: preserve exact image bytes and their message link.
                    raise TranscriptJournalUnavailable(
                        f"Conversation journal for thread {candidate} duplicates image attachment "
                        f"{attachment.prompt_id}. Restore the journal from a verified backup "
                        "before "
                        "starting Osimos."
                    )
                attachments[attachment.prompt_id] = attachment
            elif row.get("record_type") == "event":
                event = row.get("event")
                if isinstance(event, dict):
                    resolved_model = self._resolved_model(event, resolved_model)
                    if event.get("type") == "run.started" and isinstance(
                        event.get("payload"), dict
                    ):
                        run_id = event["payload"].get("run_id")
                        author = event.get("agent_id")
                        if isinstance(run_id, str) and isinstance(author, str):
                            run_authors[run_id] = author
            elif row.get("record_type") == "thread_title":
                if not isinstance(row.get("title"), str) or not row["title"].strip():
                    unreadable = True
                    continue
                title = row["title"]
            elif row.get("record_type") == "thread_context":
                candidate_project = row.get("project_key")
                try:
                    canonical_project = validate_artificial_project_path(candidate_project)
                except ValueError as exc:
                    # WALL files / D.2 082: reject an unsafe journal before appending.
                    raise TranscriptJournalUnavailable(
                        f"Conversation journal for thread {candidate} has an invalid project "
                        "context. Restore the journal from a verified backup before starting "
                        "Osimos."
                    ) from exc
                raw_label = row.get("project_label")
                raw_root = row.get("workspace_root")
                raw_location = row.get("current_location")
                legacy_binding_upgrade = (
                    project_key is not None
                    and not project_key.startswith("/")
                    and canonical_project.startswith("/")
                    and isinstance(raw_root, str)
                    and isinstance(raw_location, str)
                )
                if (
                    project_key is not None
                    and canonical_project != project_key
                    and not legacy_binding_upgrade
                ):
                    # WALL files / M3TL: restore the recorded workspace grant.
                    raise TranscriptJournalUnavailable(
                        f"Conversation journal for thread {candidate} changes project context. "
                        "Restore the journal from a verified backup before starting Osimos."
                    )
                project_key = canonical_project
                if raw_label is not None:
                    project_label = raw_label
                if isinstance(row.get("repository"), str):
                    repository = row["repository"]
                if raw_root is not None or raw_location is not None:
                    if not isinstance(raw_root, str) or not isinstance(raw_location, str):
                        # WALL files / M3TL: restore the recorded workspace grant.
                        raise TranscriptJournalUnavailable(
                            "Conversation journal has incomplete thread feet"
                        )
                    root_path = Path(raw_root)
                    location_path = Path(raw_location)
                    if (
                        not root_path.is_absolute()
                        or not location_path.is_absolute()
                        or not location_path.is_relative_to(root_path)
                    ):
                        # WALL files / M3TL: restore the recorded workspace grant.
                        raise TranscriptJournalUnavailable(
                            "Conversation journal has invalid thread feet"
                        )
                    workspace_root = raw_root
                    current_location = raw_location
            elif row.get("record_type") == "thread_location":
                raw_location = row.get("current_location")
                if workspace_root is None or not isinstance(raw_location, str):
                    # WALL files / D.2 082: reject an unsafe journal before appending.
                    raise TranscriptJournalUnavailable(
                        "Conversation journal moves an unbound thread"
                    )
                if not Path(raw_location).is_relative_to(Path(workspace_root)):
                    # WALL files / M3TL: restore the recorded workspace grant.
                    raise TranscriptJournalUnavailable(
                        "Conversation journal moves outside thread workspace"
                    )
                current_location = raw_location

        if unreadable and thread_id is not None:
            # WALL files / A-121: a missing completed record can hide an entire message.
            raise TranscriptJournalUnavailable("Conversation journal contains an unreadable row.")

        # Published journals carry the author on run.started, keyed by the assistant message ID.
        for run_id, author in run_authors.items():
            message = latest_messages.get(run_id)
            if message and message.get("role") == "assistant":
                message.setdefault("agent_id", author)

        # Validate every immutable message revision, not only the latest one.
        # A later compact snapshot cannot repair an earlier attachment conflict.
        for message_id, role, has_view, raw_view in message_image_rows:
            attachment = attachments.get(message_id)
            if not has_view and attachment is None:
                continue
            if not has_view:
                # WALL files / A-052: preserve exact image bytes and their message link.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal for thread {thread_id or 'unknown'} drops image view "
                    f"{message_id}. Restore the journal from a verified backup before starting "
                    "Osimos."
                )
            try:
                view = ImageView.model_validate(raw_view)
            except ValueError as exc:
                # WALL files / A-052: preserve exact image bytes and their message link.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal for thread {thread_id or 'unknown'} has an invalid "
                    "image "
                    f"view for {message_id}. Restore the journal from a verified backup before "
                    "starting Osimos."
                ) from exc
            if role != "user" or attachment is None or attachment.view != view:
                # WALL files / A-052: preserve exact image bytes and their message link.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal for thread {thread_id or 'unknown'} cannot match image "
                    f"attachment {message_id} to its compact view. Restore the journal from a "
                    "verified backup before starting Osimos."
                )

        if not rows:
            return None
        if thread_id is None:
            # M3FD / v2.101: empty or unscoped rows carry no restorable thread authority.
            return None
        if not latest_messages:
            if not saw_message_row:
                return HydratedTranscript(
                    thread_id,
                    (),
                    resolved_model,
                    project_key,
                    attachments,
                    project_label,
                    workspace_root,
                    current_location,
                    compaction_histories,
                    repository,
                    title=title,
                )
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise TranscriptJournalUnavailable(
                "Conversation journal contains an unreadable transcript. "
                "Restore the journal from a verified backup before starting Osimos."
            )
        if not saw_tail or (tail_message_id is None and not saw_cursor_move):
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise TranscriptJournalUnavailable(
                f"Conversation journal for thread {thread_id} has no durable tail. "
                "Restore the journal from a verified backup before starting Osimos."
            )

        branch: list[dict[str, Any]] = []
        visited: set[str] = set()
        cursor: str | None = tail_message_id
        while cursor is not None:
            if cursor in visited:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal for thread {thread_id} contains a history cycle. "
                    "Restore the journal from a verified backup before starting Osimos."
                )
            visited.add(cursor)
            message = latest_messages.get(cursor)
            if message is None:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise TranscriptJournalUnavailable(
                    f"Conversation journal for thread {thread_id} is missing a parent message. "
                    "Restore the journal from a verified backup before starting Osimos."
                )
            branch.append(message)
            parent_id = message.get("parentId")
            cursor = parent_id if isinstance(parent_id, str) else None
        branch.reverse()
        try:
            history = _model_history(branch, compaction_histories, attachments)
        except (ValueError, KeyError, TypeError) as exc:
            # WALL files / A-121: all consumers require reconstructible provider history.
            raise TranscriptJournalUnavailable(
                "Invalid conversation model history. Restore from a verified backup."
            ) from exc
        return HydratedTranscript(
            thread_id,
            tuple(branch),
            resolved_model,
            project_key,
            attachments,
            project_label,
            workspace_root,
            current_location,
            compaction_histories,
            repository,
            history,
            title,
        )

    def _existing_attachments(self, thread_id: str) -> Mapping[str, ImageAttachment]:
        path = self.path_for_thread(thread_id)
        if not path.exists():
            return {}
        transcript = self._hydrate_file(path.name)
        if transcript is None:
            return {}
        return transcript.attachments

    @staticmethod
    def _attachment_from_row(row: Mapping[str, Any], thread_id: str) -> ImageAttachment:
        prompt_id = row.get("prompt_id")
        raw = row.get("image")
        expected_keys = {
            "kind",
            "media_type",
            "byte_count",
            "sha256",
            "data_base64",
        }
        if (
            not isinstance(prompt_id, str)
            or not prompt_id
            or not isinstance(raw, dict)
            or set(raw) != expected_keys
        ):
            # WALL files / A-052: preserve exact image bytes and their message link.
            raise TranscriptJournalUnavailable(
                f"Conversation journal for thread {thread_id} has an invalid image attachment. "
                "Restore the journal from a verified backup before starting Osimos."
            )
        try:
            image = ImageInput.model_validate(
                {
                    "kind": raw["kind"],
                    "media_type": raw["media_type"],
                    "data_base64": raw["data_base64"],
                }
            )
            view = ImageView.model_validate(
                {
                    "kind": raw["kind"],
                    "media_type": raw["media_type"],
                    "byte_count": raw["byte_count"],
                    "sha256": raw["sha256"],
                }
            )
        except ValueError as exc:
            # WALL files / A-052: preserve exact image bytes and their message link.
            raise TranscriptJournalUnavailable(
                f"Conversation journal for thread {thread_id} has an invalid image attachment "
                f"{prompt_id}. Restore the journal from a verified backup before starting Osimos."
            ) from exc
        if image.view() != view:
            # WALL files / A-052: preserve exact image bytes and their message link.
            raise TranscriptJournalUnavailable(
                f"Conversation journal for thread {thread_id} has a digest-mismatched image "
                f"attachment {prompt_id}. Restore the journal from a verified backup before "
                "starting Osimos."
            )
        return ImageAttachment(prompt_id=prompt_id, view=view, data=image.decoded_bytes())

    def _read_file_rows(self, filename: str) -> list[bytes]:
        root_descriptor = self._open_root_descriptor()
        try:
            descriptor = os.open(
                filename,
                os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=root_descriptor,
            )
        except OSError as exc:
            os.close(root_descriptor)
            if exc.errno == ELOOP:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise TranscriptJournalUnavailable(
                    "Conversation journal contains a non-file transcript. "
                    "Replace it with a verified journal file, then run `osimos up` again."
                ) from exc
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise TranscriptJournalUnavailable(
                f"Conversation journal cannot read {filename}. "
                "Fix that file, then run `osimos up` again."
            ) from exc
        os.close(root_descriptor)
        locked = False
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise TranscriptJournalUnavailable(
                    "Conversation journal contains a non-file transcript. "
                    "Replace it with a verified journal file, then run `osimos up` again."
                )
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            locked = True
            return self._read_descriptor_rows(descriptor, filename)
        finally:
            if locked:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _open_append_descriptor(self, thread_id: str) -> int:
        filename = self._filename_for_thread(thread_id)
        if filename in self._damaged:
            self.require_available(thread_id)
        flags = os.O_APPEND | os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        descriptor: int | None = None
        for attempt in range(2):
            root_descriptor = self._open_root_descriptor()
            try:
                descriptor = os.open(filename, flags, 0o600, dir_fd=root_descriptor)
            except OSError as exc:
                if exc.errno == ELOOP:
                    # WALL files / D.2 082: reject an unsafe journal before appending.
                    raise ValueError("transcript path must be a regular file") from exc
                # macOS can return ENOENT to one of two simultaneous
                # O_NOFOLLOW|O_CREAT opens of the same missing leaf. Retrying
                # through a fresh verified directory descriptor is safe.
                if exc.errno != ENOENT or attempt:
                    raise
            finally:
                os.close(root_descriptor)
            if descriptor is not None:
                break
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode):
            os.close(descriptor)
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise ValueError("transcript path must be a regular file")
        try:
            if stat.S_IMODE(file_stat.st_mode) != 0o600:
                os.fchmod(descriptor, 0o600)
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def _read_descriptor_rows(self, descriptor: int, filename: str) -> list[bytes]:
        """Read under the writers' exclusive flock. Only an interrupted writer leaves a tail."""
        chunks: list[bytes] = []
        offset = 0
        while chunk := os.pread(descriptor, 64 * 1024, offset):
            chunks.append(chunk)
            offset += len(chunk)
        lines = b"".join(chunks).split(b"\n")
        tail = lines.pop()
        rows = [line.removesuffix(b"\r") for line in lines]
        if not tail:
            return rows
        whole = [*rows, tail]
        try:
            complete = self._project_rows(filename, whole)[0] is not None
        except _ConflictingIdentity:
            raise
        except _ROW_ERRORS:
            complete = False
        if not complete:
            if rows:
                try:
                    if self._project_rows(filename, rows)[0] is None:
                        return whole
                except _ROW_ERRORS:
                    return whole
        with ExitStack() as cleanup:
            root = self._open_root_descriptor()
            cleanup.callback(os.close, root)
            try:
                writable = os.open(filename, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
            except PermissionError as exc:
                # WALL files / A-121: keep the readable rows for damage identification.
                raise _FilePermissionDenied(
                    f"Conversation journal cannot repair {filename}.", whole
                ) from exc
            cleanup.callback(os.close, writable)
            if not os.path.samestat(os.fstat(descriptor), os.fstat(writable)):
                # WALL files / D.2 082: repair only the open, locked journal.
                raise TranscriptJournalUnavailable("Conversation journal changed during recovery.")
            if complete:
                os.lseek(writable, 0, os.SEEK_END)
                self._write_all(writable, b"\n")
            else:
                fragment = os.open(
                    f"{filename}.incomplete-{generate_ulid()}",
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                    dir_fd=root,
                )
                cleanup.callback(os.close, fragment)
                self._write_all(fragment, tail)
                os.fsync(fragment)
                os.fsync(root)
                os.ftruncate(writable, offset - len(tail))
            os.fsync(writable)
        return whole if complete else rows

    def _read_last_tail_id(self, thread_id: str) -> str | None:
        root_descriptor = self._open_root_descriptor()
        filename = self._filename_for_thread(thread_id)
        try:
            descriptor = os.open(
                filename,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=root_descriptor,
            )
        except OSError as exc:
            if exc.errno == ENOENT:
                return None
            if exc.errno == ELOOP:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise ValueError("transcript path must be a regular file") from exc
            raise
        finally:
            os.close(root_descriptor)
        locked = False
        try:
            file_stat = os.fstat(descriptor)
            if not stat.S_ISREG(file_stat.st_mode):
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise ValueError("transcript path must be a regular file")
            fcntl.flock(descriptor, fcntl.LOCK_SH)
            locked = True
            position = os.fstat(descriptor).st_size
            pending = b""
            while position:
                chunk_size = min(position, 8192)
                position -= chunk_size
                pending = os.pread(descriptor, chunk_size, position) + pending
                lines = pending.split(b"\n")
                pending = lines[0]
                for line in reversed(lines[1:]):
                    found, tail_id = self._tail_id_from_line(line)
                    if found:
                        return tail_id
            found, tail_id = self._tail_id_from_line(pending)
            return tail_id if found else None
        finally:
            if locked:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    @classmethod
    def _tail_id_from_line(cls, line: bytes) -> tuple[bool, str | None]:
        if not line:
            return False, None
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            return False, None
        if not isinstance(row, dict) or row.get("record_type") not in {
            "message",
            "rewind",
            "unstarted_run",
        }:
            return False, None
        if "tail_message_id" in row:
            tail_id = row["tail_message_id"]
            if tail_id is None or isinstance(tail_id, str) and tail_id:
                return True, tail_id
            return False, None
        message = row.get("message")
        if not isinstance(message, dict):
            return False, None
        try:
            return True, cls._message_id(message)
        except ValueError:
            return False, None

    def _open_root_descriptor(self) -> int:
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(self._root, flags)
        except PermissionError as exc:
            # WALL files / A-121: refuse a shared directory that cannot be opened.
            raise TranscriptJournalUnavailable(
                f"Conversation journal cannot be read at {self._root}. "
                "Fix that directory's permissions, then run `osimos up` again."
            ) from exc
        except OSError as exc:
            if exc.errno in {ELOOP, ENOTDIR}:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise ValueError("transcript root must be a real directory") from exc
            raise
        mode = os.fstat(descriptor).st_mode
        if mode & stat.S_IRWXU != stat.S_IRWXU:
            os.close(descriptor)
            # WALL files / D.2 082: reject an unsafe journal before appending.
            if not mode & stat.S_IWUSR:
                raise PermissionError("transcript root is not owner-writable")
            # WALL files / A-121: shared read and search access are mandatory.
            raise TranscriptJournalUnavailable(
                f"Conversation journal cannot be read or searched at {self._root}. "
                "Fix that directory's permissions, then run `osimos up` again."
            )
        try:
            os.fchmod(descriptor, 0o700)
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    @staticmethod
    def _write_all(descriptor: int, value: bytes) -> None:
        remaining = memoryview(value)
        while remaining:
            written = os.write(descriptor, remaining)
            if written == 0:
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise OSError("incomplete transcript append")
            remaining = remaining[written:]

    @staticmethod
    def _filename_for_thread(thread_id: str) -> str:
        TranscriptJournal._require_thread_id(thread_id)
        digest = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()
        return f"{digest}.jsonl"

    @staticmethod
    def _is_transcript_filename(filename: str) -> bool:
        stem, suffix = os.path.splitext(filename)
        return (
            suffix == ".jsonl"
            and len(stem) == 64
            and all(character in "0123456789abcdef" for character in stem)
        )

    @staticmethod
    def _resolved_model(event: Mapping[str, Any], current: str | None) -> str | None:
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return current
        direct = payload.get("resolved_model")
        if isinstance(direct, str) and direct:
            current = direct
        nested = payload.get("event")
        if isinstance(nested, dict):
            candidate = nested.get("new_model")
            if (
                nested.get("event_kind") == "model_change"
                and isinstance(candidate, str)
                and candidate
            ):
                current = candidate
        candidate = payload.get("new_model")
        if payload.get("event_kind") == "model_change" and isinstance(candidate, str) and candidate:
            current = candidate
        return current

    @staticmethod
    def _message_id(message: Mapping[str, Any]) -> str:
        return message["message_id"]

    def _reject_git_ancestor(self) -> None:
        for candidate in (self._root, *self._root.parents):
            if (candidate / ".git").exists():
                # WALL files / D.2 082: reject an unsafe journal before appending.
                raise ValueError("transcript root must not live inside a git worktree")

    @staticmethod
    def _require_thread_id(thread_id: str) -> None:
        if not isinstance(thread_id, str) or not thread_id.strip():
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise ValueError("thread_id must not be blank")

    @staticmethod
    def _require_prompt_id(prompt_id: str) -> None:
        if not isinstance(prompt_id, str) or not prompt_id.strip():
            # WALL files / D.2 082: reject an unsafe journal before appending.
            raise ValueError("prompt_id must not be blank")
