"""A stored workflow version offered as a template (9.9), as a `Template` the ranking can read.

A workspace template is not code: it is the spec of one stored workflow version, which the
workspace's runs and ratings promoted (`agentic_store.workspace_templates`). Wrapping it as a
`Template` lets `rank_templates`, `template_outline` and the Architect's `from_template` treat it
like a built-in one, with two differences: its id is `workspace:<workflow id>` and it takes no
parameters (binding parameters by path is 15.2's).
"""

from typing import Final

from pydantic import BaseModel, ConfigDict

from agentic_engine.spec import WorkflowSpec
from agentic_engine.templates import Template
from agentic_engine.templates.requires import requires_of

WORKSPACE_PREFIX: Final = "workspace:"
"""The start of a workspace template's id."""


class NoParameters(BaseModel):
    """A workspace template takes no options beyond the run's input."""

    model_config = ConfigDict(extra="forbid")


def workspace_template_id(workflow_id: str) -> str:
    return f"{WORKSPACE_PREFIX}{workflow_id}"


def workflow_id_of(template_id: str) -> str | None:
    """The workflow a `workspace:<id>` template id names; `None` for any other id."""
    if not template_id.startswith(WORKSPACE_PREFIX):
        return None
    return template_id[len(WORKSPACE_PREFIX) :] or None


def workspace_template(workflow_id: str, spec: WorkflowSpec) -> Template[NoParameters]:
    """The template a stored version is: its name and description are the spec's, `intents` and
    `keywords` stay empty (the lexical rank then reads the name and the description), and it
    requires what its spec needs."""
    return Template(
        id=workspace_template_id(workflow_id),
        name=spec.name,
        description=spec.description or "",
        params=NoParameters,
        build=lambda _options: spec,
        requires=tuple(requires_of(spec)),
    )


__all__ = [
    "WORKSPACE_PREFIX",
    "NoParameters",
    "workflow_id_of",
    "workspace_template",
    "workspace_template_id",
]
