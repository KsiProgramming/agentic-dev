"""Tool manifests (13.9): what each platform tool may expose, the "legs" of the lethal trifecta.

An agent is an exfiltration risk when one flow gives it three things: it reads **private data**,
it reads **untrusted input** that can carry instructions (repo, Jira and web content are data,
principle 5), and its output can be **sent out** of the run. Every tool declares which legs it
has, here, and `trifecta_issues` (`agentic_engine.spec`) reads them. A new platform tool needs a
manifest: a test fails when one is missing.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, JsonValue

_EGRESS_EXEMPT = (
    "package registries on an allowlist, through the egress proxy; arguments fixed by the workflow"
)


class ToolManifest(BaseModel):
    """One platform tool and its legs of the lethal trifecta."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(description="The tool's name, e.g. `jira.getIssue`.")
    description: str = Field(description="One sentence on what the tool does.")
    reads_private: bool = Field(description="It reads data the workspace does not publish.")
    reads_untrusted: bool = Field(
        description="It reads content other people wrote, which may carry instructions."
    )
    sends_out: bool = Field(description="It can send data out of the run.")
    exempt: str | None = Field(
        default=None,
        description="Why its outward route does not count for the check; only with `sends_out`.",
    )


def _read(name: str, description: str, *, untrusted: bool = True) -> ToolManifest:
    return ToolManifest(
        name=name,
        description=description,
        reads_private=True,
        reads_untrusted=untrusted,
        sends_out=False,
    )


def _inert(name: str, description: str) -> ToolManifest:
    return ToolManifest(
        name=name,
        description=description,
        reads_private=False,
        reads_untrusted=False,
        sends_out=False,
    )


def _out(name: str, description: str, exempt: str | None = None) -> ToolManifest:
    return ToolManifest(
        name=name,
        description=description,
        reads_private=exempt is not None,
        reads_untrusted=exempt is not None,
        sends_out=True,
        exempt=exempt,
    )


_MANIFESTS: tuple[ToolManifest, ...] = (
    _read("repo.list_files", "Lists the files of the run's repo."),
    _read("repo.read_file", "Reads a file of the run's repo."),
    _read("repo.search", "Searches the run's repo."),
    _read("repo.list_modules", "Lists the modules of the run's repo."),
    _read("repo.profile", "Describes the run's repo: its stack, modules and checks."),
    _read("repo.diff", "Shows a branch's change against its base."),
    _read("scan.lint", "Lints the run's repo."),
    _read("scan.secrets", "Scans the run's repo for secrets."),
    _read("scan.dependencies", "Scans the run's repo's dependencies."),
    _read("jira.getIssue", "Reads a Jira issue."),
    _read("jira.search", "Searches Jira issues."),
    _read(
        "jira.listTransitions",
        "Lists the transitions an issue may take.",
        untrusted=False,
    ),
    _inert("artifacts.list", "Lists the run's artifacts."),
    _inert("artifacts.read", "Reads a run artifact."),
    _inert("repo.write_file", "Writes a file on the node's own branch in the sandbox."),
    _inert("repo.commit", "Commits the node's own branch in the sandbox."),
    _inert("repo.commitArtifacts", "Commits run artifacts onto an earlier writer's branch."),
    _out("github.openPR", "Pushes a branch and opens a pull request."),
    _out("github.createRepo", "Creates the run's repo on GitHub."),
    _out("jira.comment", "Posts a comment on a Jira issue."),
    _out("jira.transition", "Moves a Jira issue to another status."),
    _out("build.restore", "Restores the repo's packages through a registry proxy.", _EGRESS_EXEMPT),
    _out("build.test", "Runs the repo's tests with no network.", _EGRESS_EXEMPT),
    _out(
        "build.smoke",
        "Runs a script of a writer's tree after the restore, with no network.",
        _EGRESS_EXEMPT,
    ),
)

