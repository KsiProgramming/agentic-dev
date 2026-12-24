"""The parameters of a published template (15.2): values bound to a stored spec by path.

A published workflow is offered as a template with parameters. Each parameter has a key, a title and
one or more targets, `{node_id?, path}`, the addressing `setParam` uses (without `node_id`, the
document's own params). Starting the template applies the values as `setParam` ops on the version's
spec, so one set of rules and one validator cover it (principle 1). Everything here is pure.

What a parameter may set is limited to text, numbers and choices that cannot change what a run may
do or which way it goes (principles 2 and 3): tools, providers, paths, gates, CEL expressions and
breakers are refused when the template is published (`parameter_path_not_allowed`), and the bound
spec is validated in full when a run starts, as any run's is.
`schemas/fixtures/template-parameters.json` pins the kinds, issues and ops, and the web's publish
dialog reads it.
"""

import json
import re
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Final, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from agentic_engine.nodes import manifest_for
from agentic_engine.spec import (
    COMMIT_TOOLS,
    CREATE_TOOLS,
    JIRA_WRITE_TOOLS,
    PUBLISH_TOOLS,
    OpError,
    SetParam,
    apply_ops,
)
from agentic_engine.spec.models import NodeId
from agentic_runtime.prompts import ARGUMENT_NAME_PATTERN, ARGUMENT_VALUE_MAX

TEMPLATE_ICONS: Final = (
    "file-text",
    "shield-check",
    "bug",
    "git-pull-request",
    "wrench",
    "flask-conical",
    "book-open",
    "rocket",
    "search",
    "package",
    "layers",
    "workflow",
)
"""The icons a published template may take (lucide names): a fixed set, validated server-side, so
free text never reaches the page as an icon lookup."""

type TemplateIcon = Literal[
    "file-text",
    "shield-check",
    "bug",
    "git-pull-request",
    "wrench",
    "flask-conical",
    "book-open",
    "rocket",
    "search",
    "package",
    "layers",
    "workflow",
]

MAX_PARAMETERS: Final = 20
MAX_TARGETS: Final = 8
TEXT_MAX_LENGTH: Final = 200
"""A one-line text value: the run sheet draws a text field up to this many characters."""
LONG_TEXT_MAX_LENGTH: Final = 20_000
LIST_MAX_ITEMS: Final = 50
LIST_ITEM_MAX_LENGTH: Final = 500

type KindName = Literal[
    "text", "long_text", "text_list", "choice", "choice_list", "integer", "boolean"
]

type ParameterCode = Literal[
    "parameter_unknown_node",
    "parameter_invalid_path",
    "parameter_path_not_allowed",
    "parameter_kind_unsupported",
    "parameter_kinds_differ",
    "parameter_target_twice",
    "parameter_duplicate_key",
]


class ParameterTarget(BaseModel):
    """One place a parameter sets: a node's parameter, or the document's without `node_id`."""

    model_config = ConfigDict(extra="forbid")

    node_id: NodeId | None = Field(default=None, description="Unset: the document's own params.")
    path: str = Field(
        min_length=1,
        max_length=200,
        description="The parameter, by its JSON field names (as `setParam`), e.g. `instructions`.",
    )


class TemplateParameter(BaseModel):
    """What a person fills in when they start the template."""

    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
    title: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    required: bool = False
    targets: list[ParameterTarget] = Field(min_length=1, max_length=MAX_TARGETS)


class Kind(BaseModel):
    """The kind of value a path takes, as the run sheet draws it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: KindName
    options: list[str] | None = Field(default=None, description="The choices.")
    minimum: int | None = None
    maximum: int | None = None
    max_length: int | None = None
    min_length: int | None = None


class ParameterIssue(BaseModel):
    """Why a parameter cannot be published: `index` is the parameter's place in the list, `field`
    which part of it (`key`, `targets[1]`)."""

    model_config = ConfigDict(extra="forbid")

    index: int
    field: str
    code: ParameterCode
    message: str


class Refusal(BaseModel):
    """A path that cannot be bound, and why."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: ParameterCode
    message: str


