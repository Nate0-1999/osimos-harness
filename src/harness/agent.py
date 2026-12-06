"""Bounded pydantic-ai chat and the direct C.6 `/remember` command."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr, TypeAdapter
from pydantic_ai import Agent, PromptedOutput, UsageLimits
from pydantic_ai.agent.wrapper import WrapperAgent
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings

from harness._shared.model_policy import (
    ThreadModelResolution,
)
from harness.commands import remember_command_text
from harness.config import HarnessSettings
from harness.context_window import ReturnShareBounds, bounds_from
from harness.memory_outbox import QueuedForPalace, never_reached_palace
from harness.model_policy import ModelPolicyResolver
from harness.model_router import (
    CompletionRouter,
)
from harness.model_router import (
    ModelConfigurationError as ModelConfigurationError,
)
from harness.prompt_run import prompt_snapshot, with_home_prompts, wording
from harness.pydantic_ai_adapter import (
    MemoryCapability,
    ReturnShareCapability,
    WorkspaceCapability,
    adopted_skill_capabilities,
    bundle_tool_capabilities,
)
from harness.run_protocol import UsageSnapshot
from harness.spine_client import (
    SpineClientError,
)
from harness.tools_memory import (
    MemoryToolContext,
    render_spine_error,
)


class CompactionQuestions(BaseModel):
    # WALL attention / PLAN M6CP (FL-084): ask the charged one to four questions.
    questions: list[str] = Field(min_length=1, max_length=4)


@dataclass(frozen=True, slots=True)
class ChatResult:
    """Framework-neutral output plus the opaque history needed by the next turn."""

    output: str
    message_history: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class RememberResult:
    """A truthful chat confirmation or visible non-save result."""

    ok: bool
    message: str
    memory_id: UUID | None = None
    label: str | None = None
    usage: UsageSnapshot = field(default_factory=UsageSnapshot)
    limit_reached: str | None = None


class BoundaryIntent(BaseModel):
    """The PermissionJudge's reading of an explicit outside-path request: the paths it asks to
    change; the runtime checks which are outside the root. [ADR-015, F198]"""

    model_config = ConfigDict(extra="forbid")
    written_paths: list[StrictStr]
    reason: StrictStr


type DispatchResult = ChatResult | RememberResult


class _PromptAgent(WrapperAgent):
    """Select static instructions and keep dynamic callbacks in the same run snapshot."""

    def __init__(self, owner, build, ids):
        self.home = owner.prompt_home
        self.owner = owner
        self.build = build
        self.ids = ids
        self._cached = None

    @property
    def wrapped(self):
        with prompt_snapshot(self.home):
            words = tuple(wording(key) for key in self.ids)
            if self._cached is None or self._cached[0] != words:
                self._cached = words, self.build(self.owner)
            return self._cached[1]

    @with_home_prompts(lambda agent: agent.home)
    async def run(self, *args, **kwargs):
        return await self.wrapped.run(*args, **kwargs)

    @asynccontextmanager
    async def iter(self, *args, **kwargs):
        with prompt_snapshot(self.home):
            async with self.wrapped.iter(*args, **kwargs) as run:
                yield run


def prompt_agent(*ids):
    def decorate(build):
        return cached_property(lambda owner: _PromptAgent(owner, build, ids))

    return decorate


class HarnessAgent:
    """Own the chat agent, Memory command client, and C.5 usage walls."""

    def __init__(
        self,
        settings: HarnessSettings,
        *,
        model: Model | None = None,
        router: CompletionRouter | None = None,
        skill_directories: Sequence[Path] = (),
    ) -> None:
        self._settings = settings
        self._router = router or CompletionRouter(settings)
        self._default_model = model
        self._skill_directories = tuple(skill_directories)
        self._models_by_name: dict[str, Model] = (
            {settings.chat_model: model} if model is not None else {}
        )
        # WALL money / C.5: enforce the owner's configured request and token budgets.
        self._usage_limits = UsageLimits(
            request_limit=settings.run_request_limit,
            total_tokens_limit=settings.run_total_tokens_limit,
        )

    @prompt_agent("chat.memory")
    def _chat_agent(self):
        chat_capabilities = [
            *([MemoryCapability()] if self._settings.osimos_palace_mode != "standalone" else []),
            ReturnShareCapability(),
        ]
        return Agent(
            self._default_model,
            deps_type=MemoryToolContext,
            capabilities=chat_capabilities,
            name="harness-chat",
        )

    @prompt_agent("permission.write")
    def _boundary_judge(self):
        return Agent(
            self._default_model,
            output_type=PromptedOutput(BoundaryIntent),
            instructions=wording("permission.write"),
            name="permission-judge",
        )

    @prompt_agent("worker.task", "chat.workspace")
    def worker_agent(self):
        return Agent(
            self._default_model,
            deps_type=MemoryToolContext,
            capabilities=[WorkspaceCapability(), ReturnShareCapability()],
            instructions=wording("worker.task"),
            name="harness-worker",
        )

    @property
    def prompt_home(self):
        return self._settings.osimos_home

    @property
    def chat_agent(self) -> Agent[MemoryToolContext, str]:
        """Expose the vanilla agent for inspection and later daemon assembly."""

        return self._chat_agent

    @property
    def usage_limits(self) -> UsageLimits:
        return self._usage_limits

    @property
    def memory_max_tokens(self) -> int:
        """The Palace's body cap, for code that marks a fact after the check loop."""

        return self._settings.memory_max_tokens

    @property
    def return_share_bounds(self) -> ReturnShareBounds:
        """FL-198: the system bounds on one return's share of the compaction limit."""
        return bounds_from(self._settings)

    def model_for(self, model: Model | str | None = None) -> Model:
        """Return one cached settings-owned model instance for a resolved route."""

        return self._select_model(model)

    def tool_capabilities(self, context: MemoryToolContext):
        """Select coding, browser and skills as one unit. [PLAN M3TH]"""
        if not context.toolset_enabled:
            return []
        return [
            WorkspaceCapability(),
            *adopted_skill_capabilities(context.skill_directories or self._skill_directories),
            *bundle_tool_capabilities(context.bundle_tools),
        ]

    @with_home_prompts(lambda agent: agent.prompt_home)
    async def judge_boundary(self, prompt: str, *, model, usage, model_settings):
        """Triage only explicit outside-path requests in a fresh, tools-free judge session."""
        return await self._boundary_judge.run(
            prompt,
            model=model,
            usage=usage,
            model_settings=model_settings,
            usage_limits=self._usage_limits,
        )

    @with_home_prompts(lambda agent: agent.prompt_home)
    async def chat(
        self,
        prompt: str,
        *,
        context: MemoryToolContext,
        message_history: Sequence[Any] | None = None,
        model: Model | str | None = None,
        model_settings: ModelSettings | None = None,
    ) -> ChatResult:
        """Run one ordinary chat turn with memory tools and bounded usage."""

        result = await self._chat_agent.run(
            prompt,
            deps=context,
            capabilities=self.tool_capabilities(context),
            message_history=message_history,
            model=self._select_model(
                model or self._default_model or (await self._chat_resolution()).model
            ),
            model_settings=model_settings,
            usage_limits=self._usage_limits,
        )
        return ChatResult(
            output=result.output,
            message_history=tuple(result.all_messages()),
        )

    async def remember(
        self, text: str, *, context: MemoryToolContext, force: bool = False
    ) -> RememberResult:
        body = text.strip()
        if not body:
            return RememberResult(False, "Nothing to remember; add text after /remember.")
        request = dict(
            principal_id=context.principal_id,
            machine_id=context.machine_id,
            thread_id=str(context.thread_id) if context.thread_id else None,
            project_key=context.project_key,
            origin_path=context.current_origin_path(),
            origin_location=context.current_origin_location(),
            text=body,
            force=force,
            remember_split_timeout_seconds=self._settings.remember_split_timeout_seconds,
            **self._settings.fact_limits(),
        )
        try:
            return TypeAdapter(RememberResult).validate_python(
                await context.spine.remember(request)
            )
        except SpineClientError as exc:
            if context.outbox is not None and never_reached_palace(exc):
                from spine.extraction.facts import redact_secrets

                request["text"] = redact_secrets(body)
                context.outbox.enqueue(
                    "remember", request["text"][:64], {"shape": "text", "request": request}
                )
                return RememberResult(True, str(QueuedForPalace(len(context.outbox.waiting()))))
            return RememberResult(False, f"Could not remember: {render_spine_error('save', exc)}")

    @staticmethod
    async def replay_remember(
        context: MemoryToolContext, payload: Mapping[str, object]
    ) -> str | None:
        result = await context.spine.remember(payload["request"])
        return None if result["ok"] else result["message"]

    @with_home_prompts(lambda agent: agent.prompt_home)
    async def compaction_questions(self, transcript, *, model, usage, model_settings, on_result):
        agent = Agent(
            self._default_model,
            output_type=PromptedOutput(CompactionQuestions),
            instructions=wording("compaction.ask"),
            name="harness-compaction-questions",
        )
        result = await agent.run(
            transcript,
            model=model,
            usage=usage,
            model_settings=model_settings,
            usage_limits=self._usage_limits,
        )
        if on_result is not None:
            await on_result(result.all_messages())
        return result.output.questions

    async def _chat_resolution(self) -> ThreadModelResolution:
        # Read the current role policy, including edits made since the daemon started.
        resolver = ModelPolicyResolver(
            policy=self._settings.effective_model_policy_chat,
            static_model=self._settings.chat_model,
            choices=self._settings.model_choices,
            static_context_tokens=self._settings.model_context_tokens,
            catalog=self._router.catalog,
        )
        return await resolver.resolve("chat")

    async def dispatch(
        self,
        text: str,
        *,
        context: MemoryToolContext,
        message_history: Sequence[Any] | None = None,
        model: Model | str | None = None,
        model_settings: ModelSettings | None = None,
    ) -> DispatchResult:
        """Route only the exact `/remember` command; all other text is chat."""

        remembered_text = remember_command_text(text)
        if remembered_text is not None:
            force = remembered_text.startswith("--save-anyway ")
            if force:
                remembered_text = remembered_text.removeprefix("--save-anyway ").strip()
            return await self.remember(
                remembered_text,
                context=context,
                force=force,
            )
        return await self.chat(
            text,
            context=context,
            message_history=message_history,
            model=model,
            model_settings=model_settings,
        )

    def _select_model(self, model: Model | str | None) -> Model:
        if model is None:
            model = self._default_model or self._settings.chat_model
        if model is None:
            # WALL money / F259: a caller without a resolution cannot guess the model to buy.
            raise ValueError("No model has been selected. Connect to the model catalog.")
        if not isinstance(model, str):
            return model
        resolved = self._models_by_name.get(model)
        if resolved is None:
            resolved = self._router.model_for(model)
            self._models_by_name[model] = resolved
        return resolved


def resolve_model(model: Model | str, settings: HarnessSettings) -> Model:
    """Compatibility wrapper over the explicit completion-router seam."""

    if not isinstance(model, str):
        return model
    return CompletionRouter(settings).model_for(model)
