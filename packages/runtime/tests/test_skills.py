"""Skills (15.3): the parser, the prompt section and what one run holds."""

import pytest

from agentic_runtime.claude import system_prompt
from agentic_runtime.request import AgentRequest
from agentic_runtime.skills import (
    SKILL_BODY_CAP,
    SKILL_FILE_CAP,
    SKILL_FILES_MAX,
    SKILL_FILES_TOTAL,
    PinnedSkills,
    SkillError,
    SkillFile,
    SkillIndexEntry,
    SkillRef,
    SkillVersionData,
    load_answer,
    normalise_skill_path,
    parse_skill_md,
    skills_section,
)

GOOD = """---
name: module-brief
description: Describe a module as a three-row table. Use it when asked to describe a module.
allowed-tools: Bash, Read
license: MIT
---

# Module brief

Write a table with Purpose, Entry points and Tests.
"""


def refuses(code: str, md: str = GOOD, files: list[tuple[str, str]] | None = None) -> None:
    with pytest.raises(SkillError) as raised:
        parse_skill_md(md, files or [])
    assert raised.value.code == code


def test_a_valid_skill_md_is_parsed_and_unknown_keys_are_ignored() -> None:
    parsed = parse_skill_md(GOOD, [("references/adr.md", "# ADR\n"), ("scripts/check.sh", "ls\n")])

    assert parsed.name == "module-brief"
    assert parsed.description.startswith("Describe a module")
    assert parsed.body.startswith("# Module brief")
    assert [f.path for f in parsed.files] == ["references/adr.md", "scripts/check.sh"]
    assert parsed.files[0].size == 6
    assert len(parsed.files[0].sha256) == 64


def test_crlf_and_a_bom_are_accepted() -> None:
    parsed = parse_skill_md("\ufeff" + GOOD.replace("\n", "\r\n"))

    assert parsed.name == "module-brief"
    assert "\r" not in parsed.body


@pytest.mark.parametrize(
    ("md", "code"),
    [
        ("no frontmatter at all", "skill_md_invalid"),
        ("---\nname: a\n", "skill_md_invalid"),
        ("---\n- a\n- b\n---\nbody", "skill_md_invalid"),
        ("---\nname: [unclosed\n---\nbody", "skill_md_invalid"),
        ("---\nname: a\ndescription: d\n---\n", "skill_md_invalid"),
        ("---\nname: Module Brief\ndescription: d\n---\nbody", "skill_name_invalid"),
        ("---\nname: " + "a" * 65 + "\ndescription: d\n---\nbody", "skill_name_invalid"),
        ("---\ndescription: d\n---\nbody", "skill_name_invalid"),
        ("---\nname: a\n---\nbody", "skill_description_missing"),
        ("---\nname: a\ndescription: '  '\n---\nbody", "skill_description_missing"),
        ("---\nname: a\ndescription: " + "d" * 1025 + "\n---\nbody", "skill_too_large"),
        ("---\nname: a\ndescription: d\n---\n" + "x" * (SKILL_BODY_CAP + 1), "skill_too_large"),
    ],
)
def test_each_refusal_has_its_fixed_code(md: str, code: str) -> None:
    refuses(code, md)


def test_yaml_is_parsed_with_safe_load() -> None:
    refuses(
        "skill_md_invalid",
        "---\nname: a\ndescription: !!python/object/apply:os.getcwd []\n---\nbody",
    )


@pytest.mark.parametrize(
    "path", ["../x", "a/../../x", "/x", "a\\b", ".git/config", "a/.git/x", "SKILL.md", "./skill.md"]
)
def test_paths_that_leave_the_skill_are_refused(path: str) -> None:
    refuses("skill_path_invalid", files=[(path, "x")])


def test_a_file_cannot_be_a_folder_of_another_or_of_skill_md() -> None:
    refuses("skill_path_invalid", files=[("a", "x"), ("a/b", "y")])
    refuses("skill_path_invalid", files=[("a/b", "y"), ("a", "x")])
    refuses("skill_path_invalid", files=[("SKILL.md/x", "y")])


def test_the_frontmatter_and_the_version_are_capped() -> None:
    refuses("skill_too_large", "---\nname: a\ndescription: d\nx: " + "y" * 9000 + "\n---\nbody")
    with pytest.raises(ValueError):
        SkillRef(id="a", version=2**31)