class ParameterValueError(Exception):
    """A value does not fit its parameter. `key` names the parameter."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(f"{key}: {message}")
        self.key = key
        self.message = message


BINDABLE: Final[dict[str, tuple[str, ...]]] = {
    "agent": ("role", "instructions", "model", "instructions_from.arguments."),
    "tool": ("args.",),
    "router": ("classifier.instructions", "classifier.model", "routes[].description"),
    "loop": ("max_iterations",),
    "orchestrator": ("hub.role", "hub.instructions", "hub.model"),
    "reduce": ("strategy", "separator", "agent.instructions", "agent.model"),
}
"""What each kind of node lets a parameter set (a path with `[]` for any list index; `args.` is
every argument of a tool node, subject to `UNBINDABLE_TOOLS`, and
`instructions_from.arguments.` every argument of an agent's team prompt, 15.9).
Everything else is refused: an
agent's or hub's `tools`, `provider`, `paths`, `protect`, `start_from` and `review`, a tool node's
`tool`, every gate parameter, CEL expressions (`when`, `until`, `over`, a subflow's `input` and
`workflow`), a parallel's join, a map's concurrency, and the port and artifact wiring. A field the
list does not name is refused, so what is ambiguous is never bound."""

_PROMPT_ARGUMENTS: Final = "instructions_from.arguments."

UNBINDABLE_TOOLS: Final = PUBLISH_TOOLS | CREATE_TOOLS | JIRA_WRITE_TOOLS | COMMIT_TOOLS
"""A tool node that publishes, creates, writes to Jira or commits keeps the arguments the
publisher reviewed: the writers' arguments are never parameters."""

DOCUMENT_BINDABLE: Final = ("name", "description")
"""The document's own params a parameter may set (not `provider`, `budget_usd`, `breakers` or the
ports)."""

_SHAPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*|\[\d+\])*")
_PART = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\[\d+\]")
_INDEX = re.compile(r"\[\d+\]")


def _parts(path: str) -> list[str | int] | None:
    if path.startswith(_PROMPT_ARGUMENTS):
        # A prompt's argument is one name, which may hold `.` and `-` (MCP names such as
        # `file-path`), so it is the rest of the path, not a path of its own.
        name = path.removeprefix(_PROMPT_ARGUMENTS)
        if not re.fullmatch(ARGUMENT_NAME_PATTERN, name):
            return None
        return ["instructions_from", "arguments", name]
    if not _SHAPE.fullmatch(path):
        return None
    return [int(p[1:-1]) if p.startswith("[") else p for p in _PART.findall(path)]


def _generic(parts: Sequence[str | int]) -> str:
    """`routes[1].description` as `routes[].description`."""
    out = ""
    for part in parts:
        out += "[]" if isinstance(part, int) else (f".{part}" if out else part)
    return out


def _children(node: Mapping[str, object]) -> list[Mapping[str, object]]:
    found: list[Mapping[str, object]] = []
    for slot in ("steps", "branches"):
        items = node.get(slot)
        if isinstance(items, list):
            found.extend(
                cast(Mapping[str, object], i)
                for i in cast(list[object], items)
                if isinstance(i, dict)
            )
    for slot in ("body", "default"):
        item = node.get(slot)
        if isinstance(item, dict):
            found.append(cast(Mapping[str, object], item))
    routes = node.get("routes")
    if isinstance(routes, list):
        for route in cast(list[object], routes):
            then = (
                cast(Mapping[str, object], route).get("then") if isinstance(route, dict) else None
            )
            if isinstance(then, dict):
                found.append(cast(Mapping[str, object], then))
    return found


def find_node(spec: Mapping[str, object], node_id: str) -> Mapping[str, object] | None:
    """The node of `spec` (a decoded document) with `node_id`, anywhere in its tree."""
    root = spec.get("root")
    stack: list[Mapping[str, object]] = (
        [cast(Mapping[str, object], root)] if isinstance(root, dict) else []
    )
    while stack:
        node = stack.pop()
        if node.get("id") == node_id:
            return node
        stack.extend(_children(node))
    return None


_MISSING: Final = object()


def _value_at(root: object, parts: Sequence[str | int]) -> object:
    value = root
    for part in parts:
        if isinstance(part, int):
            if not isinstance(value, list) or part >= len(cast(list[object], value)):
                return _MISSING
            value = cast(list[object], value)[part]
        else:
            if not isinstance(value, dict) or part not in value:
                return _MISSING
            value = cast(dict[str, object], value)[part]
    return value


