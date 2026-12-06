"""The Stage and CLI upload contract."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SeedUploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_uid: UUID
    source_name: str = Field(min_length=1, max_length=255)
    markdown: str = Field(min_length=1)
    thread_id: UUID | None = None
