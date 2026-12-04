"""A recording of one live evaluation (9.10): the arguments of every `propose_ops` round the
Architect made, and how the draft ended.

It keeps only what a replay needs (the batches, in order) and what a report needs (status, usage,
seconds, provider, model, date, code commit). It never keeps tool answers, events or the final
text: those hold repo content, and the 9.4 rule keeps them out of the repo.
"""

from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

RECORDING_VERSION: Final = 1


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecordedRound(_Model):
    """The arguments of one `propose_ops` call that counted as a round."""

    ops: list[dict[str, JsonValue]]
    from_template: dict[str, JsonValue] | None = None


class RecordedUsage(_Model):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class Recording(_Model):
    """One case's live draft."""

    version: Literal[1] = 1
    case: str
    provider: str
    model: str | None = None
    recorded_at: datetime
    commit: str | None = None
    status: str
    """How the live draft ended (`valid`, `invalid`, ...)."""
    rounds: list[RecordedRound] = Field(default_factory=list[RecordedRound])
    usage: RecordedUsage = RecordedUsage()
    seconds: float = 0.0
