"""Write the workflow spec's JSON Schema to schemas/workflow-spec.v0.json, and the scan tools'
findings report (4.4) to schemas/findings.v1.json, the build report (13.2) to
schemas/build.v1.json, the graph operations (5.1) to schemas/graph-ops.v1.json and the write plan
(13.8) to schemas/write-plan.v1.json, the run record (14.5) to schemas/run-record.v1.json,
the features list (13.10) to schemas/features.v1.json and
the repo profile (9.1) to schemas/repo-profile.v1.json and the Architect's estimate (9.6) to
schemas/estimate.v1.json, and the Architect evaluation's case and report (9.10) to
schemas/architect-eval-case.v1.json and schemas/architect-eval-report.v1.json, and the golden
cases, their report (17.1) and the judge's rubric (17.2) to schemas/golden-case.v1.json,
schemas/golden-report.v1.json and schemas/golden-rubric.v1.json,
and the history of a built-in template's recordings (17.4) to schemas/golden-history.v1.json;
the template parameter cases (15.2) to schemas/fixtures/template-parameters.json;
the tool schema cases (15.7) to schemas/fixtures/tool-schemas.json;
the node manifests (5.3) to schemas/fixtures/node-types.json, which the web's palette tests
read as `GET /node-types` answers, and the Architect's catalog answers (9.2) to
schemas/fixtures/architect/."""

import json
from pathlib import Path

from pydantic import BaseModel

from agentic_engine.adapt import classify_cases
from agentic_engine.architect_catalog import primitive_catalog, primitive_detail
from agentic_engine.architect_eval import ArchitectEvalCase, ArchitectEvalReport
from agentic_engine.estimate import Estimate
from agentic_engine.features import FeatureList
from agentic_engine.golden import GoldenCase, GoldenHistory, GoldenReport
from agentic_engine.golden.rubric import Rubric
from agentic_engine.nodes import NODE_MANIFESTS
from agentic_engine.run_record import RunRecord
from agentic_engine.spec import GraphOps, WorkflowSpec
from agentic_engine.templates.parameters_cases import template_parameter_cases
from agentic_engine.tool_schema_cases import tool_schema_cases
from agentic_runtime.findings import FindingsReport
from agentic_runtime.plans import WritePlan
from agentic_tools.build.report import BuildReport
from agentic_tools.build.tests import TestReport
from agentic_tools.repo.profile import RepoProfile

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"
SCHEMA_BASE = "https://github.com/KsiProgramming/agentic-dev/schemas"
OUTPUTS: dict[str, tuple[type[BaseModel], str]] = {
    "workflow-spec.v0.json": (WorkflowSpec, "Workflow spec v0"),
    "findings.v1.json": (FindingsReport, "Findings report v1"),
    "graph-ops.v1.json": (GraphOps, "Graph operations v1"),
    "build.v1.json": (BuildReport, "Build report v1"),
    "tests.v1.json": (TestReport, "Test report v1"),
    "write-plan.v1.json": (WritePlan, "Write plan v1"),
    "run-record.v1.json": (RunRecord, "Run record v1"),
    "features.v1.json": (FeatureList, "Features v1"),
    "repo-profile.v1.json": (RepoProfile, "Repo profile v1"),
    "estimate.v1.json": (Estimate, "Estimate v1"),
    "architect-eval-case.v1.json": (ArchitectEvalCase, "Architect evaluation case v1"),
    "architect-eval-report.v1.json": (ArchitectEvalReport, "Architect evaluation report v1"),
    "golden-case.v1.json": (GoldenCase, "Golden case v1"),
    "golden-report.v1.json": (GoldenReport, "Golden report v1"),
    "golden-rubric.v1.json": (Rubric, "Golden rubric v1"),
    "golden-history.v1.json": (GoldenHistory, "Golden history v1"),
}


def build(
    model: type[BaseModel] = WorkflowSpec, name: str = "workflow-spec.v0.json"
) -> dict[str, object]:
    schema = model.model_json_schema()
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"{SCHEMA_BASE}/{name}",
        **schema,
        "title": OUTPUTS[name][1],
    }


def node_types() -> str:
    manifests = [m.model_dump(mode="json") for m in NODE_MANIFESTS]
    return json.dumps(manifests, indent=2, ensure_ascii=False) + "\n"


def architect_fixtures() -> dict[str, str]:
    """The Architect's catalog answers (9.2), by file name: the compact catalog and one kind in
    full, which the tests of the engine and of the tools read."""

    def dump(value: object) -> str:
        return json.dumps(value, indent=2, ensure_ascii=False) + "\n"

    return {
        "primitives.json": dump(primitive_catalog()),
        "primitive-agent.json": dump(primitive_detail("agent")),
    }


def main() -> None:
    SCHEMAS.mkdir(exist_ok=True)
    for name, (model, _) in OUTPUTS.items():
        out = SCHEMAS / name
        text = json.dumps(build(model, name), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        out.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {out}")
    out = SCHEMAS / "fixtures" / "node-types.json"
    out.write_text(node_types(), encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    out = SCHEMAS / "fixtures" / "template-parameters.json"
    cases = json.dumps(template_parameter_cases(), indent=2, ensure_ascii=False) + "\n"
    out.write_text(cases, encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    out = SCHEMAS / "fixtures" / "tool-schemas.json"
    schemas = json.dumps(tool_schema_cases(), indent=2, ensure_ascii=False) + "\n"
    out.write_text(schemas, encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    out = SCHEMAS / "fixtures" / "adapt-classify.json"
    classified = json.dumps(classify_cases(), indent=2, ensure_ascii=False) + "\n"
    out.write_text(classified, encoding="utf-8", newline="\n")
    print(f"wrote {out}")
    architect = SCHEMAS / "fixtures" / "architect"
    architect.mkdir(exist_ok=True)
    for name, text in architect_fixtures().items():
        out = architect / name
        out.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
