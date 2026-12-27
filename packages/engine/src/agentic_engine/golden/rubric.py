"""The rubric a model scores a golden run's output against (17.2), what it answers, and which model
is asked. Pure: nothing here calls a model.

A template's rubric is `evals/<template>/rubric.json`, checked against
`schemas/golden-rubric.v1.json`. The judge's answer is a reason and then a level for each
criterion; its score is the mean level out of the top level."""

import hashlib
import json
import re
from collections.abc import Sequence
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from agentic_engine.golden.outcome import GoldenUsage

TOP_LEVEL: Final = 3
LEVELS: Final = TOP_LEVEL + 1

_VENDORS: Final = {
    "claude": "anthropic",
    "gemini": "google",
    "gpt": "openai",
    "mai": "microsoft",
}


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Criterion(_Model):
    id: str = Field(pattern=r"^[a-z][a-z_]*$", max_length=40)
    question: str = Field(min_length=1)
    levels: list[str] = Field(
        min_length=LEVELS,
        max_length=LEVELS,
        description="What the output shows at each level, from 0 to 3.",
    )


class Rubric(_Model):
    """What a judge scores a template's or a workflow's output on."""

    template: str | None = Field(default=None, description="Unset for a team workflow's (17.3).")
    criteria: list[Criterion] = Field(min_length=3, max_length=5)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        ids = [c.id for c in self.criteria]
        if len(set(ids)) != len(ids):
            raise ValueError("two criteria have the same id")
        return self

    @property
    def hash(self) -> str:
        """Changes with any word of the rubric: levels given under another mean nothing."""
        text = json.dumps(self.model_dump(), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def answer_schema(self) -> dict[str, JsonValue]:
        """The JSON Schema of the judge's answer. The reason comes before the level."""
        one: dict[str, JsonValue] = {
            "type": "object",
            "properties": {
                "reason": {"type": "string", "minLength": 1},
                "level": {"type": "integer", "minimum": 0, "maximum": TOP_LEVEL},
            },
            "required": ["reason", "level"],
            "additionalProperties": False,
        }
        return {
            "type": "object",
            "properties": {c.id: one for c in self.criteria},
            "required": [c.id for c in self.criteria],
            "additionalProperties": False,
        }


class Verdict(_Model):
    """One judgement of one output, or why there is none."""

    rubric: str = Field(description="The hash of the rubric the levels were given under.")
    provider: str | None = None
    model: str | None = None
    same_vendor: bool = Field(
        default=False, description="No pinned judge came from another vendor than the run's."
    )
    levels: dict[str, int] = Field(default_factory=dict[str, int])
    reasons: dict[str, str] = Field(
        default_factory=dict[str, str],
        description="In reports only: a recording or a baseline never holds one.",
    )
    not_judged: str | None = None
    usage: GoldenUsage = Field(default_factory=GoldenUsage)

    @property
    def score(self) -> float | None:
        if self.not_judged is not None or not self.levels:
            return None
        return sum(self.levels.values()) / (TOP_LEVEL * len(self.levels))

    def without_reasons(self) -> "Verdict":
        return self.model_copy(update={"reasons": {}})


def _once(pairs: list[tuple[str, object]]) -> dict[str, object]:
    seen: dict[str, object] = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError("a key is answered twice")
        seen[key] = value
    return seen


_FENCE: Final = re.compile(r"\A```(?:json)?\s*(.*?)\s*```\Z", re.DOTALL)


def parse_answer(text: str, rubric: Rubric) -> tuple[dict[str, int], dict[str, str]]:
    """`(levels, reasons)` of the judge's answer, each criterion of the rubric answered exactly
    once. Raises `ValueError` saying what is wrong."""
    stripped = text.strip()
    if fenced := _FENCE.match(stripped):
        stripped = fenced.group(1)
    try:
        answer = json.loads(stripped, object_pairs_hook=_once)
    except json.JSONDecodeError as e:
        raise ValueError(f"the answer is not JSON ({e.msg})") from None
    if not isinstance(answer, dict):
        raise ValueError("the answer is not a JSON object")
    wanted = [c.id for c in rubric.criteria]
    given: dict[str, object] = dict(answer)  # pyright: ignore[reportUnknownArgumentType]
    if missing := [name for name in wanted if name not in given]:
        raise ValueError(f"no answer for {', '.join(missing)}")
    if any(name not in wanted for name in given):
        # Not named: the name is the model's own text, and this error is recorded.
        raise ValueError("there is an answer for a criterion the rubric does not have")
    levels: dict[str, int] = {}
    reasons: dict[str, str] = {}
    for name in wanted:
        entry = given[name]
        if not isinstance(entry, dict):
            raise ValueError(f"{name} is not an object with a reason and a level")
        fields: dict[str, object] = dict(entry)  # pyright: ignore[reportUnknownArgumentType]
        level, reason = fields.get("level"), fields.get("reason")
        if type(level) is not int or not 0 <= level <= TOP_LEVEL:
            raise ValueError(f"the level of {name} is not a whole number from 0 to {TOP_LEVEL}")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{name} has no reason")
        # One line with no control characters: it is printed to a terminal.
        line = " ".join(reason.split())
        levels[name], reasons[name] = level, "".join(c for c in line if c.isprintable())
    return levels, reasons


def vendor_of(model: str) -> str:
    """Who makes a model, read from its name: Copilot reports no vendor."""
    family = model.split("-")[0].lower()
    return _VENDORS.get(family, family)


def choose_judge(judges: Sequence[str], run_models: Sequence[str]) -> tuple[str, bool]:
    """The first of `judges` whose vendor served none of the run's calls, as `(model,
    same_vendor)`. When there is none, the first of all, and `same_vendor` says so."""
    served = {vendor_of(m) for m in run_models}
    for model in judges:
        if vendor_of(model) not in served:
            return model, False
    return judges[0], True
