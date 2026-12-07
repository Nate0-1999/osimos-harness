"""Harness configuration for the C.4 client and C.5 agent limits."""

from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from harness._shared.model_policy import HomeModelChoices, parse_model_policy
from harness.checkpoints import DEFAULT_MAX_BYTES, DEFAULT_MAX_FILES, DEFAULT_TIMEOUT_SECONDS

JUDGE_POLICY_KINDS = {"pinned", "max"}


class HarnessSettings(BaseSettings):
    """Spine access, provider keys, model selection, and bounded-run defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    spine_url: str = "http://localhost:8000"
    osimos_palace_name: str = "main"
    osimos_palace_mode: Literal["local", "remote", "standalone"] = "local"
    spine_token: SecretStr | None = None
    principal_id: str = Field(default="local", min_length=1)
    machine_id: str = Field(default="local-machine", min_length=1)
    agent_id: str = Field(default="osimos", min_length=1)
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openrouter_api_key: SecretStr | None = None
    local_model_url: str | None = None
    local_model: str | None = None
    local_when_offline: bool = False
    local_model_context_tokens: int = Field(default=32768, ge=1)
    chat_model: str | None = None
    model_policy_chat: str | None = None
    model_policy_subagent: str | None = None
    model_policy_judge: str | None = None
    model_context_tokens: int | None = Field(default=None, ge=1)
    run_request_limit: int = Field(default=40, ge=1)
    checkpoint_max_bytes: int = Field(default=DEFAULT_MAX_BYTES, gt=0)
    checkpoint_max_files: int = Field(default=DEFAULT_MAX_FILES, gt=0)
    checkpoint_timeout_seconds: float = Field(
        default=DEFAULT_TIMEOUT_SECONDS, gt=0, allow_inf_nan=False
    )
    run_total_tokens_limit: int = Field(default=500_000, ge=1)
    # F169: a model request that sends nothing this long (not even OpenRouter's keep-alive) ends.
    model_request_timeout_seconds: float = Field(default=60.0, gt=0)
    label_max: int = Field(default=64, ge=1)
    memory_max_tokens: int = Field(default=128, ge=1)
    # FL-198: one query or sub-agent return may take this share of the compaction limit.
    return_share_percent: float = Field(default=10.0, gt=0, le=100)
    return_share_min_percent: float = Field(default=1.0, gt=0, le=100)
    return_share_max_percent: float = Field(default=25.0, gt=0, le=100)
    remember_split_timeout_seconds: float = Field(default=180.0, gt=0)
    # M3HW: the visualization recording keeps this many hours of history.
    visualization_retention_hours: float = Field(default=24.0, gt=0)
    # M3HW: completed Symphonies whose worktrees stay on disk, newest first.
    symphony_worktrees_kept: int = Field(default=0, ge=0)
    osimos_transcript_backup: bool = False
    osimos_home: Path | None = None
    toolset_fence_reads: bool = False
    toolset: Literal["pydantic", "none"] = "pydantic"

    def fact_limits(self):
        return self.model_dump(
            include={
                "label_max",
                "memory_max_tokens",
                "run_request_limit",
                "run_total_tokens_limit",
            }
        )

    @field_validator("spine_token")
    @classmethod
    def strip_memory_token(cls, value: SecretStr | None) -> SecretStr | None:
        token = value.get_secret_value().strip() if value else ""
        return SecretStr(token) if token else None

    @field_validator("model_context_tokens", mode="before")
    @classmethod
    def reject_boolean_context_window(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("model_context_tokens must be an integer")
        return value

    @field_validator("model_policy_chat", "model_policy_subagent")
    @classmethod
    def reject_blank_model_policy(cls, value: str | None) -> str | None:
        if value is not None:
            parse_model_policy(value)
        return value

    @property
    def effective_model_policy_chat(self) -> str:
        """Explicit policy, explicit model, then the best value in the catalog."""
        return self.model_policy_chat or (
            f"pinned:{self.chat_model}" if self.chat_model else "elbow"
        )

    @property
    def effective_model_policy_judge(self) -> str:
        """A-021: a judge uses its own eligible pin or Max."""
        if self.model_policy_judge is None:
            return "max"
        try:
            self.validate_role_policy("judge", self.model_policy_judge)
        except ValueError:
            return "max"
        return self.model_policy_judge

    def validate_role_policy(
        self, role: str, policy: str, model_for: Callable[[str], object] | None = None
    ) -> None:
        parsed = parse_model_policy(policy)
        if role == "judge" and parsed.kind not in JUDGE_POLICY_KINDS:
            raise ValueError("Choose Max or Pinned for the judge.")
        if parsed.kind != "pinned":
            return
        model = str(parsed.value)
        if model.startswith("subscription:"):
            raise ValueError("Subscription choices belong to one conversation.")
        if self.model_choices.excluded(self.model_choices.bans(), model):
            raise ValueError("This model is banned. Lift its ban in model settings.")
        if role not in {"curator", "extractor"}:
            if model_for is None:
                from harness.model_router import CompletionRouter

                model_for = CompletionRouter(self).model_for
            model_for(model)

    @cached_property
    def model_choices(self) -> HomeModelChoices:
        from harness.onboarding import osimos_home

        return HomeModelChoices(self.osimos_home or osimos_home())

    @property
    def model_policy_optimization_enabled(self) -> bool:
        """Pinned is the first-class OFF mode; it needs no router catalog."""

        return parse_model_policy(self.effective_model_policy_chat).kind != "pinned"
