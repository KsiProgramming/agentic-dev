import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { citations, citedSections, MAX_TITLE, outline, withoutCitations } from "./goal-file";

interface Fixture {
  cases: { name: string; file: string; text: string; outline: unknown[] }[];
  citations: { rationale: string; cited: string[] }[];
}

const fixture = JSON.parse(
  readFileSync(join(process.cwd(), "..", "schemas", "fixtures", "goal-file-outline.json"), "utf-8"),
) as Fixture;

describe("the outline, on the fixture the engine runs too", () => {
  it.each(fixture.cases)("$name", (c) => {
    expect(outline(c.text, c.file)).toEqual(c.outline);
  });

  it.each(fixture.citations)("cites $cited from $rationale", (c) => {
    expect(citations(c.rationale)).toEqual(c.cited);
  });

  it("cuts a long title and names a file with no heading", () => {
    expect(outline(`# ${"x".repeat(500)}`)[0].title).toHaveLength(MAX_TITLE);
    expect(outline("no heading here", "spec.md")).toEqual([
      { id: "§1", level: 1, title: "spec.md", start_line: 1, end_line: 1 },
    ]);
  });
});

describe("what a node shows of its citations", () => {
  const sections = outline("# One\n\n## Two\n");

  it("names the cited sections and shows an unknown one as it is", () => {
    expect(citedSections("§1.1, §9: why", sections)).toEqual([
      { id: "§1.1", title: "Two" },
      { id: "§9", title: null },
    ]);
    expect(citedSections(null, sections)).toEqual([]);
    expect(citedSections("No citation.", sections)).toEqual([]);
  });

  it("drops the leading citations from the reason, and nothing else", () => {
    expect(withoutCitations("§1.1, §2: Reads the code.")).toBe("Reads the code.");
    expect(withoutCitations("§1 and §2 - Reads the code.")).toBe("Reads the code.");
    expect(withoutCitations("Reads the code, as §1 says.")).toBe("Reads the code, as §1 says.");
    expect(withoutCitations("§1:")).toBe("§1:");
  });
});