def _resolve(schema: object, defs: Mapping[str, Any]) -> dict[str, Any] | None:
    if not isinstance(schema, dict):
        return None
    out = cast(dict[str, Any], schema)
    if isinstance(ref := out.get("$ref"), str):
        return _resolve(defs.get(ref.removeprefix("#/$defs/")), defs)
    return out


def _schema_at(
    root: Mapping[str, Any], parts: Sequence[str | int]
) -> tuple[dict[str, Any] | None, bool]:
    """The manifest's schema at `parts`, and whether the schema knows that field at all. `None`
    with `True`: the schema says the field is free-form (an object with no properties)."""
    defs = cast(Mapping[str, Any], root.get("$defs", {}))
    schema: dict[str, Any] | None = dict(root)
    for part in parts:
        schema = _resolve(schema, defs)
        if schema is None:
            return None, False
        if isinstance(part, int):
            if schema.get("type") != "array":
                return None, False
            schema = _resolve(schema.get("items"), defs)
        else:
            properties = schema.get("properties")
            if isinstance(properties, dict) and part in properties:
                schema = _resolve(cast(dict[str, Any], properties)[part], defs)
            elif schema.get("type") == "object" and "properties" not in schema:
                return None, True
            else:
                return None, False
        if schema is None:
            return None, False
    return _resolve(schema, defs), True


def _ui_at(ui: Mapping[str, Any], parts: Sequence[str | int]) -> Mapping[str, Any]:
    node: Mapping[str, Any] = ui
    for part in parts:
        step = node.get("items" if isinstance(part, int) else part, {})
        node = cast(Mapping[str, Any], step) if isinstance(step, dict) else {}
    return node


def _kind_of_schema(schema: Mapping[str, Any], widget: str | None = None) -> Kind | None:
    """The kind a JSON Schema fragment is, as the run sheet's `SchemaFields` draws it, or `None`."""
    options = schema.get("enum")
    if isinstance(options, list) and all(isinstance(o, str) for o in cast(list[object], options)):
        return Kind(kind="choice", options=list(cast(list[str], options)))
    match schema.get("type"):
        case "string":
            if widget == "textarea":
                return Kind(
                    kind="long_text",
                    min_length=_int(schema.get("minLength")),
                    max_length=_int(schema.get("maxLength")) or LONG_TEXT_MAX_LENGTH,
                )
            return Kind(
                kind="text",
                min_length=_int(schema.get("minLength")),
                max_length=_int(schema.get("maxLength")) or TEXT_MAX_LENGTH,
            )
        case "integer":
            return Kind(
                kind="integer",
                minimum=_int(schema.get("minimum")),
                maximum=_int(schema.get("maximum")),
            )
        case "boolean":
            return Kind(kind="boolean")
        case "array":
            items = schema.get("items")
            if not isinstance(items, dict) or cast(dict[str, Any], items).get("type") != "string":
                return None
            choices = cast(dict[str, Any], items).get("enum")
            if isinstance(choices, list):
                return Kind(
                    kind="choice_list", options=[str(c) for c in cast(list[object], choices)]
                )
            return Kind(kind="text_list")
        case _:
            return None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _kind_of_value(value: object) -> Kind | None:
    """The kind of a path the manifest has no schema for (a tool node's argument), from what the
    version holds there now."""
    if isinstance(value, bool):
        return Kind(kind="boolean")
    if isinstance(value, int):
        return Kind(kind="integer")
    if isinstance(value, str):
        if len(value) > TEXT_MAX_LENGTH or "\n" in value:
            return Kind(kind="long_text", max_length=LONG_TEXT_MAX_LENGTH)
        return Kind(kind="text", max_length=TEXT_MAX_LENGTH)
    if isinstance(value, list) and all(isinstance(v, str) for v in cast(list[object], value)):
        return Kind(kind="text_list")
    return None


def _tighter(a: int | None, b: int | None, pick: Any) -> int | None:
    return b if a is None else a if b is None else cast(int, pick(a, b))


def _merge(a: Kind, b: Kind) -> Kind | None:
    """The kind a value must be to fit both targets (`None` when they take different kinds): the
    same kind and choices, and the tighter of their limits."""
    if a.kind != b.kind or a.options != b.options:
        return None
    return Kind(
        kind=a.kind,
        options=a.options,
        minimum=_tighter(a.minimum, b.minimum, max),
        maximum=_tighter(a.maximum, b.maximum, min),
        min_length=_tighter(a.min_length, b.min_length, max),
        max_length=_tighter(a.max_length, b.max_length, min),
    )


