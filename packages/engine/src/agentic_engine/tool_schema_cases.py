"""The shared cases of `schemas/fixtures/tool-schemas.json` (15.7).

The tool form builds an input schema from fields in the browser, and the server refuses a schema
that is not a valid port schema (4.2, `schema_problem`). The cases are schemas with the server's
own verdict (`problem`, from `schema_problem`, `None` when it is accepted) and whether the field
builder opens them as fields (`editable`, written here by hand: it is the builder's contract).
`scripts/export_workflow_schema.py` writes them, and a test in each language reads the file: the
engine checks every verdict, the web checks that the builder opens exactly the `editable` ones and
writes back schemas the server accepts.
"""

from typing import Any

from pydantic import JsonValue

from agentic_engine.ports import schema_problem

_OBJECT: dict[str, JsonValue] = {"type": "object"}


def _root(
    properties: dict[str, JsonValue] | None = None,
    required: list[str] | None = None,
    extra: dict[str, JsonValue] | None = None,
    **more: JsonValue,
) -> dict[str, JsonValue]:
    schema: dict[str, JsonValue] = {"type": "object"}
    if properties is not None:
        schema["properties"] = properties
    if required:
        schema["required"] = list(required)
    schema.update(extra or {})
    schema.update(more)
    return schema


# (name, schema, editable): `editable` means the builder opens it as fields.
_CASES: list[tuple[str, dict[str, JsonValue], bool]] = [
    ("no fields", _root({}, additionalProperties=False), True),
    ("bare object", dict(_OBJECT), True),
    (
        "one required text",
        _root({"path": {"type": "string"}}, ["path"], additionalProperties=False),
        True,
    ),
    (
        "every kind",
        _root(
            {
                "q": {"type": "string", "description": "What to look up."},
                "limit": {"type": "integer"},
                "ratio": {"type": "number"},
                "dry_run": {"type": "boolean"},
                "kind": {"type": "string", "enum": ["a", "b"]},
                "tags": {"type": "array", "items": {"type": "string"}},
                "scores": {"type": "array", "items": {"type": "number"}},
            },
            ["q", "kind"],
            additionalProperties=False,
        ),
        True,
    ),
    ("open object", _root({"q": {"type": "string"}}), True),
    ("not an object", {"type": "string"}, False),
    ("no type", {"properties": {"q": {"type": "string"}}}, False),
    ("unknown type", _root({"q": {"type": "text"}}), False),
    ("remote ref", _root({"q": {"$ref": "https://example.com/s.json"}}), False),
    (
        "local ref",
        _root({"q": {"$ref": "#/$defs/q"}}, extra={"$defs": {"q": {"type": "string"}}}),
        False,
    ),
    ("one of", _root({"q": {"oneOf": [{"type": "string"}, {"type": "integer"}]}}), False),
    (
        "nested object",
        _root({"q": {"type": "object", "properties": {"a": {"type": "string"}}}}),
        False,
    ),
    ("array of objects", _root({"q": {"type": "array", "items": {"type": "object"}}}), False),
    (
        "a bound the builder has no field for",
        _root({"n": {"type": "integer", "minimum": 1}}),
        False,
    ),
    ("two types", _root({"q": {"type": ["string", "null"]}}), False),
    ("enum of numbers", _root({"q": {"type": "integer", "enum": [1, 2]}}), False),
    (
        "required is not a list",
        {"type": "object", "properties": {"q": {"type": "string"}}, "required": "q"},
        False,
    ),
    (
        "another dialect",
        _root({}, extra={"$schema": "http://json-schema.org/draft-07/schema#"}),
        False,
    ),
]


def tool_schema_cases() -> list[dict[str, Any]]:
    """Every case with the server's verdict on it."""
    return [
        {
            "name": name,
            "schema": schema,
            "problem": schema_problem(schema),
            "editable": editable,
        }
        for name, schema, editable in _CASES
    ]
