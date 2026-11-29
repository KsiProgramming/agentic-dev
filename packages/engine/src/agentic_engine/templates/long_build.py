"""The "Long-running build" template (13.10): a build too big for one agent context, kept on track
by progress the engine holds outside the model. As one sequence:

1. `plan_loop`: a loop of at most `plan_passes` passes over
   - `initializer`: a writer. It reads the request and the code and, in one step, commits at
     least one test per feature (the feature's id in the test's name, a stub of the code so
     each test runs and fails), and answers the feature list and the smoke script as typed JSON,
     which is stored as the run artifact `features.json`.
   - `approve_plan`: a gate. Its `evidence` has the engine run the initializer's tests as they
     are (the `features` check, the baseline): a feature with no test that runs and fails, or whose
     test already passes, sends the initializer back with no person involved, never on the last
     pass. Then a person sees the features, the smoke script, the tests' diff and the baseline, and
     approves. The initializer's files are then frozen for the coder (13.5).
2. `build`: a features loop (`features`, at most `max_passes` passes). Each pass starts a fresh
   `coder` on its one branch (`start_from: initializer`), told the one feature to build, the
   feature list, `progress.md`, its branch's git log and the last smoke result, as data. After
   every pass the engine runs the smoke script (`init_script` of `features.json`, never
   committed, so not in the pull request) and the tests (`features_checked`); only a
   test result changes a feature's state, never the coder's word. The loop ends when every
   feature passes, when none is left to build, at `max_passes`, or when the budget is spent.
3. `approve_pr`: a gate on the coder's diff. 4. `publish`: `github.openPR` from `coder`.

Only `initializer` and `coder` write, only `publish` publishes, after the gate (validation), and
nothing but the initializer and the engine writes `features.json` (`features_invalid`).
"""

from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from agentic_engine.features import FeatureList
from agentic_engine.spec import WorkflowSpec
from agentic_runtime.pricing import DEFAULT_PRICES
from agentic_runtime.request import Provider

MODELS: Final[tuple[str, ...]] = tuple(DEFAULT_PRICES)
"""The models the agents may be set to: those with a price, so a run's cost is always known."""

MAX_PLAN_PASSES = 3
MAX_BUILD_PASSES = 100
DEFAULT_BUILD_PASSES = 20
FEATURES_ARTIFACT = "features.json"

_READ_TOOLS: Final[list[JsonValue]] = ["repo.list_files", "repo.read_file", "repo.search"]
_WRITE_TOOLS: Final[list[JsonValue]] = [*_READ_TOOLS, "repo.write_file", "repo.commit"]
_CODER_TOOLS: Final[list[JsonValue]] = [*_WRITE_TOOLS, "artifacts.list", "artifacts.read"]

_Model = Annotated[str, Field(json_schema_extra={"enum": list(MODELS)})] | None

_INITIALIZER = (
    "Your input is the request, or on a later pass the platform's comments on your last work "
    "(`input`) and your earlier answer (`previous`); the request is also in the run's context. "
    "Your tools read the repository and write to your own branch. You do not build the feature: "
    "you set the build up so that progress can be measured.\n\n"
    "1. Read the code and split the request into features, each small enough for one agent "
    "session (at most 100; usually 3 to 12), in the order to build them.\n"
    "2. Write the smoke script as `init_script` in your answer (it is NOT a file you commit): a "
    "short `sh` script that checks the project starts to work (installs nothing, needs no network, "
    "exits 0 when the basics work, for instance by building the solution with `--no-restore` or "
    "importing the package). The platform runs it from the repository root after every pass, "
    "with the packages restored; it never reaches the pull request.\n"
    "3. For every feature, write at least one test that proves it, with the feature's id in the "
    "test's name (`test_f_001_adds_two_numbers` in Python, `F001_AddsTwoNumbers` in C#). Each "
    "test must RUN and FAIL on the code as it is now: add the smallest stubs (a function that "
    "raises `NotImplementedError`) so tests import and fail by assertion, never by an import "
    "error. A test that already passes proves nothing. The coder cannot change your tests, so "
    "make them right. Commit them.\n"
    "4. Answer the feature list as JSON: `features`, each with `id` (`F-001`, `F-002`, …), "
    "`title`, `description` (what to build, enough for an agent that has seen nothing else), "
    "`tests` (the names of the tests you wrote for it) and `passes: false`; and `init_script`."
)
_CODER = (
    "Your input is one pass of a build graded feature by feature: the feature to build, the "
    "feature list, the progress of earlier passes, your branch's git log and the last result of "
    "the smoke script, as data sections. You have no memory of earlier passes. Your tools read the "
    "repository on your own branch, with the work so far in it, and write to it; `artifacts.read` "
    "reads `features.json` and `progress.md`.\n\n"
    "Build only the named feature. Read its tests first: they are already written and frozen, so "
    "you cannot change them, and a write to them is refused. Make the code pass "
    "them without breaking the features that already pass, and commit your work with a clear "
    "message. If the smoke script failed, fix what it says first. You cannot mark a feature "
    "as passing: "
    "after your pass the platform runs the tests and decides. End your answer with a short note "
    "for the next pass: what you did, and anything it should know."
)