def _refuse(code: ParameterCode, message: str) -> Refusal:
    return Refusal(code=code, message=message)


def bindable_kind(spec: Mapping[str, object], target: ParameterTarget) -> Kind | Refusal:
    """The kind of value `target` takes in `spec`, or why it cannot be bound. A decoded document
    is read, never changed."""
    parts = _parts(target.path)
    if parts is None:
        return _refuse(
            "parameter_invalid_path",
            f"{target.path!r} is not a parameter path; use field names, `.` and `[index]`",
        )
    if target.node_id is None:
        if len(parts) != 1 or parts[0] not in DOCUMENT_BINDABLE:
            return _refuse(
                "parameter_path_not_allowed",
                f"{target.path!r} of the document cannot be a parameter; only "
                f"{' and '.join(DOCUMENT_BINDABLE)} can",
            )
        value = _value_at(spec, parts)
        kind = (
            Kind(kind="long_text", max_length=LONG_TEXT_MAX_LENGTH)
            if parts[0] == "description"
            else Kind(kind="text", max_length=TEXT_MAX_LENGTH)
        )
        return (
            kind
            if value is _MISSING or isinstance(value, str)
            else _refuse("parameter_kind_unsupported", f"{target.path!r} does not hold text")
        )
    node = find_node(spec, target.node_id)
    if node is None:
        return _refuse("parameter_unknown_node", f"there is no node {target.node_id!r}")
    kind_name = str(node.get("type"))
    where = f"{kind_name} {target.node_id!r}"
    allowed = BINDABLE.get(kind_name, ())
    generic = _generic(parts)
    if kind_name == "tool" and generic.startswith("args."):
        tool = node.get("tool")
        if tool in UNBINDABLE_TOOLS:
            return _refuse(
                "parameter_path_not_allowed",
                f"the arguments of {tool} cannot be parameters: it writes outside the run",
            )
    elif kind_name == "agent" and generic.startswith(_PROMPT_ARGUMENTS):
        if not isinstance(node.get("instructions_from"), dict):
            return _refuse(
                "parameter_invalid_path", f"{where} takes no instructions from a team prompt"
            )
    elif generic == "instructions" and node.get("instructions_from") is not None:
        return _refuse(
            "parameter_invalid_path",
            f"{where} takes its instructions from a team prompt; bind its arguments instead",
        )
    elif generic not in allowed:
        return _refuse(
            "parameter_path_not_allowed",
            f"{target.path!r} of {where} cannot be a parameter: it changes what a run may do or "
            "how it goes",
        )
    if kind_name == "agent" and generic.startswith(_PROMPT_ARGUMENTS):
        if len(parts) != 3:
            return _refuse("parameter_invalid_path", f"{target.path!r} is not an argument")
        return Kind(kind="long_text", max_length=ARGUMENT_VALUE_MAX)
    manifest = manifest_for(kind_name)
    schema, known = _schema_at(manifest.parameters, parts) if manifest else (None, False)
    value = _value_at(node, parts)
    if schema is not None:
        widget = _ui_at(manifest.ui if manifest else {}, parts).get("ui:widget")
        kind = _kind_of_schema(schema, widget if isinstance(widget, str) else None)
    else:
        if not known:
            return _refuse(
                "parameter_invalid_path", f"{target.path!r} is not a parameter of {where}"
            )
        if value is _MISSING:
            return _refuse(
                "parameter_invalid_path",
                f"{target.path!r} of {where} is not set; set it in the builder first",
            )
        kind = _kind_of_value(value)
    if kind is None:
        return _refuse(
            "parameter_kind_unsupported",
            f"{target.path!r} of {where} is not text, a number, a choice or yes/no",
        )
    return kind


def _default_of(spec: Mapping[str, object], target: ParameterTarget) -> JsonValue:
    parts = _parts(target.path) or []
    root: object = spec
    if target.node_id is not None:
        root = find_node(spec, target.node_id) or {}
    value = _value_at(root, parts)
    return None if value is _MISSING else cast(JsonValue, value)