_ARCHITECT_MANIFESTS: tuple[ToolManifest, ...] = (
    _inert("architect.list_primitives", "Lists the primitives a workflow is built from."),
    _read(
        "architect.list_custom_nodes",
        "Lists the workspace's composites, which a workflow calls as a node.",
        untrusted=False,
    ),
    _read(
        "architect.get_repo_profile",
        "Reads the stored profile of a repo of the workspace.",
    ),
    _read(
        "architect.list_skills",
        "Lists the workspace's published skills at their latest published version (15.3).",
        untrusted=False,
    ),
    _read(
        "architect.list_tools",
        "Lists the workspace's published user tools at their latest published version (15.4).",
        untrusted=False,
    ),
    _inert("architect.validate", "Checks a workflow, or graph ops on one, without storing it."),
    _read(
        "architect.search_templates",
        "Finds the templates closest to a goal: the platform's own and the workspace's stored "
        "workflows its runs and ratings promoted (9.6, 9.9). The workspace's are private to it.",
        untrusted=False,
    ),
    _read(
        "architect.search_runs",
        "Lists the workspace's finished runs and what they cost; their inputs are people's text.",
    ),
    _inert("architect.estimate", "Estimates the cost and active time of a workflow (9.6)."),
    _inert(
        "architect.propose_ops",
        "Hands in the draft as graph ops, checked by the platform's validator (9.3).",
    ),
)

ARCHITECT_MANIFESTS: Mapping[str, ToolManifest] = {m.name: m for m in _ARCHITECT_MANIFESTS}
"""The Architect's tools (9.2), each with its legs. They are not workflow tools: a workflow agent
never introspects or validates workflows, so they are in neither `TOOL_MANIFESTS` nor
`PLATFORM_TOOLS`, and a spec that grants one has an `unknown_tool` issue."""

ARCHITECT_TOOLS = frozenset(ARCHITECT_MANIFESTS)
"""The names of the `architect` server's tools (checked in tests)."""

_RUN_RECORD_MANIFESTS: tuple[ToolManifest, ...] = (
    _read("run.list_steps", "Lists the steps of the run being asked about."),
    _read("run.list_turns", "Lists a step's turns: what the agent did between its answers."),
    _read("run.read_turn", "Reads one turn's reasoning, tool calls and results."),
    _read("run.read_output", "Reads what a step ended with: its last answer and artifacts."),
    _read("run.read_diff", "Reads what a writer's branch changed, from the saved changes."),
    _read("run.file_history", "Lists the turns that wrote a path."),
    _read("run.search_events", "Searches the run's events for a text."),
)

RUN_RECORD_MANIFESTS: Mapping[str, ToolManifest] = {m.name: m for m in _RUN_RECORD_MANIFESTS}
"""The `run` server's tools (14.4), with which a person's question about one run is answered
from its record. Every tool is private and untrusted (the record holds repo, Jira and model
content) and none sends anything out. Like the Architect's, they are not workflow tools: no
workflow agent may read a run's record, so they are in neither `TOOL_MANIFESTS` nor
`PLATFORM_TOOLS`, and a spec that grants one has an `unknown_tool` issue."""

RUN_RECORD_TOOLS = frozenset(RUN_RECORD_MANIFESTS)
"""The names of the `run` server's tools (checked in tests)."""

_DEFINITION_MANIFESTS: tuple[ToolManifest, ...] = (
    _inert(
        "definitions.submit",
        "Hands in a tool, skill or template drafted from a Markdown file, checked by the "
        "platform (15.5).",
    ),
)

DEFINITION_MANIFESTS: Mapping[str, ToolManifest] = {m.name: m for m in _DEFINITION_MANIFESTS}
"""The one tool of the agent that drafts a definition from a file (15.5). Not a workflow tool: it
is in neither `TOOL_MANIFESTS` nor `PLATFORM_TOOLS`, and a spec that grants it has an
`unknown_tool` issue."""

DEFINITION_TOOLS = frozenset(DEFINITION_MANIFESTS)
"""The names of the `definitions` server's tools (checked in tests)."""

_SKILL_MANIFESTS: tuple[ToolManifest, ...] = (
    _read(
        "skills.load",
        "Loads one of the skills the step is pinned to: its body and file list.",
        untrusted=False,
    ),
    _read("skills.read_file", "Reads a file of a skill the step is pinned to.", untrusted=False),
)

