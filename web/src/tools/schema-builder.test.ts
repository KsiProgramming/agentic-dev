import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { fieldProblems, fromSchema, newField, toSchema, type BuilderField } from "./schema-builder";

/** The cases the engine's `tool_schema_cases` also runs (`schemas/fixtures/tool-schemas.json`):
 * the server's verdict on each schema, and whether the builder opens it. */
const CASES = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/tool-schemas.json"), "utf8"),
) as { name: string; schema: Record<string, unknown>; problem: string | null; editable: boolean }[];

function written(fields: BuilderField[]): Record<string, unknown> {
  const out = toSchema(fields);
  if ("problems" in out) throw new Error(JSON.stringify(out.problems));
  return out.schema;
}

describe("the shared cases", () => {
  it.each(CASES.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const opened = fromSchema(c.schema);
    expect("fields" in opened).toBe(c.editable);
    if (!("fields" in opened)) return;
    // Only schemas the server accepts are opened, and what the builder writes back is accepted
    // and opens as the same fields.
    expect(c.problem).toBeNull();
    const again = written(opened.fields);
    const reopened = fromSchema(again);
    expect("fields" in reopened && reopened.fields.map((f) => ({ ...f, key: "" }))).toEqual(
      opened.fields.map((f) => ({ ...f, key: "" })),
    );
    // A closed object comes back as it was.
    if (c.schema.additionalProperties === false) expect(again).toEqual(c.schema);
  });
});

describe("toSchema", () => {
  it("writes every kind, with required and descriptions", () => {
    const schema = written([
      newField({ name: "q", type: "text", description: " What to find ", required: true }),
      newField({ name: "limit", type: "integer" }),
      newField({ name: "kind", type: "choice", options: ["a", "b"], required: true }),
      newField({ name: "tags", type: "text_list" }),
      newField({ name: "scores", type: "number_list" }),
      newField({ name: "ok", type: "boolean" }),
    ]);
    expect(schema).toEqual({
      type: "object",
      properties: {
        q: { type: "string", description: "What to find" },
        limit: { type: "integer" },
        kind: { type: "string", enum: ["a", "b"] },
        tags: { type: "array", items: { type: "string" } },
        scores: { type: "array", items: { type: "number" } },
        ok: { type: "boolean" },
      },
      required: ["q", "kind"],
      additionalProperties: false,
    });
  });

  it("refuses empty, repeated and unwritable names", () => {
    const a = newField({ name: "" });
    const b = newField({ name: "x" });
    const c = newField({ name: "x" });
    const d = newField({ name: "has space" });
    const problems = fieldProblems([a, b, c, d]);
    expect(Object.keys(problems).sort()).toEqual([a.key, c.key, d.key].sort());
    expect(problems[c.key]).toContain("already called x");
    expect("problems" in toSchema([a])).toBe(true);
  });

  it("refuses a choice with no options, an empty option or a repeat", () => {
    for (const options of [[], [""], ["a", "a"]]) {
      const f = newField({ name: "c", type: "choice", options });
      expect(fieldProblems([f])[f.key]).toBeTruthy();
    }
  });
});

describe("fromSchema", () => {
  it.each([
    ["oneOf", { type: "object", properties: { q: { oneOf: [{ type: "string" }] } } }],
    ["$ref", { type: "object", properties: { q: { $ref: "#/$defs/q" } }, $defs: {} }],
    ["a nested object", { type: "object", properties: { q: { type: "object", properties: {} } } }],
    ["a bound", { type: "object", properties: { q: { type: "integer", minimum: 1 } } }],
    ["open extras", { type: "object", properties: {}, additionalProperties: true }],
    ["a required name that is not listed", { type: "object", properties: {}, required: ["x"] }],
  ])("opens %s as JSON", (_name, schema) => {
    const opened = fromSchema(schema);
    expect("unsupported" in opened && opened.unsupported.length > 0).toBe(true);
  });

  it("does not open a value that is not a schema", () => {
    expect("unsupported" in fromSchema(null)).toBe(true);
    expect("unsupported" in fromSchema([])).toBe(true);
  });
});
