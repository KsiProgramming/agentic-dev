"""The shared cases of `schemas/fixtures/template-parameters.json` (15.2).

The publish dialog lists the fields a parameter may bind in the browser, from the node manifests, so
the browser and the engine must agree on which (node type, path) is bindable and what kind it is.
This module makes the cases (a workflow, the parameters on it, their issues, and the ops a set of
values makes) from the engine's own functions; `scripts/export_workflow_schema.py` writes them, and
a test in each language reads the file. A hand-written expectation lives in the engine's tests.
"""

from typing import Any

from agentic_engine.spec import WorkflowSpec
from agentic_engine.templates.parameters import (
    BINDABLE,
    Kind,
    ParameterTarget,
    ParameterValueError,
    Refusal,
    TemplateParameter,
    bindable_fields,
    bindable_kind,
    check_parameters,
    ops_json,
    parameters_schema,
    values_to_ops,
)

CASES_SPEC: dict[str, Any] = {
    "spec_version": "0",
    "id": "docs-flow",
    "name": "Docs flow",
    "description": "Documents a folder.",
    "root": {
        "type": "sequence",
        "id": "main",
        "steps": [
            {
                "type": "tool",
                "id": "lint",
                "tool": "scan.lint",
                "args": {"path": "src", "ecosystems": ["python"], "limit": 20, "strict": False},
            },
            {
                "type": "agent",
                "id": "writer",
                "role": "Writer",
                "instructions": "Document the folder.",
                "tools": ["repo.read_file"],
            },
            {
                "type": "loop",
                "id": "fix",
                "body": {
                    "type": "agent",
                    "id": "fixer",
                    "role": "Fixer",
                    "instructions": "Fix what the linter found.",
                    "model": "claude-sonnet-4-5",
                },
                "until": "iteration >= 2",
                "max_iterations": 3,
            },
            {"type": "gate", "id": "approve", "title": "Approve"},
            {
                "type": "tool",
                "id": "open_pr",
                "tool": "jira.comment",
                "args": {"issue": "ABC-1", "body": "Done."},
            },
        ],
    },
}
"""The workflow the cases bind to: a tool node, two agents, a loop, a gate and a Jira writer."""


def _target(node_id: str | None, path: str) -> dict[str, Any]:
    return {"node_id": node_id, "path": path}


def _parameter(
    key: str, *targets: tuple[str | None, str], required: bool = False
) -> dict[str, Any]:
    return {
        "key": key,
        "title": key.replace("_", " ").capitalize(),
        "required": required,
        "targets": [_target(*t) for t in targets],
    }


_KIND_TARGETS: tuple[tuple[str | None, str], ...] = (
    ("writer", "instructions"),
    ("writer", "role"),
    ("writer", "model"),
    ("writer", "tools"),
    ("writer", "provider"),
    ("writer", "paths"),
    ("writer", "id"),
    ("writer", "type"),
    ("writer", "start_from"),
    ("lint", "tool"),
    ("lint", "args.path"),
    ("lint", "args.ecosystems"),
    ("lint", "args.limit"),
    ("lint", "args.strict"),
    ("lint", "args.nothing"),
    ("fix", "max_iterations"),
    ("fix", "until"),
    ("fix", "body"),
    ("fixer", "instructions"),
    ("approve", "title"),
    ("approve", "prompt"),
    ("open_pr", "args.title"),
    ("missing", "instructions"),
    ("writer", "instructions[0]"),
    ("writer", "no such"),
    (None, "name"),
    (None, "description"),
    (None, "provider"),
    (None, "budget_usd"),
    (None, "breakers"),
)

