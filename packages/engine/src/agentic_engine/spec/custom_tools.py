"""Checking the user tools a spec pins and names (15.4).

The engine's checks are synchronous, so the tool versions a document pins (and those pinned by the
workflows it calls) are read first, by `custom_refs`, and handed over as a `CustomCatalogue`, the
way skills are. A workflow pins each tool once (`custom_tools`) and nodes name it `custom.<id>`;
`custom_tool_issues` reports what is wrong with the pins and the names. Legs, writes and gates are
checked by `structure_issues` from the `CustomPins` view (`pinned_view`).

A called workflow keeps its own pins; `merged_pins` joins them into the pins of the expanded tree,
where one tool pinned at two versions is `custom_tool_conflict`.
"""

from collections.abc import Iterator, Mapping, Sequence
from typing import cast

from pydantic import JsonValue

from agentic_engine.ports import check_value, schema_problem
from agentic_engine.spec.models import (
    Node,
    ToolNode,
    ValidationIssue,
    iter_nodes,
    node_tools,
)
from agentic_engine.tool_manifests import CustomCatalogue, CustomPins
from agentic_runtime.custom_tools import CustomToolRef, is_custom, tool_id_of


def custom_refs(raw: object) -> Iterator[tuple[str, int]]:
    """The `(tool id, version)` every `custom_tools` pin in the decoded document `raw` (and any
    document nested in it) names, as written (malformed ones left out): read before a check."""
    match raw:
        case dict():
            for key, value in cast(dict[str, object], raw).items():
                if key == "custom_tools" and isinstance(value, list):
                    for item in cast("list[object]", value):
                        match item:
                            case {"id": str() as tool_id, "version": int() as version} if (
                                not isinstance(version, bool)
                            ):
                                yield tool_id, version
                            case _:
                                pass
                else:
                    yield from custom_refs(value)
        case list():
            for value in cast(list[object], raw):
                yield from custom_refs(value)
        case _:
            pass


def called_pins(called: Mapping[str, JsonValue]) -> list[CustomToolRef]:
    """The pins of the workflows a spec calls (`ExpandedWorkflow.called`), as written; a pin that
    does not parse is left out (the called workflow reports it itself)."""
    found: list[CustomToolRef] = []
    for document in called.values():
        if not isinstance(document, dict):
            continue
        pins = document.get("custom_tools")
        if not isinstance(pins, list):
            continue
        for item in pins:
            try:
                found.append(CustomToolRef.model_validate(item))
            except ValueError:
                continue
    return found


def merged_pins(
    own: Sequence[CustomToolRef], called: Sequence[CustomToolRef] = ()
) -> tuple[list[CustomToolRef], list[ValidationIssue]]:
    """The pins of an expanded tree: its own, then those of the workflows it calls that are new.
    A tool pinned at two versions keeps the first and is a `custom_tool_conflict`: one run calls a
    tool at one version."""
    merged: list[CustomToolRef] = list(own)
    issues: list[ValidationIssue] = []
    by_id = {ref.id: ref for ref in merged}
    for ref in called:
        have = by_id.get(ref.id)
        if have is None:
            by_id[ref.id] = ref
            merged.append(ref)
        elif have.version != ref.version:
            issues.append(
                ValidationIssue(
                    code="custom_tool_conflict",
                    path="custom_tools",
                    message=f"the tool {ref.id!r} is pinned at version {have.version} and at "
                    f"version {ref.version} by a workflow this one calls; a run calls a tool at "
                    "one version, so pin the same version in both",
                )
            )
    return merged, issues


def pinned_view(pins: Sequence[CustomToolRef], catalogue: CustomCatalogue) -> CustomPins:
    """The pinned tools the workspace has, by `custom.<id>`."""
    return {
        f"custom.{ref.id}": entry
        for ref in pins
        if (entry := catalogue.get((ref.id, ref.version))) is not None
    }


def custom_tool_issues(
    root: Node, pins: Sequence[CustomToolRef], catalogue: CustomCatalogue
) -> list[ValidationIssue]:
    """The user tool issues of a spec whose tree is `root` and whose pins are `pins`.

    On `custom_tools[i]`: `unknown_custom_tool` (the workspace has no such version) and
    `custom_tool_unpublished` (a draft of a tool that has a published version). On a node:
    `custom_tool_unpinned` (it names `custom.x` and the workflow does not pin `x`) and
    `invalid_args` (a tool node's static `args` do not match the pinned input schema)."""
    issues: list[ValidationIssue] = []
    for i, ref in enumerate(pins):
        entry = catalogue.get((ref.id, ref.version))
        at = f"custom_tools[{i}]"
        if entry is None:
            issues.append(
                ValidationIssue(
                    code="unknown_custom_tool",
                    path=at,
                    message=f"the workspace has no tool {ref.id!r} at version {ref.version}",
                )
            )
        elif not entry.attachable:
            issues.append(
                ValidationIssue(
                    code="custom_tool_unpublished",
                    path=at,
                    message=f"tool {ref.id!r} version {ref.version} is a draft; {ref.id!r} has a "
                    "published version, so pin one of its published versions, or publish this one",
                )
            )
    pinned = {f"custom.{ref.id}": ref for ref in pins}
    for path, node in iter_nodes(root):
        for name in node_tools(node):
            if not is_custom(name):
                continue
            where = f"{path}.tool" if isinstance(node, ToolNode) else path
            if tool_id_of(name) is None or name not in pinned:
                issues.append(
                    ValidationIssue(
                        code="custom_tool_unpinned",
                        path=where,
                        node_id=node.id,
                        message=f"node {node.id!r} at {path}: {name!r} is not in this workflow's "
                        "`custom_tools`; pin the tool and its version there",
                    )
                )
        if isinstance(node, ToolNode) and is_custom(node.tool) and node.args_from is None:
            ref = pinned.get(node.tool)
            entry = catalogue.get((ref.id, ref.version)) if ref is not None else None
            if entry is not None and (problem := _args_problem(entry.input_schema, node.args)):
                issues.append(
                    ValidationIssue(
                        code="invalid_args",
                        path=f"{path}.args",
                        node_id=node.id,
                        message=f"node {node.id!r}: the arguments do not match the input schema "
                        f"of {node.tool}: {problem}",
                    )
                )
    return issues


def _args_problem(schema: Mapping[str, JsonValue], args: Mapping[str, JsonValue]) -> str | None:
    if not schema or schema_problem(dict(schema)) is not None:
        return None
    errors = check_value(dict(schema), dict(args))
    if not errors:
        return None
    first = errors[0]
    where = first.pointer or "the arguments"
    return f"{where}: {first.message}"
