"""The hash of the workflow a recording ran (17.3): a built-in template whose workflow changed
needs a new recording."""

import hashlib
import json
from typing import cast

from agentic_engine.spec import WorkflowSpec


def workflow_hash(spec: WorkflowSpec) -> str:
    """Changes with what a run of `spec` does, not with what only people read (its name and
    description, a node's rationale, the input field's texts) or with a default written out, so a
    new optional field of the schema leaves every recording good. A route's or a resource's
    description is given to an agent, so it counts."""
    document = spec.model_dump(mode="json", by_alias=True, exclude_defaults=True)
    document.pop("name", None)
    document.pop("description", None)
    # Of the input, only its texts for people go: `required` and `kind` change the run.
    for text in ("label", "description", "example"):
        document.get("input", {}).pop(text, None)
    text = json.dumps(_without_rationales(document), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _without_rationales(value: object) -> object:
    if isinstance(value, list):
        return [_without_rationales(v) for v in cast("list[object]", value)]
    if not isinstance(value, dict):
        return value
    found = cast("dict[str, object]", value)
    node = "type" in found and "id" in found
    return {k: _without_rationales(v) for k, v in found.items() if not (node and k == "rationale")}
