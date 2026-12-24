import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import type { NodeManifest } from "@/workflows/node-types";

import {
  BINDABLE,
  bindableFields,
  bindableKind,
  checkParameters,
  isRefusal,
  mergeKinds,
  type Kind,
  type ParameterDraft,
} from "./parameters";

/** The cases the engine's `agentic_engine.templates.parameters` also runs
 * (`schemas/fixtures/template-parameters.json`), so the dialog and the server agree on what a
 * parameter may set and the kind of each. */
const fixtures = resolve(__dirname, "../../../schemas/fixtures");
const CASES = JSON.parse(readFileSync(resolve(fixtures, "template-parameters.json"), "utf8")) as {
  spec: Record<string, unknown>;
  bindable: Record<string, string[]>;
  bindable_fields: Array<{ node_id: string | null; path: string; kind: string }>;
  kinds: Array<{ node_id: string | null; path: string; refused?: string } & Partial<Kind>>;
  issues: Array<{ name: string; parameters: ParameterDraft[]; issues: [number, string, string][] }>;
};
const MANIFESTS = JSON.parse(
  readFileSync(resolve(fixtures, "node-types.json"), "utf8"),
) as NodeManifest[];

describe("the list of fields a parameter may set", () => {
  it("is the engine's", () => {
    expect(BINDABLE).toEqual(CASES.bindable);
  });
});

describe("the kind of each target", () => {
  it.each(CASES.kinds.map((k) => [`${k.node_id ?? "workflow"} ${k.path}`, k] as const))(
    "%s agrees with the engine",
    (_name, expected) => {
      const found = bindableKind(
        CASES.spec,
        { node_id: expected.node_id, path: expected.path },
        MANIFESTS,
      );
      if (expected.refused) {
        expect(isRefusal(found) ? found.refused : null).toBe(expected.refused);
      } else {
        const kind: Record<string, unknown> = { ...expected };
        delete kind.node_id;
        delete kind.path;
        delete kind.refused;
        expect(isRefusal(found)).toBe(false);
        expect(found).toEqual(kind);
      }
    },
  );
});

describe("the issues of a set of parameters", () => {
  it.each(CASES.issues.map((c) => [c.name, c] as const))("%s agrees with the engine", (_n, c) => {
    const found = checkParameters(CASES.spec, c.parameters, MANIFESTS);
    expect(found.map((i) => [i.index, i.field, i.code])).toEqual(c.issues);
  });
});

describe("mergeKinds", () => {
  it("keeps the tighter limits of two integers", () => {
    expect(
      mergeKinds(
        { kind: "integer", minimum: 1, maximum: 10 },
        { kind: "integer", minimum: 2, maximum: 5 },
      ),
    ).toEqual({ kind: "integer", minimum: 2, maximum: 5 });
  });

  it("refuses different kinds and different choices", () => {
    expect(mergeKinds({ kind: "text" }, { kind: "long_text" })).toBeNull();
    expect(
      mergeKinds({ kind: "choice", options: ["a"] }, { kind: "choice", options: ["a", "b"] }),
    ).toBeNull();
  });
});

describe("bindableFields", () => {
  it("offers the same places as the engine", () => {
    const nodes = [...new Set([null, ...CASES.bindable_fields.map((f) => f.node_id)])];
    const found = nodes.flatMap((nodeId) =>
      bindableFields(CASES.spec, nodeId, MANIFESTS)
        .filter((f) => f.kind !== null)
        .map((f) => ({ node_id: nodeId, path: f.path, kind: f.kind!.kind })),
    );
    expect(found).toEqual(CASES.bindable_fields);
  });

  it("lists a tool node's arguments and shows what is refused with its reason", () => {
    const fields = bindableFields(CASES.spec, "lint", MANIFESTS);
    const byPath = Object.fromEntries(fields.map((f) => [f.path, f]));
    expect(byPath["args.path"].kind).toEqual({ kind: "text", max_length: 200 });
    expect(byPath["args.limit"].kind?.kind).toBe("integer");
    expect(byPath["tool"].kind).toBeNull();
    expect(byPath["tool"].refusal).toMatch(/cannot be a parameter/);
  });

  it("lists an agent's role, instructions and model and refuses its tools", () => {
    const fields = bindableFields(CASES.spec, "writer", MANIFESTS);
    const bindable = fields.filter((f) => f.kind !== null).map((f) => f.path);
    expect(bindable).toEqual(expect.arrayContaining(["role", "instructions", "model"]));
    expect(fields.find((f) => f.path === "tools")?.refusal).toBeTruthy();
  });
});