class BindableField(BaseModel):
    """A field of a stored spec that a parameter may set, with its current value."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    node_id: str | None
    path: str
    kind: Kind
    value: JsonValue = None


def _member(value: object, key: str) -> object:
    return cast(dict[str, object], value).get(key) if isinstance(value, dict) else None


def _candidate_paths(node: Mapping[str, object]) -> list[str]:
    paths: list[str] = []
    for allowed in BINDABLE.get(str(node.get("type")), ()):
        if allowed.endswith("."):
            holder: object = node
            for part in allowed[:-1].split("."):
                holder = _member(holder, part)
            if isinstance(holder, dict):
                paths.extend(f"{allowed}{key}" for key in cast(dict[str, object], holder))
        elif "[]" in allowed:
            head, tail = allowed.split("[].")
            items = node.get(head)
            if isinstance(items, list):
                count = len(cast(list[object], items))
                paths.extend(f"{head}[{i}].{tail}" for i in range(count))
        else:
            paths.append(allowed)
    return paths


def bindable_fields(spec: Mapping[str, object]) -> list[BindableField]:
    """Every place of `spec` a parameter may set, the document's own params first and then the
    nodes in document order: what the publish sheet's field list offers (15.5 gives it to the
    agent that drafts a template's publishing details)."""
    places: list[tuple[str | None, str]] = [(None, path) for path in DOCUMENT_BINDABLE]
    root = spec.get("root")
    stack: list[Mapping[str, object]] = (
        [cast(Mapping[str, object], root)] if isinstance(root, dict) else []
    )
    while stack:
        node = stack.pop(0)
        node_id = node.get("id")
        if isinstance(node_id, str):
            places.extend((node_id, path) for path in _candidate_paths(node))
        stack[0:0] = _children(node)
    found: list[BindableField] = []
    for node_id, path in places:
        if _parts(path) is None:
            continue
        target = ParameterTarget(node_id=node_id, path=path)
        kind = bindable_kind(spec, target)
        if isinstance(kind, Kind):
            found.append(
                BindableField(
                    node_id=node_id, path=path, kind=kind, value=_default_of(spec, target)
                )
            )
    return found


def check_parameters(
    spec: Mapping[str, object], parameters: Sequence[TemplateParameter]
) -> list[ParameterIssue]:
    """Every reason `parameters` cannot be bound to `spec`, in order. Empty: they can."""
    issues: list[ParameterIssue] = []
    keys: set[str] = set()
    taken: set[tuple[str | None, str]] = set()
    for index, parameter in enumerate(parameters):
        if parameter.key in keys:
            issues.append(
                ParameterIssue(
                    index=index,
                    field="key",
                    code="parameter_duplicate_key",
                    message=f"the key {parameter.key!r} is used twice",
                )
            )
        keys.add(parameter.key)
        first: Kind | None = None
        for t_index, target in enumerate(parameter.targets):
            field = f"targets[{t_index}]"
            place = (target.node_id, target.path)
            if place in taken:
                issues.append(
                    ParameterIssue(
                        index=index,
                        field=field,
                        code="parameter_target_twice",
                        message=f"{target.path!r} is set by two parameters or twice by one",
                    )
                )
                continue
            taken.add(place)
            found = bindable_kind(spec, target)
            if isinstance(found, Refusal):
                issues.append(
                    ParameterIssue(index=index, field=field, code=found.code, message=found.message)
                )
            elif first is None:
                first = found
            elif (merged := _merge(first, found)) is not None:
                first = merged
            else:
                issues.append(
                    ParameterIssue(
                        index=index,
                        field=field,
                        code="parameter_kinds_differ",
                        message=f"{target.path!r} takes {found.kind}, "
                        f"but the parameter's first target takes {first.kind}; "
                        "all targets of one parameter must take the same kind of value",
                    )
                )
    return issues


def parameter_kind(spec: Mapping[str, object], parameter: TemplateParameter) -> Kind | None:
    """The kind a parameter takes: what every one of its targets accepts. `None` when it is
    refused (`check_parameters` says why)."""
    merged: Kind | None = None
    for target in parameter.targets:
        found = bindable_kind(spec, target)
        if isinstance(found, Refusal):
            return None
        merged = found if merged is None else _merge(merged, found)
        if merged is None:
            return None
    return merged


def parameter_kinds(
    spec: Mapping[str, object], parameters: Sequence[TemplateParameter]
) -> dict[str, Kind]:
    """The kind of each parameter, by key. A refused parameter is left out."""
    kinds: dict[str, Kind] = {}
    for parameter in parameters:
        if (found := parameter_kind(spec, parameter)) is not None:
            kinds[parameter.key] = found
    return kinds


