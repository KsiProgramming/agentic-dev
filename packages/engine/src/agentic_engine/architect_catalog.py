"""The primitive catalog the Architect reads (9.2): `NODE_MANIFESTS` in a form small enough to give
a model on every call.

`primitive_catalog()` lists each primitive with its parameters in one line each (name, type,
whether it is required, its choices and the first sentence of its description). `primitive_detail`
gives one kind in full: the parameters' JSON Schema, the node the palette adds and the tools it may
be granted. A new primitive appears here with no change to this module.
"""

import re
from typing import Any, cast

from pydantic import JsonValue

from agentic_engine.nodes import NODE_MANIFESTS, NodeManifest, manifest_for

MAX_PARAM_DESCRIPTION = 160
"""Characters of a parameter's one-line description."""

_FIRST_SENTENCE = re.compile(r"^(.+?[.!?])(?:\s|$)", re.DOTALL)


def first_sentence(text: str | None, limit: int = MAX_PARAM_DESCRIPTION) -> str | None:
    """The first sentence of `text` on one line, cut to `limit` characters; `None` for no text."""
    if not text or not text.strip():
        return None
    flat = " ".join(text.split())
    match = _FIRST_SENTENCE.match(flat)
    sentence = match.group(1) if match else flat
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"


def _resolve(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        target = defs.get(ref.removeprefix("#/$defs/"))
        if isinstance(target, dict):
            own = {k: v for k, v in schema.items() if k != "$ref"}
            return {**cast(dict[str, Any], target), **own}
    return schema


def _type_of(schema: dict[str, Any], defs: dict[str, Any]) -> str:
    schema = _resolve(schema, defs)
    declared = schema.get("type")
    if isinstance(declared, str):
        if declared == "array":
            items = schema.get("items")
            if isinstance(items, dict):
                return f"array of {_type_of(cast(dict[str, Any], items), defs)}"
        return declared
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if isinstance(options, list):
            names = [
                _type_of(cast(dict[str, Any], o), defs)
                for o in cast(list[object], options)
                if isinstance(o, dict)
            ]
            return " | ".join(dict.fromkeys(n for n in names if n != "null")) or "any"
    if "const" in schema or "enum" in schema:
        return "string"
    return "object" if "properties" in schema else "any"


def _enum_of(schema: dict[str, Any], defs: dict[str, Any]) -> list[JsonValue] | None:
    schema = _resolve(schema, defs)
    found = schema.get("enum")
    if isinstance(found, list):
        return cast(list[JsonValue], found)
    items = schema.get("items")
    if isinstance(items, dict):
        return _enum_of(cast(dict[str, Any], items), defs)
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if isinstance(options, list):
            for option in cast(list[object], options):
                if isinstance(option, dict) and (e := _enum_of(cast(dict[str, Any], option), defs)):
                    return e
    return None


def _params(manifest: NodeManifest) -> list[dict[str, JsonValue]]:
    return schema_params(manifest.parameters)


def schema_params(
    parameters: dict[str, Any], *, defaults: bool = False
) -> list[dict[str, JsonValue]]:
    """The properties of a JSON Schema object in one line each: name, type, whether it is
    required, its choices and the first sentence of its description. Used for a primitive's
    parameters and for a template's (9.6)."""
    properties = cast(dict[str, Any], parameters.get("properties", {}))
    required = set(cast(list[str], parameters.get("required", [])))
    defs = cast(dict[str, Any], parameters.get("$defs", {}))
    out: list[dict[str, JsonValue]] = []
    for name, raw in properties.items():
        schema = cast(dict[str, Any], raw)
        resolved = _resolve(schema, defs)
        entry: dict[str, JsonValue] = {"name": name, "type": _type_of(schema, defs)}
        if name in required:
            entry["required"] = True
        if (choices := _enum_of(schema, defs)) is not None:
            entry["enum"] = choices
        description = first_sentence(cast("str | None", resolved.get("description")))
        if defaults and ("default" in resolved or "default" in schema):
            default = schema.get("default", resolved.get("default"))
            if default is None or isinstance(default, str | int | float | bool):
                entry["default"] = default
        if description:
            entry["description"] = description
        out.append(entry)
    return out


def primitive_catalog() -> list[dict[str, JsonValue]]:
    """Every primitive in palette order: `kind`, `label`, `description`, `category`, `slots` and
    `params`."""
    return [
        {
            "kind": m.kind,
            "label": m.label,
            "description": m.description,
            "category": m.category,
            "slots": list[JsonValue](m.slots),
            "params": list[JsonValue](_params(m)),
        }
        for m in NODE_MANIFESTS
    ]


def primitive_detail(kind: str) -> dict[str, JsonValue] | None:
    """One primitive in full: `kind`, `label`, `description`, `slots`, its parameters' JSON
    Schema, the node the palette adds (`default`) and the tools it may be granted, each with its
    legs. `None` for an unknown kind."""
    manifest = manifest_for(kind)
    if manifest is None:
        return None
    full = manifest.model_dump(mode="json")
    return {
        "kind": manifest.kind,
        "label": manifest.label,
        "description": manifest.description,
        "category": manifest.category,
        "slots": full["slots"],
        "parameters": full["parameters"],
        "default": full["default"],
        "tools": full["tools"],
    }


def known_kinds() -> list[str]:
    """The kinds of the primitives, in palette order."""
    return [m.kind for m in NODE_MANIFESTS]