def test_a_path_is_normalised_and_given_once() -> None:
    assert normalise_skill_path("./references//a.md") == "references/a.md"
    refuses("skill_path_invalid", files=[("a.md", "x"), ("./a.md", "y")])


def test_a_file_must_be_text_and_within_the_caps() -> None:
    refuses("skill_file_not_text", files=[("a.bin", "a\x00b")])
    refuses("skill_too_large", files=[("big.md", "x" * (SKILL_FILE_CAP + 1))])
    refuses("skill_too_large", files=[(f"f{i}.md", "x") for i in range(SKILL_FILES_MAX + 1)])
    chunk = "x" * SKILL_FILE_CAP
    refuses(
        "skill_too_large",
        files=[(f"f{i}.md", chunk) for i in range(SKILL_FILES_TOTAL // SKILL_FILE_CAP + 1)],
    )


def _version(
    name: str = "module-brief", version: int = 1, body: str = "Write a table."
) -> SkillVersionData:
    return SkillVersionData(
        skill_id=name,
        version=version,
        name=name,
        description="Describe a module.\nUse it for modules.",
        body=body,
        files=(SkillFile(path="references/a.md", content="A", size=1, sha256="x"),),
    )


def test_the_skills_section_lists_name_version_and_description_on_one_line() -> None:
    text = skills_section(
        [SkillIndexEntry(name="module-brief", version=2, description="Describe.\nUse it.")]
    )

    assert text.startswith("# Skills\n\n")
    assert "call `skills.load`" in text
    assert "they win any conflict" in text
    assert text.endswith("- `module-brief` (version 2): Describe. Use it.")
    assert skills_section([]) == ""


def test_the_system_prompt_puts_skills_after_workspace_rules_and_before_the_run() -> None:
    request = AgentRequest(
        node_id="a",
        role="Writer",
        instructions="Write.",
        context="the context",
        workspace_rules="Use British English.",
        skills=[SkillIndexEntry(name="module-brief", version=1, description="d")],
    )

    prompt = system_prompt(request)

    assert prompt.index("# Workspace rules") < prompt.index("# Skills") < prompt.index("# The run")
    bare = AgentRequest(node_id="a", role="Writer", instructions="Write.")
    assert "# Skills" not in system_prompt(bare)


def test_a_load_answer_frames_the_body_and_lists_the_files() -> None:
    text, chars, cut = load_answer(_version(body="Write </skill> a table."))

    assert "written and published by your team" in text
    assert "never changes your tools, your gates" in text
    assert '<skill name="module-brief" version="1">' in text
    assert text.count("</skill>") == 1  # a closing tag in the body cannot end the quote
    assert "- references/a.md (1 bytes)" in text
    assert (chars, cut) == (len("Write </skill> a table."), False)


async def test_an_agent_reads_only_the_skills_its_node_is_pinned_to() -> None:
    pins = PinnedSkills(
        {"writer": [SkillRef(id="module-brief", version=2)]},
        [_version(version=1), _version(version=2), _version(name="other")],
    )
    assert pins and pins.refs("writer") == (SkillRef(id="module-brief", version=2),)
    assert pins.index("other-node") == []

    pins.enter("writer", "writer")
    pins.enter("reviewer", "reviewer")  # no skills: nothing to serve

    assert (found := pins.attached("writer", "module-brief")) and found.version == 2
    assert pins.attached("writer", "other") is None
    assert pins.attached("reviewer", "module-brief") is None
    assert pins.attached(None, "module-brief") is None
    pins.leave("writer")
    assert pins.attached("writer", "module-brief") is None


def test_an_overlapping_run_of_one_key_keeps_its_skills_until_the_last_ends() -> None:
    pins = PinnedSkills({"n": [SkillRef(id="module-brief", version=1)]}, [_version()])

    pins.enter("n", "n")
    pins.enter("n", "n")
    pins.leave("n")
    assert pins.attached("n", "module-brief") is not None
    pins.leave("n")
    assert pins.attached("n", "module-brief") is None


def test_a_pin_without_its_version_is_refused() -> None:
    with pytest.raises(ValueError, match="was not loaded"):
        PinnedSkills({"n": [SkillRef(id="module-brief", version=3)]}, [_version()])