def parameter_default(spec: Mapping[str, object], parameter: TemplateParameter) -> JsonValue:
    """The version's current value at the parameter's first target (`None` when unset)."""
    return _default_of(spec, parameter.targets[0])


def parameters_schema(
    spec: Mapping[str, object], parameters: Sequence[TemplateParameter]
) -> dict[str, Any]:
    """The JSON Schema the run sheet draws (`SchemaFields`): one property per parameter, enums
    inline, the default the version's current value at the first target."""
    properties: dict[str, Any] = {}
    for parameter in parameters:
        kind = parameter_kind(spec, parameter)
        if kind is None:
            continue
        prop: dict[str, Any] = {"title": parameter.title}
        if parameter.description:
            prop["description"] = parameter.description
        match kind.kind:
            case "text" | "long_text":
                prop["type"] = "string"
                if kind.min_length is not None:
                    prop["minLength"] = kind.min_length
                if kind.max_length is not None:
                    prop["maxLength"] = kind.max_length
            case "text_list":
                prop["type"] = "array"
                prop["items"] = {"type": "string", "maxLength": LIST_ITEM_MAX_LENGTH}
                prop["maxItems"] = LIST_MAX_ITEMS
            case "choice":
                prop["type"] = "string"
                prop["enum"] = list(kind.options or [])
            case "choice_list":
                prop["type"] = "array"
                prop["items"] = {"type": "string", "enum": list(kind.options or [])}
                prop["uniqueItems"] = True
            case "integer":
                prop["type"] = "integer"
                if kind.minimum is not None:
                    prop["minimum"] = kind.minimum
                if kind.maximum is not None:
                    prop["maximum"] = kind.maximum
            case "boolean":
                prop["type"] = "boolean"
        default = parameter_default(spec, parameter)
        if default is not None:
            prop["default"] = default
        properties[parameter.key] = prop
    return {
        "type": "object",
        "properties": properties,
        "required": [p.key for p in parameters if p.required and p.key in properties],
    }


def _check_value(parameter: TemplateParameter, kind: Kind, value: JsonValue) -> None:
    key = parameter.key

    def bad(message: str) -> ParameterValueError:
        return ParameterValueError(key, message)

    match kind.kind:
        case "text" | "long_text":
            if not isinstance(value, str):
                raise bad("must be text")
            if kind.min_length is not None and len(value) < kind.min_length:
                raise bad(f"must be at least {kind.min_length} characters")
            if kind.max_length is not None and len(value) > kind.max_length:
                raise bad(f"must be at most {kind.max_length} characters")
            if kind.kind == "text" and "\n" in value:
                raise bad("must be on one line")
        case "choice":
            if not isinstance(value, str) or value not in (kind.options or []):
                raise bad(f"must be one of {', '.join(kind.options or [])}")
        case "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise bad("must be a whole number")
            if kind.minimum is not None and value < kind.minimum:
                raise bad(f"must be at least {kind.minimum}")
            if kind.maximum is not None and value > kind.maximum:
                raise bad(f"must be at most {kind.maximum}")
        case "boolean":
            if not isinstance(value, bool):
                raise bad("must be yes or no")
        case "text_list" | "choice_list":
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise bad("must be a list of text")
            items = cast(list[str], value)
            if kind.kind == "text_list":
                if len(items) > LIST_MAX_ITEMS:
                    raise bad(f"must have at most {LIST_MAX_ITEMS} items")
                if any(len(v) > LIST_ITEM_MAX_LENGTH for v in items):
                    raise bad(f"each item must be at most {LIST_ITEM_MAX_LENGTH} characters")
            else:
                if len(set(items)) != len(items):
                    raise bad("must not repeat a choice")
                if unknown := next((v for v in items if v not in (kind.options or [])), None):
                    raise bad(f"{unknown!r} is not one of {', '.join(kind.options or [])}")


