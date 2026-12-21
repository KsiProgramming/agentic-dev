"""The parameters of a published template (15.2): kinds, refusals, binding and the shared fixture
(`schemas/fixtures/template-parameters.json`) that the web reads too."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest

from agentic_engine.nodes import NODE_MANIFESTS
from agentic_engine.policy import PLATFORM_POLICY
from agentic_engine.spec import WorkflowSpec, validate_workflow
from agentic_engine.templates.parameters import (
    BINDABLE,
    TEMPLATE_ICONS,
    Kind,
    ParameterTarget,
    ParameterValueError,
    Refusal,
    TemplateIcon,
    TemplateParameter,
    _kind_of_schema,  # pyright: ignore[reportPrivateUsage]
    bind,
    bindable_kind,
    check_parameters,
    parameters_schema,
)
from agentic_engine.templates.parameters_cases import CASES_SPEC, template_parameter_cases
from agentic_engine.templates.workspace import workspace_template

FIXTURE = Path(__file__).resolve().parents[3] / "schemas" / "fixtures" / "template-parameters.json"
SPEC = cast(
    dict[str, object],
    WorkflowSpec.model_validate(CASES_SPEC).model_dump(
        mode="json", by_alias=True, exclude_none=True
    ),
)


def _param(key: str, *targets: tuple[str | None, str], required: bool = False) -> TemplateParameter:
    return TemplateParameter(
        key=key,
        title=key.title(),
        required=required,
        targets=[ParameterTarget(node_id=n, path=p) for n, p in targets],
    )


def _kind(node_id: str | None, path: str) -> Kind | Refusal:
    return bindable_kind(SPEC, ParameterTarget(node_id=node_id, path=path))


def test_the_fixture_is_not_stale() -> None:
    on_disk = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert on_disk == template_parameter_cases(), (
        "run `uv run python scripts/export_workflow_schema.py`"
    )


def test_icons_are_the_literal() -> None:
    from typing import get_args

    assert get_args(TemplateIcon.__value__) == TEMPLATE_ICONS


@pytest.mark.parametrize(
    ("node_id", "path", "kind"),
    [
        ("writer", "instructions", "long_text"),
        ("writer", "role", "text"),
        ("lint", "args.path", "text"),
        ("lint", "args.ecosystems", "text_list"),
        ("lint", "args.limit", "integer"),
        ("lint", "args.strict", "boolean"),
        ("fix", "max_iterations", "integer"),
        (None, "description", "long_text"),
    ],
)
def test_the_kind_comes_from_the_manifest_else_the_current_value(
    node_id: str | None, path: str, kind: str
) -> None:
    found = _kind(node_id, path)
    assert isinstance(found, Kind)
    assert found.kind == kind


def test_an_integer_keeps_the_manifest_bounds() -> None:
    found = _kind("fix", "max_iterations")
    assert isinstance(found, Kind)
    assert (found.minimum, found.maximum) == (1, 1000)


@pytest.mark.parametrize(
    ("node_id", "path"),
    [
        ("writer", "tools"),
        ("writer", "provider"),
        ("writer", "paths"),
        ("writer", "id"),
        ("writer", "type"),
        ("writer", "start_from"),
        ("lint", "tool"),
        ("fix", "until"),
        ("fix", "body"),
        ("approve", "title"),
        ("approve", "prompt"),
        ("open_pr", "args.body"),
        (None, "provider"),
        (None, "budget_usd"),
        (None, "breakers"),
    ],
)
def test_what_changes_what_a_run_may_do_is_refused(node_id: str | None, path: str) -> None:
    found = _kind(node_id, path)
    assert isinstance(found, Refusal)
    assert found.code == "parameter_path_not_allowed"


def test_every_manifest_field_outside_the_list_is_refused() -> None:
    """The list is an allow list: a field a new manifest adds is refused until it is added."""
    for manifest in NODE_MANIFESTS:
        allowed = {p.split(".")[0].split("[")[0] for p in BINDABLE.get(manifest.kind, ())}
        for field in manifest.parameters.get("properties", {}):
            if field in allowed:
                continue
            doc = {**CASES_SPEC, "root": {**CASES_SPEC["root"]}}
            found = bindable_kind(
                {"root": {"type": manifest.kind, "id": "n", field: "x"}},
                ParameterTarget(node_id="n", path=field),
            )
            assert isinstance(found, Refusal), (manifest.kind, field, doc)


def test_unknown_node_and_bad_paths_have_their_own_codes() -> None:
    assert getattr(_kind("nope", "role"), "code", None) == "parameter_unknown_node"
    assert getattr(_kind("writer", "a b"), "code", None) == "parameter_invalid_path"
    assert getattr(_kind("lint", "args.nothing"), "code", None) == "parameter_invalid_path"
    # A field the list does not name is refused, never guessed at.
    assert getattr(_kind("writer", "no_such_field"), "code", None) == "parameter_path_not_allowed"


def test_schema_fragments_map_to_the_kinds_the_run_sheet_draws() -> None:
    assert _kind_of_schema({"type": "string", "enum": ["a", "b"]}) == Kind(
        kind="choice", options=["a", "b"]
    )
    assert _kind_of_schema({"type": "array", "items": {"type": "string", "enum": ["a"]}}) == Kind(
        kind="choice_list", options=["a"]
    )
    assert _kind_of_schema({"type": "object"}) is None
    assert _kind_of_schema({"type": "array", "items": {"type": "integer"}}) is None


def test_several_targets_of_one_kind_are_allowed_and_the_limits_are_the_tighter() -> None:
    p = _param("folder", ("lint", "args.path"), ("fixer", "role"))
    assert check_parameters(SPEC, [p]) == []
    schema = parameters_schema(SPEC, [p])
    assert schema["properties"]["folder"]["minLength"] == 1
    assert schema["properties"]["folder"]["default"] == "src"


def test_targets_of_different_kinds_are_refused() -> None:
    issues = check_parameters(
        SPEC, [_param("mixed", ("writer", "instructions"), ("fix", "max_iterations"))]
    )
    assert [(i.index, i.field, i.code) for i in issues] == [
        (0, "targets[1]", "parameter_kinds_differ")
    ]


def test_the_same_path_twice_and_a_repeated_key_are_refused() -> None:
    twice = check_parameters(
        SPEC, [_param("a", ("writer", "role")), _param("b", ("writer", "role"))]
    )
    assert [i.code for i in twice] == ["parameter_target_twice"]
    dup = check_parameters(SPEC, [_param("a", ("writer", "role")), _param("a", ("fixer", "role"))])
    assert [i.code for i in dup] == ["parameter_duplicate_key"]


def test_the_schema_is_what_the_run_sheet_reads() -> None:
    schema = parameters_schema(
        SPEC,
        [
            _param("focus", ("writer", "instructions"), required=True),
            _param("rounds", ("fix", "max_iterations")),
        ],
    )
    assert schema["required"] == ["focus"]
    focus = schema["properties"]["focus"]
    assert focus["type"] == "string"
    assert focus["default"] == "Document the folder."
    assert focus["maxLength"] > 200  # the form draws a textarea
    rounds = schema["properties"]["rounds"]
    assert (rounds["minimum"], rounds["maximum"], rounds["default"]) == (1, 1000, 3)


def _steps(doc: dict[str, object]) -> list[dict[str, Any]]:
    return cast(list[dict[str, Any]], cast(dict[str, Any], doc["root"])["steps"])


def test_binding_sets_every_target_and_changes_nothing_else() -> None:
    params = [
        _param("folder", ("lint", "args.path"), ("fixer", "role")),
        _param("focus", ("writer", "instructions")),
    ]
    bound = bind(SPEC, params, {"folder": "docs", "focus": "Document the API."})
    WorkflowSpec.model_validate(bound)  # still a spec
    steps = _steps(bound)
    assert steps[0]["args"]["path"] == "docs"
    assert steps[1]["instructions"] == "Document the API."
    assert steps[2]["body"]["role"] == "docs"
    assert steps[3] == _steps(SPEC)[3]
    # The input is not changed.
    assert _steps(SPEC)[0]["args"]["path"] == "src"


def test_a_value_the_target_holds_makes_no_op_and_no_value_keeps_the_default() -> None:
    params = [_param("folder", ("lint", "args.path"))]
    assert bind(SPEC, params, {"folder": "src"}) == SPEC
    assert bind(SPEC, params, {}) == SPEC


@pytest.mark.parametrize(
    ("values", "key"),
    [
        ({"rounds": 0}, "rounds"),
        ({"rounds": 2000}, "rounds"),
        ({"rounds": 6}, "rounds"),  # the loop's own limit, which `setParam` enforces
        ({"rounds": "two"}, "rounds"),
        ({"rounds": True}, "rounds"),
        ({"other": 1}, "other"),
    ],
)
def test_a_value_that_does_not_fit_names_its_parameter(values: dict[str, Any], key: str) -> None:
    with pytest.raises(ParameterValueError) as e:
        bind(SPEC, [_param("rounds", ("fix", "max_iterations"))], values)
    assert e.value.key == key


def test_a_required_parameter_needs_a_value() -> None:
    with pytest.raises(ParameterValueError) as e:
        bind(SPEC, [_param("folder", ("lint", "args.path"), required=True)], {})
    assert e.value.key == "folder"


def test_text_must_fit_one_line_and_its_limit() -> None:
    p = [_param("who", ("writer", "role"))]
    with pytest.raises(ParameterValueError):
        bind(SPEC, p, {"who": "a\nb"})
    with pytest.raises(ParameterValueError):
        bind(SPEC, p, {"who": "x" * 201})


def test_bind_is_not_a_way_around_validation() -> None:
    """A bound value that leaves the spec invalid is reported by `validate_workflow`, as for any
    run: under a budget, a model with no price cannot run."""
    bound = bind(SPEC, [_param("model", ("writer", "model"))], {"model": "no-such-model"})
    budgeted = PLATFORM_POLICY.model_copy(update={"budget_usd": Decimal("1")})
    issues = validate_workflow(
        bound, policy=budgeted, priced=lambda m: m == "default", default_model="default"
    )
    assert ("budget_unpriced_model", "writer") in {(i.code, i.node_id) for i in issues}


def test_a_published_template_builds_the_bound_spec() -> None:
    spec = WorkflowSpec.model_validate(SPEC)
    template = workspace_template(
        "docs-flow", spec, [_param("folder", ("lint", "args.path"))], name="Docs", description="d"
    )
    assert template.name == "Docs"
    assert template.parameters_schema()["properties"]["folder"]["default"] == "src"
    built = template.build_spec({"folder": "docs"})
    dumped = built.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert _steps(dumped)[0]["args"]["path"] == "docs"
    # A promoted template still takes nothing.
    assert workspace_template("docs-flow", spec).parameters_schema()["properties"] == {}