_ISSUE_CASES: tuple[tuple[str, list[dict[str, Any]]], ...] = (
    ("one text parameter", [_parameter("focus", ("writer", "instructions"))]),
    (
        "one parameter, two targets of one kind",
        [_parameter("folder", ("lint", "args.path"), ("fixer", "role"), required=True)],
    ),
    (
        "two targets of different kinds",
        [_parameter("mixed", ("writer", "instructions"), ("fix", "max_iterations"))],
    ),
    (
        "the same path twice",
        [
            _parameter("a", ("writer", "role")),
            _parameter("b", ("writer", "role")),
        ],
    ),
    ("a duplicate key", [_parameter("a", ("writer", "role")), _parameter("a", ("fixer", "role"))]),
    (
        "paths that change what a run may do",
        [
            _parameter("tools", ("writer", "tools")),
            _parameter("tool", ("lint", "tool")),
            _parameter("gate", ("approve", "title")),
            _parameter("pr", ("open_pr", "args.title")),
            _parameter("until", ("fix", "until")),
        ],
    ),
    (
        "an unknown node and a bad path",
        [_parameter("x", ("nope", "role")), _parameter("y", ("writer", "a b"))],
    ),
)

_BIND_CASES: tuple[tuple[str, list[dict[str, Any]], dict[str, Any]], ...] = (
    (
        "a value that differs from the default sets every target",
        [
            _parameter("folder", ("lint", "args.path"), ("fixer", "role")),
            _parameter("rounds", ("fix", "max_iterations")),
        ],
        {"folder": "docs", "rounds": 2},
    ),
    (
        "a value equal to the default makes no op",
        [_parameter("folder", ("lint", "args.path"))],
        {"folder": "src"},
    ),
    (
        "no value makes no op",
        [_parameter("folder", ("lint", "args.path"))],
        {},
    ),
    (
        "a required parameter with no value",
        [_parameter("folder", ("lint", "args.path"), required=True)],
        {},
    ),
    (
        "a number out of its bounds",
        [_parameter("rounds", ("fix", "max_iterations"))],
        {"rounds": 0},
    ),
    (
        "text where a number goes",
        [_parameter("rounds", ("fix", "max_iterations"))],
        {"rounds": "two"},
    ),
    (
        "a key the template does not have",
        [_parameter("rounds", ("fix", "max_iterations"))],
        {"other": 1},
    ),
    (
        "a list of text",
        [_parameter("ecosystems", ("lint", "args.ecosystems"))],
        {"ecosystems": ["python", "node"]},
    ),
    (
        "yes or no",
        [_parameter("strict", ("lint", "args.strict"))],
        {"strict": True},
    ),
)


def _kind_json(found: Kind | Refusal) -> dict[str, Any]:
    if isinstance(found, Refusal):
        return {"refused": found.code}
    return found.model_dump(mode="json", exclude_none=True)


def template_parameter_cases() -> dict[str, Any]:
    """The whole fixture: the workflow, the kind of each target, the issues of each set of
    parameters, and what binding values does."""
    spec = WorkflowSpec.model_validate(CASES_SPEC).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    kinds = [
        {
            "node_id": node_id,
            "path": path,
            **_kind_json(bindable_kind(spec, ParameterTarget(node_id=node_id, path=path))),
        }
        for node_id, path in _KIND_TARGETS
    ]
    issues: list[dict[str, Any]] = []
    for name, raw in _ISSUE_CASES:
        parameters = [TemplateParameter.model_validate(p) for p in raw]
        found = check_parameters(spec, parameters)
        issues.append(
            {
                "name": name,
                "parameters": raw,
                "issues": [[i.index, i.field, i.code] for i in found],
            }
        )
    binds: list[dict[str, Any]] = []
    for name, raw, values in _BIND_CASES:
        parameters = [TemplateParameter.model_validate(p) for p in raw]
        case: dict[str, Any] = {
            "name": name,
            "parameters": raw,
            "values": values,
            "schema": parameters_schema(spec, parameters),
        }
        try:
            case["ops"] = ops_json(values_to_ops(spec, parameters, values))
        except ParameterValueError as e:
            case["error"] = e.key
        binds.append(case)
    return {
        "spec": spec,
        "bindable": {kind: list(paths) for kind, paths in BINDABLE.items()},
        "bindable_fields": [
            {"node_id": f.node_id, "path": f.path, "kind": f.kind.kind}
            for f in bindable_fields(spec)
        ],
        "kinds": kinds,
        "issues": issues,
        "binds": binds,
    }


__all__ = ["CASES_SPEC", "template_parameter_cases"]
