import { describe, expect, it } from "vitest";

import { linkCitations, turnHref } from "./citations";

const turns = [
  { seq: 12, step: "engineer" },
  { seq: 40, step: "implement.docs" },
];

describe("linkCitations", () => {
  it("links the turns a tool returned", () => {
    expect(linkCitations("It chose X [turn 12].", turns)).toBe(
      "It chose X [turn 12](?step=engineer&tab=activity&turn=12).",
    );
  });

  it("encodes the step", () => {
    expect(turnHref({ seq: 3, step: "a b/c" })).toBe("?step=a%20b%2Fc&tab=activity&turn=3");
  });

  it("leaves a turn nothing returned as text", () => {
    expect(linkCitations("See [turn 99].", turns)).toBe("See [turn 99].");
  });

  it("leaves markers in code alone", () => {
    const text = "Use `[turn 12]` and\n```\n[turn 40]\n```\nthen [turn 40].";
    expect(linkCitations(text, turns)).toBe(
      "Use `[turn 12]` and\n```\n[turn 40]\n```\nthen [turn 40](?step=implement.docs&tab=activity&turn=40).",
    );
  });
});
