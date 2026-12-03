"""Finding the template that fits a goal (9.6): the ranking is lexical and deterministic."""

import pytest

from agentic_engine.templates import TEMPLATES, get_template
from agentic_engine.templates.search import rank_templates, stem, template_outline, tokens

ALL = ("claude", "github", "jira")


def ids(query: str, **kwargs: object) -> list[str]:
    return [r.template.id for r in rank_templates(query, connections=ALL, **kwargs)]  # type: ignore[arg-type]


def test_words_are_lowercased_stemmed_and_stop_words_dropped() -> None:
    assert tokens("Please DOCUMENT the modules of this repo") == ["document", "modul", "repo"]
    assert stem("documentation") == stem("documents") == stem("documenting") == "document"
    assert stem("fix") == "fix"  # too short to cut


def test_document_this_repo_ranks_generate_docs_first() -> None:
    ranked = rank_templates("document this repo", connections=ALL)

    assert ranked[0].template.id == "generate-docs"
    assert "document" in ranked[0].matched


def test_audit_security_ranks_audit_codebase_first() -> None:
    assert ids("audit security")[0] == "audit-codebase"
    assert ids("find vulnerabilities in our dependencies")[0] == "audit-codebase"


def test_the_intent_lifts_a_template_the_words_do_not_name() -> None:
    assert ids("tell me about the thing", intent="document")[0] == "generate-docs"
    assert ids("tell me about the thing", intent="audit")[0] == "audit-codebase"


def test_a_jira_goal_without_jira_lists_what_is_missing_and_prefers_the_file_template() -> None:
    ranked = rank_templates("implement the Jira issue", connections=("claude", "github"))
    order = [r.template.id for r in ranked]
    sdd = next(r for r in ranked if r.template.id == "sdd")

    assert sdd.missing_connections == ("jira",)
    assert order.index("sdd-spec-file") < order.index("sdd")


def test_with_a_jira_connection_the_jira_template_comes_first() -> None:
    assert ids("implement the Jira issue", intent="implement")[0] == "sdd"


def test_a_template_that_has_worked_here_ranks_above_one_that_has_not() -> None:
    plain = ids("build a feature")
    boosted = ids("build a feature", successes={plain[-1]: 4})

    assert boosted.index(plain[-1]) < plain.index(plain[-1])


def test_the_order_is_deterministic_and_ties_keep_the_templates_order() -> None:
    nothing = [r.template.id for r in rank_templates("zzz", connections=ALL)]

    assert nothing == [t.id for t in TEMPLATES]
    assert ids("document this repo") == ids("document this repo")


def test_every_template_has_an_intent_and_keywords() -> None:
    assert all(t.intents and t.keywords for t in TEMPLATES)


def test_the_outline_lists_each_node_in_run_order_with_its_depth_and_role() -> None:
    template = get_template("generate-docs")
    assert template is not None

    outline = template_outline(template)

    assert outline[0].depth == 0
    assert any(n.kind == "agent" and n.role for n in outline)
    assert any(n.kind == "gate" for n in outline)
    assert len({n.id for n in outline}) == len(outline)
    assert all(len(n.role or "") <= 120 for n in outline)


def test_the_outline_refuses_parameters_the_template_does_not_take() -> None:
    from pydantic import ValidationError

    template = get_template("generate-docs")
    assert template is not None

    with pytest.raises(ValidationError):
        template_outline(template, {"no_such_option": 1})


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_every_template_has_an_outline(template: object) -> None:
    assert template_outline(template)  # type: ignore[arg-type]
