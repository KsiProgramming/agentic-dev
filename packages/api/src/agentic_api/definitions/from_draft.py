"""The reference a save carries when it came from a draft (15.5). It only marks the drafted item
saved; it changes no check."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agentic_store import FromDraft


class FromDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: UUID
    item: str = Field(
        min_length=1,
        max_length=64,
        description="A drafted tool's id, or `skill` or `template`.",
    )

    def stored(self) -> FromDraft:
        return FromDraft(draft_id=self.draft_id, item=self.item)
