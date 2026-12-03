import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import type { WorkflowSpec } from "@/runs/graph/spec-graph";

import { workflowRequires } from "./readiness";

type Case = { name: string; root: unknown; requires: string[] };

/** The cases the engine's `requires_of` also runs (`schemas/fixtures/workflow-requires.json`), so
 * the server's answer for a workspace template and the run sheet's check cannot drift. */
const cases = (
  JSON.parse(
    readFileSync(resolve(__dirname, "../../../../schemas/fixtures/workflow-requires.json"), "utf8"),
  ) as { cases: Case[] }
).cases;

describe("workflowRequires", () => {
  it.each(cases)("$name", ({ root, requires }) => {
    const spec = { spec_version: "0", id: "x", name: "X", root } as unknown as WorkflowSpec;
    expect(workflowRequires(spec)).toEqual(requires);
  });
});