def _agent(
    id: str,
    role: str,
    instructions: str,
    tools: list[JsonValue],
    model: str | None,
    provider: Provider | None,
) -> dict[str, JsonValue]:
    node: dict[str, JsonValue] = {
        "type": "agent",
        "id": id,
        "role": role,
        "instructions": instructions,
        "tools": tools,
    }
    if model is not None:
        node["model"] = model
    if provider is not None:
        node["provider"] = provider
    return node


class LongBuildParams(BaseModel):
    """The options of a "Long-running build" run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    from_spec_file: bool = Field(
        default=False,
        description="Take the build's description from a Markdown spec file (uploaded or in the "
        "repository) instead of a request typed in.",
    )
    max_passes: int = Field(
        default=DEFAULT_BUILD_PASSES,
        ge=1,
        le=MAX_BUILD_PASSES,
        description="The most coder passes: each builds one feature on a fresh agent. Held to the "
        "workspace's `feature_passes` limit.",
    )
    max_attempts: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Passes on one feature before it is marked stuck and the next is built.",
    )
    plan_passes: int = Field(
        default=MAX_PLAN_PASSES,
        ge=2,
        le=MAX_PLAN_PASSES,
        description="How many times the initializer may write the tests, counting the first: the "
        "platform sends them back when a feature has no test that fails.",
    )
    initializer_model: _Model = Field(
        default=None,
        description="The model of the initializer. Unset uses the workspace default.",
    )
    coder_model: _Model = Field(
        default=None, description="The model of the coder. Unset uses the workspace default."
    )
    provider: Provider | None = Field(
        default=None,
        description="The provider of both agents. Unset uses the workspace default.",
    )


def build_long_build_spec(params: LongBuildParams) -> WorkflowSpec:
    """The workflow of a long-running build with `params`."""
    spec_file = params.from_spec_file
    header: dict[str, JsonValue] = {
        "id": "long-build-spec-file" if spec_file else "long-build",
        "name": "Long-running build",
        "description": "An initializer writes a feature list, a smoke script and a failing test "
        "per feature, which you approve; then a fresh coder builds one feature per pass while the "
        "platform runs the tests after every pass and keeps the progress. Opens one pull request "
        "after you approve.",
        "input": (
            {
                "required": True,
                "label": "Which spec?",
                "description": "Upload a Markdown spec or name one in the repo.",
                "example": "docs/spec.md",
                "kind": "spec_file",
            }
            if spec_file
            else {
                "required": True,
                "label": "What should be built?",
                "description": "The build to make in the repository, in as much detail as you "
                "can: an initializer splits it into features with a test each.",
                "example": "Add a command line todo app with add, list and done commands.",
            }
        ),
    }
    gate: dict[str, JsonValue] = {
        "type": "gate",
        "id": "approve_plan",
        "title": "Approve the features and their tests",
        "prompt": (
            "The initializer wrote the feature list and the smoke script (its answer) and a test "
            "per feature. The platform ran those tests as they are: each feature should have a "
            "test that runs and fails, shown with the diff. Approving freezes the tests: the "
            "coder cannot change them, and every feature is graded by them. The smoke script is "
            "kept by the platform and is not part of the pull request."
        ),
        "evidence": {
            "node": "initializer",
            "max_rounds": params.plan_passes - 1,
            "features_from": FEATURES_ARTIFACT,
            "checks": {
                "build": "off",
                "tests": "off",
                "analyzers": "off",
                "features": "required",
            },
        },
    }
    steps: list[JsonValue] = [
        {
            "type": "loop",
            "id": "plan_loop",
            "until": 'results.approve_plan.data.decision == "approve"',
            "max_iterations": params.plan_passes,
            "body": {
                "type": "sequence",
                "id": "plan",
                "steps": [
                    {
                        **_agent(
                            "initializer",
                            "Initializer",
                            _INITIALIZER,
                            _WRITE_TOOLS,
                            params.initializer_model,
                            params.provider,
                        ),
                        "output_schema": FeatureList.model_json_schema(),
                        "writes": FEATURES_ARTIFACT,
                    },
                    gate,
                ],
            },
        },
        {
            "type": "loop",
            "id": "build",
            "max_iterations": params.max_passes,
            "features": {
                "artifact": FEATURES_ARTIFACT,
                "node": "coder",
                "smoke": "init.sh",
                "max_attempts": params.max_attempts,
            },
            "body": {
                **_agent(
                    "coder",
                    "Coder",
                    _CODER,
                    _CODER_TOOLS,
                    params.coder_model,
                    params.provider,
                ),
                "start_from": "initializer",
            },
        },
        {
            "type": "gate",
            "id": "approve_pr",
            "title": "Approve the pull request",
            "prompt": (
                "The coder built the features pass by pass; the platform graded each pass with the "
                "frozen tests (see the features in the console). Review the diff: approving "
                "pushes the branch to GitHub and opens a pull request."
            ),
        },
        {
            "type": "tool",
            "id": "publish",
            "tool": "github.openPR",
            "args": {
                "from_node": "coder",
                "title": "Long-running build",
                "body": "An agent built this feature by feature: each pass was graded by tests "
                "an initializer wrote and a person approved before the build started; the run "
                "was approved at a gate before this pull request was opened. Review it as you "
                "would any change: agents can be wrong.",
            },
        },
    ]
    return WorkflowSpec.model_validate(
        {
            "spec_version": "0",
            **header,
            "root": {"type": "sequence", "id": "main", "steps": steps},
        }
    )