SKILL_MANIFESTS: Mapping[str, ToolManifest] = {m.name: m for m in _SKILL_MANIFESTS}
"""The tools an agent with skills is given (15.3), with the private leg only: a skill is workspace
content a person on the team wrote and published, not untrusted input, and neither tool sends
anything out. They are not workflow tools: the engine adds them to a node that has skills, so they
are in neither `TOOL_MANIFESTS` nor `PLATFORM_TOOLS` and a spec that grants one has an
`unknown_tool` issue. `legs` counts them for a node with skills."""

SKILL_TOOLS = frozenset(SKILL_MANIFESTS)
"""The names of the skill tools (checked in tests)."""

RESOURCE_MANIFESTS: Mapping[str, ToolManifest] = {
    m.name: m
    for m in (
        _read(
            "resources.read",
            "Reads one of the MCP resources the step is granted.",
            untrusted=True,
        ),
    )
}
"""The tool an agent with resource grants is given (15.9), with the private and untrusted legs: a
server's content changes without us, so a declared "not private" would be a promise about nothing.
Not a workflow tool: the engine adds it to a node with grants, so it is in neither `TOOL_MANIFESTS`
nor `PLATFORM_TOOLS` and a spec that grants it has an `unknown_tool` issue."""

RESOURCE_TOOLS = frozenset(RESOURCE_MANIFESTS)

TOOL_MANIFESTS: Mapping[str, ToolManifest] = {m.name: m for m in _MANIFESTS}
"""One manifest per `PLATFORM_TOOL` (checked in tests)."""

ENGINE_MANIFESTS: Mapping[str, ToolManifest] = {
    m.name: m
    for m in (
        _out(
            "github.pushRunRecord",
            "Pushes the run's record to the repo's agentic/runs/v1 branch (14.5).",
        ),
    )
}
"""The tools only the engine calls, in steps it adds itself (`RECORD_TOOLS`, 14.5): an outward
write, after a gate, never granted to an agent and never named by a spec, so not a
`PLATFORM_TOOL`."""


def tool_manifest(name: str) -> ToolManifest | None:
    """The manifest of tool `name`, or `None` for a tool that has none."""
    return TOOL_MANIFESTS.get(name) or ENGINE_MANIFESTS.get(name)


@dataclass(frozen=True)
class Legs:
    """The tools behind each leg, as `(tool, where)`: the union over a set of tools."""

    private: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    untrusted: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    sends_out: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])


@dataclass(frozen=True)
class CustomEntry:
    """One pinned user tool (15.4) as a check needs it: its declared legs (`manifest`), whether it
    `writes`, its `input_schema` and whether it may be pinned (`attachable`: it is published, or
    its tool was never published, as a composite's drafts are, 6.6)."""

    manifest: ToolManifest
    writes: bool
    input_schema: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    attachable: bool = True


type CustomCatalogue = Mapping[tuple[str, int], CustomEntry]
"""The stored user tool versions a check may use, by `(tool id, version)`."""

type CustomPins = Mapping[str, CustomEntry]
"""The user tools a workflow pins, by their `custom.<id>` name: what the checks read."""


def custom_manifest(
    name: str, description: str, reads_private: bool, reads_untrusted: bool, sends_out: bool
) -> ToolManifest:
    """The manifest of a user tool, from the legs its author declared."""
    return ToolManifest(
        name=name,
        description=description[:200] or name,
        reads_private=reads_private,
        reads_untrusted=reads_untrusted,
        sends_out=sends_out,
    )


def legs(tools: Collection[str], where: str = "", custom: CustomPins | None = None) -> Legs:
    """The legs `tools` hold, each tool listed with `where` it is called. An exempt outward tool
    adds no `sends_out` leg. `custom` holds the user tools the workflow pins (15.4): their legs
    are the ones their authors declared."""
    found = Legs()
    for name in sorted(tools):
        pinned = custom.get(name) if custom else None
        manifest = (
            pinned.manifest
            if pinned is not None
            else TOOL_MANIFESTS.get(name)
            or SKILL_MANIFESTS.get(name)
            or RESOURCE_MANIFESTS.get(name)
        )
        if manifest is None:
            continue
        if manifest.reads_private:
            found.private.append((name, where))
        if manifest.reads_untrusted:
            found.untrusted.append((name, where))
        if manifest.sends_out and manifest.exempt is None:
            found.sends_out.append((name, where))
    return found
