/** Examples and rules a server writes in prose (15.8), on real servers' descriptions. */
import { expect, test } from "vitest";

import described from "./fixtures/described-tool-schemas.json";
import { mentionedFields, parseSchema, type FieldSpec } from "./schema";

function fieldsOf(schema: unknown, about = ""): FieldSpec[] {
  const parsed = parseSchema(schema, { tool: true, about });
  if ("error" in parsed) throw new Error(parsed.error);
  return parsed.fields;
}

const TOOLS = described.servers.flatMap(({ server, tools }) =>
  tools.map((tool) => ({
    id: `${server}.${tool.name}`,
    fields: fieldsOf(tool.input_schema, tool.description),
  })),
);
const fields = (id: string) => TOOLS.find((t) => t.id === id)!.fields;
const suggested = (field: FieldSpec) => (field.kind === "string-list" ? field.suggestions : null);
const FORECAST = "weather-open-meteo.openmeteo_get_forecast";
const needed = (id: string) =>
  fields(id)
    .filter((f) => f.oneOf !== undefined)
    .map((f) => f.name);

test("the real forecast tool offers its examples and says one of three is needed", () => {
  const daily = fields(FORECAST).find((f) => f.name === "daily_variables")!;
  expect(suggested(daily)).toContain("precipitation_sum");
  expect(needed(FORECAST)).toEqual(["current_variables", "hourly_variables", "daily_variables"]);
});

test("what 90 real tools get", () => {
  const lists = TOOLS.flatMap((t) =>
    t.fields.filter((f) => suggested(f)).map((f) => `${t.id}.${f.name}`),
  );
  const servers = new Set(lists.map((name) => name.split(".")[0]));
  expect([TOOLS.length, lists.length, [...servers]]).toEqual([
    90,
    19,
    ["research-pubmed", "shopping-wherbi", "weather-open-meteo"],
  ]);
  // One example of an id is a placeholder, not a choice; "e.g. X" in prose is not a list.
  for (const name of ["pmids", "pmcids", "dois", "publicationTypes", "repo_ids"]) {
    expect(lists.some((list) => list.endsWith(`.${name}`))).toBe(false);
  }
  // A rule names only its own list: Open Library's "language and sort only narrow" is not in it.
  expect(needed("openlibrary.openlibrary_search_books")).toEqual([
    "query",
    "title",
    "author",
    "subject",
    "publisher",
    "isbn",
  ]);
  const groups = TOOLS.filter((t) => t.fields.some((f) => f.oneOf !== undefined)).map((t) => t.id);
  expect(groups.map((id) => id.split(".")[0])).toEqual([
    "openlibrary",
    ...Array(5).fill("weather-open-meteo"),
  ]);
});

const list = (description: string, extra: Record<string, unknown> = {}) =>
  suggested(
    fieldsOf({
      type: "object",
      properties: { a: { type: "array", items: { type: "string" }, description, ...extra } },
    })[0]!,
  );

test("examples come from the schema, else from a quoted list, and are capped", () => {
  expect(list('As ["x","y"].', { examples: [["a", "b"], ["b"]] })).toEqual(["a", "b"]);
  expect(list("e.g. ['one', 'two', ...]")).toEqual(["one", "two"]);
  expect(list('A [mm] value, or ["x", 2], or ["only"].')).toBeUndefined();
  expect(list(`["${"x".repeat(65)}", "y"]`)).toBeUndefined();
  const many = Array.from({ length: 50 }, (_, i) => `"v${i}"`).join(",");
  expect(list(`[${many}]`)).toHaveLength(20);
  const started = performance.now();
  list("[".repeat(100_000));
  list(`["${'a","'.repeat(100_000)}`);
  expect(performance.now() - started).toBeLessThan(500);
});

test("a rule in the schema itself counts too, and never one with a required field", () => {
  const schema = {
    type: "object",
    properties: { a: { type: "string" }, b: { type: "string" }, c: { type: "string" } },
    anyOf: [{ required: ["a"] }, { required: ["b"] }],
  };
  expect(fieldsOf(schema).map((f) => f.oneOf)).toEqual([0, 0, undefined]);
  const required = { ...schema, anyOf: undefined, required: ["a"] };
  expect(fieldsOf(required, "Give at least one of a or b.").map((f) => f.oneOf)).toEqual([
    undefined,
    undefined,
    undefined,
  ]);
});

const ERROR =
  "Error: Provide at least one of current_variables, hourly_variables, or daily_variables — blank or whitespace-only entries do not count.";

test("an error marks the fields it names, and no ordinary word", () => {
  expect(mentionedFields(fields(FORECAST), ERROR)).toEqual([
    "current_variables",
    "hourly_variables",
    "daily_variables",
  ]);
  const plain = fieldsOf({
    type: "object",
    properties: Object.fromEntries(
      ["name", "id", "query", "maxResults"].map((n) => [n, { type: "string" }]),
    ),
  });
  const named = (message: string) => mentionedFields(plain, message);
  expect(named("The query failed: no name matched this id.")).toEqual([]);
  expect(named("See https://example.com/maxResults or a.maxResults")).toEqual([]);
  expect(named("maxResults must be below 100.")).toEqual(["maxResults"]);
  expect(named("Missing parameter 'name' and field id; `query` too.")).toEqual([
    "name",
    "id",
    "query",
  ]);
  expect(named("1 validation error\nquery\n  Field required")).toEqual(["query"]);
});
