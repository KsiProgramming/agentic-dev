import { expect, test } from "vitest";

import { commitView, runIdFromText } from "./commit-trailers";

const ID = "1a2b3c4d-1111-4222-8333-444455556666";
const OTHER = "9f8e7d6c-1111-4222-8333-444455556666";

test("a trailer line gives its run id", () => {
  expect(runIdFromText(`Agentic-Run: ${ID}`)).toBe(ID);
});

test("a whole trailer block gives the first run id, with or without its line breaks", () => {
  const block = `Agentic-Run: ${ID}\nAgentic-Workflow: build@v3\nAgentic-Node: writer`;
  expect(runIdFromText(block)).toBe(ID);
  expect(runIdFromText(block.replaceAll("\n", ""))).toBe(ID);
  expect(runIdFromText(`Edited-by: ${OTHER}\n${block}`)).toBe(ID);
});

test("a bare id is found and lower-cased", () => {
  expect(runIdFromText(ID.toUpperCase())).toBe(ID);
});

test("text with no run id gives null", () => {
  expect(runIdFromText("Agentic-Workflow: build@v3")).toBeNull();
  expect(runIdFromText("generate docs")).toBeNull();
});

test("a commit names its step, and the run it came from when that is another run", () => {
  const commit = {
    sha: "a".repeat(40),
    subject: "Add notes",
    trailers: [
      { key: "Agentic-Run", value: OTHER },
      { key: "Agentic-Node", value: "writer" },
      { key: "Edited-by", value: "reviewer" },
    ],
  };
  expect(commitView(commit, ID)).toMatchObject({
    node: "writer",
    fromRun: OTHER,
    editedAtGate: true,
  });
  expect(commitView(commit, OTHER).fromRun).toBeNull();
  expect(commitView({ ...commit, trailers: [] }, ID)).toMatchObject({ node: null, fromRun: null });
});