def values_to_ops(
    spec: Mapping[str, object],
    parameters: Sequence[TemplateParameter],
    values: Mapping[str, JsonValue],
) -> list[SetParam]:
    """The `setParam` ops that bind `values` (one per target; a target that holds the value
    already makes none). Raises `ParameterValueError` for an unknown key, a missing required value,
    or a value that does not fit its kind."""
    by_key = {p.key: p for p in parameters}
    for key in values:
        if key not in by_key:
            raise ParameterValueError(key, "is not a parameter of this template")
    kinds = parameter_kinds(spec, parameters)
    ops: list[SetParam] = []
    arguments: dict[str, dict[str, JsonValue]] = {}
    for parameter in parameters:
        if parameter.key not in values or values[parameter.key] is None:
            if parameter.required:
                raise ParameterValueError(parameter.key, "is required")
            continue
        kind = kinds.get(parameter.key)
        if kind is None:
            raise ParameterValueError(parameter.key, "cannot be bound to this version")
        value = values[parameter.key]
        _check_value(parameter, kind, value)
        # A target that already holds the value needs no op (the default makes none).
        for t in parameter.targets:
            if _default_of(spec, t) == value:
                continue
            if t.node_id is None or not t.path.startswith(_PROMPT_ARGUMENTS):
                ops.append(SetParam(op="setParam", node_id=t.node_id, path=t.path, value=value))
                continue
            # `setParam` cannot name an argument such as `file-path`, so a node's arguments are
            # set as one value.
            node = find_node(spec, t.node_id) or {}
            current = _member(_member(node, "instructions_from"), "arguments")
            held = cast(dict[str, JsonValue], current) if isinstance(current, dict) else {}
            merged = arguments.setdefault(t.node_id, dict(held))
            merged[t.path.removeprefix(_PROMPT_ARGUMENTS)] = value
    ops.extend(
        SetParam(op="setParam", node_id=node_id, path=_PROMPT_ARGUMENTS[:-1], value=values_)
        for node_id, values_ in arguments.items()
    )
    return ops


def bind(
    spec: Mapping[str, object],
    parameters: Sequence[TemplateParameter],
    values: Mapping[str, JsonValue],
) -> dict[str, object]:
    """`spec` with `values` bound: a decoded document, still to be validated like any run's
    (`validate_workflow`). Raises `ParameterValueError`; an op that cannot apply (the spec changed
    under the parameters) is a `ParameterValueError` naming the parameter."""
    ops = values_to_ops(spec, parameters, values)
    if not ops:
        return dict(spec)
    try:
        return apply_ops(spec, ops)
    except OpError as e:
        # The op that failed, else the node the batch's result is about (a limit on the result).
        op = ops[e.op_index] if e.op_index is not None else None
        owner = next(
            (
                p.key
                for p in parameters
                for t in p.targets
                if (
                    op is not None
                    and t.node_id == op.node_id
                    and (t.path == op.path or t.path.startswith(f"{op.path}."))
                )
                or (op is None and e.node_id is not None and t.node_id == e.node_id)
            ),
            parameters[0].key if parameters else "",
        )
        raise ParameterValueError(owner, e.message) from e


def ops_json(ops: Sequence[SetParam]) -> list[dict[str, Any]]:
    """The ops as the fixture and the wire write them."""
    return cast(
        list[dict[str, Any]],
        json.loads(json.dumps([o.model_dump(mode="json", by_alias=True) for o in ops])),
    )


def unbindable_summary() -> dict[str, list[str]]:
    """The fields of each kind of node a parameter cannot set (the manifest's, less `BINDABLE`),
    for the fixture and the docs."""
    out: dict[str, list[str]] = {}
    for kind, allowed in BINDABLE.items():
        manifest = manifest_for(kind)
        if manifest is None:
            continue
        heads = {p.split(".")[0].split("[")[0] for p in allowed}
        out[kind] = sorted(set(manifest.parameters.get("properties", {})) - heads)
    return out


__all__ = [
    "BINDABLE",
    "DOCUMENT_BINDABLE",
    "MAX_PARAMETERS",
    "TEMPLATE_ICONS",
    "UNBINDABLE_TOOLS",
    "BindableField",
    "Kind",
    "ParameterIssue",
    "ParameterTarget",
    "ParameterValueError",
    "Refusal",
    "TemplateIcon",
    "TemplateParameter",
    "bind",
    "bindable_fields",
    "bindable_kind",
    "check_parameters",
    "find_node",
    "ops_json",
    "parameter_default",
    "parameter_kind",
    "parameter_kinds",
    "parameters_schema",
    "values_to_ops",
]
