"""Framework-neutral first-chat memory injection gate orchestration."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Protocol, cast
from uuid import UUID

from pydantic_ai.messages import BinaryContent

from harness import memory_installed

if memory_installed():
    from spine.contracts import InjectionAnswer, InjectionAnswerResult

from harness.commands import browser_open_web_command, remember_command_text
from harness.envelope import StopReason
from harness.memory_outbox import MemoryOutbox
from harness.memory_panel import ThreadMemoryContextRegistry, ThreadMemorySnapshot
from harness.model_policy import ThreadModelResolution
from harness.palace_mirror import PalaceMirror
from harness.progressive_prompt import render_workspace_context, workspace_location_path
from harness.prompt_run import wording
from harness.run_protocol import (
    DynamicSystemInstructions,
    ImageSystemInstructionTurnRunner,
    RunEmitter,
    SystemInstructionTurnRunner,
    TurnOutcome,
)
from harness.spine_client import (
    InjectCommitRequest,
    InjectCommitResponse,
    InjectPrepareRequest,
    InjectPrepareResponse,
    MemoryAllocation,
    MemoryStatus,
    MemoryUnit,
    PatchMemoryConflictError,
    PatchMemoryRequest,
    PatchMemoryResponse,
    RevisionConflict,
    SpineClientError,
    SpineTimeoutError,
    SpineTransportError,
)
from harness.tools_memory import MemoryToolContext, render_spine_error

type ContextFactory = Callable[[str], MemoryToolContext]
type ContextChanged = Callable[[str], Awaitable[None]]
type DeleteMemory = Callable[[str, UUID], Awaitable[None]]

_MEMORY_UNAVAILABLE_MESSAGE = "Memory is unavailable; continuing without injected context."


def _human_time(value: datetime | None) -> str:
    if value is None:
        return "an unknown time"
    local = value.astimezone()
    if local.date() == datetime.now().astimezone().date():
        return local.strftime("%H:%M")
    return local.strftime("%b %-d, %H:%M")


def _palace_was(failure: SpineClientError) -> str | None:
    """F230: unreachable only when no answer could come; a late answer is slow, and a
    Palace that answered (a refusal, or a copy-born thread's rescore) is neither."""
    if isinstance(failure, SpineTimeoutError):
        return "slow"
    return "unreachable" if isinstance(failure, SpineTransportError) else None


def _live_location_path(context: MemoryToolContext) -> str | None:
    toolset = context.toolset
    return None if toolset is None else workspace_location_path(toolset.location())


def _live_current_location(context: MemoryToolContext) -> str | None:
    toolset = context.toolset
    return None if toolset is None else str(toolset.location().cwd.resolve(strict=True))


class _ProgressiveInstructions(DynamicSystemInstructions):
    """Refresh location-sensitive context before each provider request. [R16]"""

    def __init__(
        self,
        *,
        thread_id: str,
        prompt: str,
        context: MemoryToolContext,
        spine: InjectionGateway,
        contexts: ThreadMemoryContextRegistry,
        model_context_tokens: int,
        emit: RunEmitter,
        on_context_changed: ContextChanged | None,
    ) -> None:
        self._thread_id = thread_id
        self._prompt = prompt
        self._context = context
        self._spine = spine
        self._contexts = contexts
        self._model_context_tokens = model_context_tokens
        self._emit = emit
        self._on_context_changed = on_context_changed
        self._last_location = self._location_path()
        snapshot = contexts.snapshot(thread_id)
        self._memory_block = snapshot.final_block if snapshot is not None else None
        self._workspace_block: str | None = None
        self.delivered: ThreadMemorySnapshot | None = None

    @property
    def memory_block(self) -> str | None:
        return self._memory_block

    @property
    def workspace_block(self) -> str | None:
        return self._workspace_block

    @property
    def memory_allocation(self) -> MemoryAllocation | None:
        snapshot = self._contexts.snapshot(self._thread_id)
        return snapshot.memory_allocation if snapshot is not None else None

    async def render(self) -> str | None:
        location_path = self._location_path()
        if location_path != self._last_location:
            self._last_location = location_path
            await self._refresh_memory(location_path)
        toolset = self._context.toolset
        self._workspace_block = (
            render_workspace_context(toolset.location()) if toolset is not None else None
        )
        if self._workspace_block is not None and not self._context.toolset_enabled:
            self._workspace_block += wording("chat.disabled")
        snapshot = self._contexts.snapshot(self._thread_id)
        self.delivered = snapshot
        self._memory_block = snapshot.final_block if snapshot is not None else None
        blocks = [
            block for block in (self._workspace_block, self._memory_block) if block is not None
        ]
        return "\n\n".join(blocks) or None

    def _location_path(self) -> str | None:
        toolset = self._context.toolset
        return None if toolset is None else workspace_location_path(toolset.location())

    async def _refresh_memory(self, location_path: str | None) -> None:
        snapshot = self._contexts.snapshot(self._thread_id)
        if snapshot is None or self._context.thread_id is None:
            return
        try:
            prepared = await self._spine.prepare_injection(
                InjectPrepareRequest(
                    thread_id=self._context.thread_id,
                    agent_id=self._context.agent_id,
                    machine_id=self._context.machine_id,
                    principal_id=self._context.principal_id,
                    project_key=self._context.project_key,
                    location_path=location_path,
                    current_location=_live_current_location(self._context),
                    agent_kind=None,
                    prompt=self._prompt,
                    model_context_tokens=self._model_context_tokens,
                    mode="autonomous",
                    current_memory_ids=sorted(snapshot.member_ids, key=lambda value: value.int),
                    confirmed_memory_ids=sorted(
                        snapshot.confirmed_memory_ids, key=lambda value: value.int
                    ),
                    excluded_memory_ids=sorted(
                        snapshot.excluded_memory_ids, key=lambda value: value.int
                    ),
                )
            )
            _, changed = self._contexts.replace_autonomous(
                self._thread_id,
                prepared=prepared,
            )
        except (SpineClientError, ValueError):
            await self._emit.error(
                {
                    "code": "memory_unavailable",
                    "phase": "movement_rescore",
                    "message": _MEMORY_UNAVAILABLE_MESSAGE,
                }
            )
            return
        if changed and self._on_context_changed is not None:
            await self._on_context_changed(self._thread_id)


class InjectionGateway(Protocol):
    """The C.4 operations used by the first-chat injection flow."""

    async def prepare_injection(self, request: InjectPrepareRequest) -> InjectPrepareResponse: ...

    async def restore_injection(self, thread_id: UUID, principal_id: str): ...

    async def commit_injection(self, request: InjectCommitRequest) -> InjectCommitResponse: ...

    async def submit_answer(self, request: InjectionAnswer) -> InjectionAnswerResult: ...

    async def patch_memory(
        self, memory_id: UUID, request: PatchMemoryRequest
    ) -> PatchMemoryResponse: ...


class MemoryGateTurnRunner:
    """Gate the first ordinary chat in each daemon-lifetime thread exactly once."""

    def __init__(
        self,
        delegate: SystemInstructionTurnRunner,
        spine: InjectionGateway,
        context_factory: ContextFactory,
        *,
        model_context_tokens: int,
        contexts: ThreadMemoryContextRegistry | None = None,
        on_context_changed: ContextChanged | None = None,
        delete_memory: DeleteMemory | None = None,
        mirror: PalaceMirror | None = None,
        outbox: MemoryOutbox | None = None,
    ) -> None:
        self._delegate = delegate
        self._spine = spine
        self._context_factory = context_factory
        self._model_context_tokens = model_context_tokens
        self._contexts = contexts or ThreadMemoryContextRegistry()
        self._on_context_changed = on_context_changed
        self._delete_memory = delete_memory
        self._mirror = mirror
        self._outbox = outbox
        self._attempted_threads: set[str] = set()

    async def run_workflow(self, *, memory_scope: str, **kwargs) -> TurnOutcome:
        """SD-059: the saved recipe authorizes autonomous memory within its named scope."""
        kwargs.setdefault("model_resolution", None)
        thread_id = kwargs["thread_id"]
        if memory_scope == "none":
            return await self._run_model(**kwargs)
        if self._contexts.snapshot(thread_id) is not None:
            return await self._run_autonomous(**kwargs)
        context = self._context_factory(thread_id)
        resolution = kwargs.get("model_resolution")
        prepared = await self._spine.prepare_injection(
            InjectPrepareRequest(
                thread_id=context.thread_id,
                agent_id=context.agent_id,
                machine_id=context.machine_id,
                principal_id=context.principal_id,
                project_key=context.project_key,
                location_path=_live_location_path(context),
                current_location=_live_current_location(context),
                prompt=kwargs["prompt"],
                model_context_tokens=(
                    resolution.context_tokens if resolution else self._model_context_tokens
                ),
                mode="autonomous",
                current_memory_ids=[],
                confirmed_memory_ids=[],
                excluded_memory_ids=[],
            )
        )
        if prepared.final_block is None:
            # A-069: an autonomous recipe cannot invent a missing Palace context.
            raise ValueError("The Palace did not return an autonomous memory block.")
        self._contexts.install(
            thread_id,
            prepared=prepared,
            removed_memory_ids=frozenset(),
            added_back=[],
            final_block=prepared.final_block,
            human_reviewed=False,
        )
        if self._on_context_changed is not None:
            await self._on_context_changed(thread_id)
        return await self._run_model(**kwargs)

    async def run(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None = None,
        image: BinaryContent | None = None,
    ) -> TurnOutcome:
        """Prepare, block for a valid decision, commit, then invoke the model."""

        remember = remember_command_text(prompt) is not None
        if self._spine is None and remember:
            message = "Connect Memory to use /remember."
            await emit.event({"event_kind": "remember_refused"})
            await emit.text(message)
            return TurnOutcome(
                StopReason.END_TURN,
                tuple(message_history),
                assistant_text=message,
                model_visible=False,
            )
        if self._spine is None or remember or browser_open_web_command(prompt):
            return await self._run_model(
                thread_id=thread_id,
                prompt=prompt,
                message_history=message_history,
                emit=emit,
                model_resolution=model_resolution,
                image=image,
            )
        # WALL attention / A-019: ask once per thread, then rescore without another interruption.
        if thread_id in self._attempted_threads:
            if self._contexts.snapshot(thread_id) is None:
                return await self._run_model(
                    thread_id=thread_id,
                    prompt=prompt,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    image=image,
                )
            return await self._run_autonomous(
                thread_id=thread_id,
                prompt=prompt,
                message_history=message_history,
                emit=emit,
                model_resolution=model_resolution,
                image=image,
            )

        # Claim before any fallible work. A cancelled or failed attempt must not
        # surprise the human with a later first-turn gate in this process.
        self._attempted_threads.add(thread_id)
        context = self._context_factory(thread_id)
        prepare_request = InjectPrepareRequest(
            thread_id=context.thread_id,
            agent_id=context.agent_id,
            machine_id=context.machine_id,
            principal_id=context.principal_id,
            project_key=context.project_key,
            location_path=_live_location_path(context),
            current_location=_live_current_location(context),
            agent_kind=None,
            prompt=prompt,
            model_context_tokens=(
                model_resolution.context_tokens
                if model_resolution is not None
                else self._model_context_tokens
            ),
        )

        try:
            restored = (
                await self._spine.restore_injection(context.thread_id, context.principal_id)
                if message_history
                else None
            )
            if restored is not None and not restored.pending:
                self._contexts.restore(thread_id, restored)
                return await self._run_autonomous(
                    thread_id=thread_id,
                    prompt=prompt,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    image=image,
                )
            prepared = (
                restored.prepared
                if restored
                else await self._spine.prepare_injection(prepare_request)
            )
        except SpineClientError as failure:
            local = (
                self._mirror.prepare(prepare_request, excluded=self._outbox.pending_delete_ids())
                if self._mirror is not None and self._outbox is not None
                else None
            )
            if local is not None:
                return await self._run_local_copy_gate(
                    thread_id=thread_id,
                    prompt=prompt,
                    prepared=local,
                    failure=failure,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    image=image,
                )
            await self._memory_unavailable(emit, phase="prepare")
            return await self._run_model(
                thread_id=thread_id,
                prompt=prompt,
                message_history=message_history,
                emit=emit,
                model_resolution=model_resolution,
                image=image,
            )

        removed, added_back, deleted = [], [], []
        # M3EX-04: a gate with nothing to review never holds the first turn.
        if prepared.injected or prepared.near_misses:
            decision = await emit.open_gate(
                {
                    "injection_id": prepared.injection_id,
                    "snapshot_ts": prepared.snapshot_ts,
                    "scorer_version": prepared.scorer_version,
                    "injected": prepared.injected,
                    "near_misses": prepared.near_misses,
                }
            )
            removed, added_back = decision.removed, decision.added_back
            deleted = decision.deleted
        excluded_memory_ids = frozenset(item.memory_id for item in removed)

        try:
            committed = await self._spine.commit_injection(
                InjectCommitRequest(
                    # Never trust the echoed browser ID at the C.4 boundary.
                    injection_id=prepared.injection_id,
                    removed=removed,
                    added_back=added_back,
                )
            )
        except SpineClientError:
            await self._memory_unavailable(emit, phase="commit")
            await emit.dismiss_gate()
            return await self._run_model(
                thread_id=thread_id,
                prompt=prompt,
                message_history=message_history,
                emit=emit,
                additional_excluded_memory_ids=excluded_memory_ids,
                model_resolution=model_resolution,
                image=image,
            )

        try:
            self._contexts.install(
                thread_id,
                prepared=prepared,
                removed_memory_ids=excluded_memory_ids,
                added_back=added_back,
                final_block=committed.final_block,
            )
        except ValueError:
            await self._memory_unavailable(emit, phase="commit")
            await emit.dismiss_gate()
            return await self._run_model(
                thread_id=thread_id,
                prompt=prompt,
                message_history=message_history,
                emit=emit,
                additional_excluded_memory_ids=excluded_memory_ids,
                model_resolution=model_resolution,
                image=image,
            )

        # A-077 (F175): ×! deletes through the memory panel's own path, after the commit.
        if self._delete_memory is not None:
            for memory_id in deleted:
                await self._delete_memory(thread_id, memory_id)

        for wrong in committed.wrong_removed:
            await self._resolve_wrong_memory(
                current=wrong,
                prepared=prepared,
                context=context,
                emit=emit,
            )

        await emit.dismiss_gate()
        return await self._run_model(
            thread_id=thread_id,
            prompt=prompt,
            message_history=message_history,
            emit=emit,
            additional_excluded_memory_ids=excluded_memory_ids,
            model_resolution=model_resolution,
            image=image,
        )

    async def _run_local_copy_gate(
        self,
        *,
        thread_id: str,
        prompt: str,
        prepared: InjectPrepareResponse,
        failure: SpineClientError,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None,
        image: BinaryContent | None,
    ) -> TurnOutcome:
        """M4BW: the Palace did not give the memory check, so it runs from the local copy.

        Nothing is committed to the Palace: SPEC's offline mode trains nothing on degraded
        scores, so the choices shape this conversation only, and ×! deletes wait in the outbox.
        """

        # A-079: run() reaches here only when it holds both the copy and the outbox.
        assert self._mirror is not None and self._outbox is not None
        removed, added_back, deleted = [], [], []
        if prepared.injected or prepared.near_misses:
            decision = await emit.open_gate(
                {
                    "injection_id": prepared.injection_id,
                    "snapshot_ts": prepared.snapshot_ts,
                    "scorer_version": prepared.scorer_version,
                    "injected": prepared.injected,
                    "near_misses": prepared.near_misses,
                    "local_copy_as_of": prepared.snapshot_ts.isoformat(),
                    "local_copy_reason": _palace_was(failure),
                }
            )
            removed, added_back, deleted = decision.removed, decision.added_back, decision.deleted
        excluded = frozenset(item.memory_id for item in removed)
        self._contexts.install(
            thread_id,
            prepared=prepared,
            removed_memory_ids=excluded,
            added_back=added_back,
            final_block=self._mirror.final_block(prepared, removed=excluded, added_back=added_back),
            from_local_copy=True,
        )
        labels = {
            card.memory_id: card.label for card in (*prepared.injected, *prepared.near_misses)
        }
        for memory_id in deleted:
            self._outbox.enqueue("delete", labels[memory_id], {"memory_id": str(memory_id)})
        await self._local_copy_notice(emit, phase="prepare", failure=failure)
        await emit.dismiss_gate()
        return await self._run_model(
            thread_id=thread_id,
            prompt=prompt,
            message_history=message_history,
            emit=emit,
            additional_excluded_memory_ids=excluded,
            model_resolution=model_resolution,
            image=image,
        )

    async def _resolve_wrong_memory(
        self,
        *,
        current: MemoryUnit,
        prepared: InjectPrepareResponse,
        context: MemoryToolContext,
        emit: RunEmitter,
    ) -> None:
        """Keep the hard pause open until one current wrong unit is resolved."""

        resolution_error: str | None = None
        while True:
            decision = await emit.open_gate(
                {
                    "stage": "wrong_resolution",
                    "injection_id": prepared.injection_id,
                    "snapshot_ts": prepared.snapshot_ts,
                    "scorer_version": prepared.scorer_version,
                    "injected": [],
                    "near_misses": [],
                    "wrong_removed": [current],
                    "resolution_error": resolution_error,
                }
            )
            resolution = decision.wrong_resolution
            # WALL Palace writes: A-023 binds correction to the reviewed memory and revision.
            if (
                resolution is None
                or decision.removed
                or decision.added_back
                or resolution.memory_id != current.memory_id
                or resolution.expected_revision != current.revision
            ):
                raise ValueError("wrong-resolution decision does not match the current gate")

            request = PatchMemoryRequest(
                expected_revision=current.revision,
                body=resolution.body if resolution.action == "edit" else None,
                status=(MemoryStatus.TOMBSTONED if resolution.action == "expire" else None),
                editor="user",
                reason=f"gate/wrong:{resolution.action}",
                machine_id=context.machine_id,
            )
            try:
                await self._spine.patch_memory(current.memory_id, request)
            except PatchMemoryConflictError as exc:
                if isinstance(exc.conflict, RevisionConflict):
                    current = exc.conflict.conflict
                    resolution_error = (
                        "This memory changed while you were reviewing it. "
                        "Review the latest version and try again."
                    )
                else:
                    resolution_error = (
                        "The memory could not be resolved because its label conflicts."
                    )
                continue
            except SpineClientError as exc:
                resolution_error = render_spine_error("update", exc)
                continue

            return

    async def _run_model(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        additional_excluded_memory_ids: frozenset[UUID] = frozenset(),
        model_resolution: ThreadModelResolution | None = None,
        image: BinaryContent | None = None,
    ) -> TurnOutcome:
        async with self._contexts.model_feedback_boundary(thread_id):
            run_context = self._context_factory(thread_id)
            context = self._contexts.snapshot(thread_id)
            excluded_memory_ids = (
                context.excluded_memory_ids if context is not None else frozenset()
            ) | additional_excluded_memory_ids
            progressive = self._progressive_instructions(
                thread_id=thread_id,
                prompt=prompt,
                context=run_context,
                emit=emit,
                model_resolution=model_resolution,
            )
            if image is None:
                outcome = await self._delegate.run(
                    thread_id=thread_id,
                    prompt=prompt,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    dynamic_instructions=progressive,
                    excluded_memory_ids=excluded_memory_ids,
                )
            else:
                outcome = await cast(ImageSystemInstructionTurnRunner, self._delegate).run(
                    thread_id=thread_id,
                    prompt=prompt,
                    image=image,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    dynamic_instructions=progressive,
                    excluded_memory_ids=excluded_memory_ids,
                )
            return await self._send_answer(progressive.delivered, outcome, emit)

    async def _run_autonomous(
        self,
        *,
        thread_id: str,
        prompt: str,
        message_history: Sequence[object],
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None,
        image: BinaryContent | None = None,
    ) -> TurnOutcome:
        """Re-score once, update ambient state, then run without another gate."""

        context = self._context_factory(thread_id)
        async with self._contexts.model_feedback_boundary(thread_id):
            snapshot = self._contexts.snapshot(thread_id)
            try:
                prepared = await self._spine.prepare_injection(
                    InjectPrepareRequest(
                        thread_id=context.thread_id,
                        agent_id=context.agent_id,
                        machine_id=context.machine_id,
                        principal_id=context.principal_id,
                        project_key=context.project_key,
                        location_path=_live_location_path(context),
                        current_location=_live_current_location(context),
                        agent_kind=None,
                        prompt=prompt,
                        model_context_tokens=(
                            model_resolution.context_tokens
                            if model_resolution is not None
                            else self._model_context_tokens
                        ),
                        mode="autonomous",
                        current_memory_ids=sorted(snapshot.member_ids, key=lambda value: value.int),
                        confirmed_memory_ids=sorted(
                            snapshot.confirmed_memory_ids, key=lambda value: value.int
                        ),
                        excluded_memory_ids=sorted(
                            snapshot.excluded_memory_ids, key=lambda value: value.int
                        ),
                    )
                )
                current, changed = self._contexts.replace_autonomous(
                    thread_id,
                    prepared=prepared,
                )
            except SpineClientError as failure:
                if snapshot.from_local_copy:
                    await self._local_copy_notice(emit, phase="rescore", failure=failure)
                else:
                    await self._memory_unavailable(emit, phase="rescore")
                current = snapshot
                changed = False
            except ValueError:
                await self._memory_unavailable(emit, phase="rescore")
                current = snapshot
                changed = False

            if changed and self._on_context_changed is not None:
                await self._on_context_changed(thread_id)
            progressive = self._progressive_instructions(
                thread_id=thread_id,
                prompt=prompt,
                context=context,
                emit=emit,
                model_resolution=model_resolution,
            )
            if image is None:
                outcome = await self._delegate.run(
                    thread_id=thread_id,
                    prompt=prompt,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    dynamic_instructions=progressive,
                    excluded_memory_ids=current.excluded_memory_ids,
                )
            else:
                outcome = await cast(ImageSystemInstructionTurnRunner, self._delegate).run(
                    thread_id=thread_id,
                    prompt=prompt,
                    image=image,
                    message_history=message_history,
                    emit=emit,
                    model_resolution=model_resolution,
                    dynamic_instructions=progressive,
                    excluded_memory_ids=current.excluded_memory_ids,
                )
            return await self._send_answer(progressive.delivered, outcome, emit)

    def _progressive_instructions(
        self,
        *,
        thread_id: str,
        prompt: str,
        context: MemoryToolContext,
        emit: RunEmitter,
        model_resolution: ThreadModelResolution | None,
    ) -> _ProgressiveInstructions:
        return _ProgressiveInstructions(
            thread_id=thread_id,
            prompt=prompt,
            context=context,
            spine=self._spine,
            contexts=self._contexts,
            model_context_tokens=(
                model_resolution.context_tokens
                if model_resolution is not None
                else self._model_context_tokens
            ),
            emit=emit,
            on_context_changed=self._on_context_changed,
        )

    async def _send_answer(
        self,
        context: ThreadMemorySnapshot | None,
        outcome: TurnOutcome,
        emit: RunEmitter,
    ) -> TurnOutcome:
        """Send the final answer against the block actually delivered. [A-036]"""

        if outcome.stop_reason.value != "end_turn" or outcome.assistant_text is None:
            return outcome
        if context is None:
            return outcome
        by_source: dict[UUID, list[UUID]] = {}
        for memory_id in sorted(context.member_ids):
            injection_id = context.event_sources.get(memory_id)
            if injection_id is not None:
                by_source.setdefault(injection_id, []).append(memory_id)
        failed = False
        for injection_id, memory_ids in by_source.items():
            try:
                await self._spine.submit_answer(
                    InjectionAnswer(
                        injection_id=injection_id,
                        memory_ids=memory_ids,
                        assistant_text=outcome.assistant_text,
                    )
                )
            except SpineClientError:
                failed = True
        if failed:
            await self._memory_unavailable(emit, phase="citation")
        if context.from_local_copy:
            return outcome
        sources = {str(context.injection_id): []}
        sources.update({str(batch): [str(mid) for mid in ids] for batch, ids in by_source.items()})
        return replace(outcome, injection_sources=sources)

    async def _local_copy_notice(
        self, emit: RunEmitter, *, phase: str, failure: SpineClientError
    ) -> None:
        as_of = self._mirror.as_of() if self._mirror is not None else None
        memory = {
            "unreachable": "The Palace is unreachable; memory is",
            "slow": "The Palace did not answer in time; memory is",
        }.get(_palace_was(failure), "Memory is")
        await emit.error(
            {
                "code": "memory_local_copy",
                "phase": phase,
                "message": f"{memory} from the local copy, as of {_human_time(as_of)}.",
            }
        )

    @staticmethod
    async def _memory_unavailable(emit: RunEmitter, *, phase: str) -> None:
        await emit.error(
            {
                "code": "memory_unavailable",
                "phase": phase,
                "message": _MEMORY_UNAVAILABLE_MESSAGE,
            }
        )
