"""A stored workflow version offered as a template (9.9), as a `Template` the ranking can read.

A workspace template is not code: it is the spec of one stored workflow version, which the
workspace's runs and ratings promoted (`agentic_store.workspace_templates`). Wrapping it as a
`Template` lets `rank_templates`, `template_outline` and the Architect's `from_template` treat it
like a built-in one, with two differences: its id is `workspace:<workflow id>` and, unless a
person published it with parameters (15.2), it takes none. A published template's parameters are
bound to the version's spec by path (`agentic_engine.templates.parameters`).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, override

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from agentic_engine.spec import WorkflowSpec
from agentic_engine.templates import Template
from agentic_engine.templates.parameters import (
    ParameterValueError,
    TemplateParameter,
    bind,
    parameter_default,
    parameter_kind,
    parameters_schema,
)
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


class PublishedValues(BaseModel):
    """The values a published template is started with: its keys are the parameters', checked by
    `bind`, so the model keeps whatever it is given."""

    model_config = ConfigDict(extra="allow")


DEFAULT_SHOWN: Final = 300
"""How much of a text default the Architect is shown."""


def _value_error(key: str, message: str) -> ValidationError:
    """`bind`'s refusal as the `ValidationError` every template raises, so a caller that handles a
    built-in template's options (the Architect's `op_error`, an API's `422`) handles this too."""
    return ValidationError.from_exception_data(
        "PublishedValues",
        [
            {
                "type": "value_error",
                "loc": (key,),
                "input": None,
                "ctx": {"error": ValueError(message)},
            }
        ],
    )


@dataclass(frozen=True)
class PublishedTemplate(Template[PublishedValues]):
    """A published workspace template: the version's spec with its parameters bound by path.
    `document` is the stored version as a decoded document and `published` the parameters."""

    document: dict[str, object] | None = None
    published: tuple[TemplateParameter, ...] = ()

    @override
    def parameters_schema(self) -> dict[str, Any]:
        return parameters_schema(self.document or {}, self.published)

    @override
    def build_spec(self, parameters: Mapping[str, JsonValue]) -> WorkflowSpec:
        """The version's spec with `parameters` bound; with none, the spec as it is stored (to read
        its outline). Raises `ValidationError` naming the parameter that does not fit."""
        document = self.document or {}
        if not parameters:
            return WorkflowSpec.model_validate(document)
        try:
            return WorkflowSpec.model_validate(bind(document, self.published, parameters))
        except ParameterValueError as e:
            raise _value_error(e.key, e.message) from None

    def require(self, parameters: Mapping[str, JsonValue]) -> None:
        """Raises `ValidationError` when a required parameter has no value in `parameters`."""
        for parameter in self.published:
            if parameter.required and parameters.get(parameter.key) is None:
                raise _value_error(parameter.key, "is required")

    def parameter_lines(self) -> list[dict[str, JsonValue]]:
        """What the Architect is told of each parameter: `key`, `title`, `kind`, `required` and
        the `default` (cut at `DEFAULT_SHOWN` characters); a choice also lists its `options`."""
        document = self.document or {}
        lines: list[dict[str, JsonValue]] = []
        for parameter in self.published:
            kind = parameter_kind(document, parameter)
            if kind is None:
                continue
            line: dict[str, JsonValue] = {
                "key": parameter.key,
                "title": parameter.title,
                "kind": kind.kind,
            }
            if parameter.required:
                line["required"] = True
            if kind.options:
                line["options"] = list(kind.options)
            if parameter.description:
                line["description"] = parameter.description
            default = parameter_default(document, parameter)
            if isinstance(default, str) and len(default) > DEFAULT_SHOWN:
                default = default[:DEFAULT_SHOWN] + "..."
            if default is not None:
                line["default"] = default
            lines.append(line)
        return lines


def workspace_template(
    workflow_id: str,
    spec: WorkflowSpec,
    parameters: Sequence[TemplateParameter] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
) -> Template[Any]:
    """The template a stored version is: its name and description are the spec's (a published
    template's own, when given), `intents` and `keywords` stay empty (the lexical rank then reads
    the name and the description), and it requires what its spec needs. `parameters` is `None` for
    a promoted template (no options) and the published list (possibly empty) for a published one."""
    requires = tuple(requires_of(spec))
    shown_description = spec.description or "" if description is None else description
    if parameters is None:
        return Template(
            id=workspace_template_id(workflow_id),
            name=name or spec.name,
            description=shown_description,
            params=NoParameters,
            build=lambda _options: spec,
            requires=requires,
        )
    return PublishedTemplate(
        id=workspace_template_id(workflow_id),
        name=name or spec.name,
        description=shown_description,
        params=PublishedValues,
        build=lambda _options: spec,
        requires=requires,
        document=spec.model_dump(mode="json", by_alias=True, exclude_none=True),
        published=tuple(parameters),
    )


__all__ = [
    "WORKSPACE_PREFIX",
    "NoParameters",
    "PublishedTemplate",
    "PublishedValues",
    "workflow_id_of",
    "workspace_template",
    "workspace_template_id",
]
