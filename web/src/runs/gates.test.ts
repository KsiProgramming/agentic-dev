import { expect, test } from "vitest";

import {
  gateSummary,
  parseChanges,
  parseEdits,
  pendingGate,
  pullRequestUrl,
  SUMMARY_MAX,
  type PendingGate,
} from "./gates";
import { runEvent } from "./testing";

const WAITING = runEvent(2, "gate_waiting", {
  title: "Open a PR?",
  prompt: "Approving pushes.",
  artifact: "abc123 on agent/x/writer",
});

test("a gate waits until it is decided", () => {
  expect(pendingGate([runEvent(1, "run_started"), WAITING])).toEqual({
    nodeId: "summarizer",
    title: "Open a PR?",
    prompt: "Approving pushes.",
    artifact: "abc123 on agent/x/writer",
    changes: [],
    changesError: null,
    expiresAt: null,
    runArtifacts: [],
    select: null,
    onReject: "cancel",
    changesLeft: 0,
    iteration: 1,
    waitFor: null,
    evidence: null,
    review: null,
    protectedAttempts: [],
    breaker: null,
    plans: [],
    adaptation: null,
  });
  expect(pendingGate([WAITING, runEvent(3, "gate_decided", { decision: "approve" })])).toBeNull();
  expect(pendingGate([runEvent(1, "run_started")])).toBeNull();
});

test("a gate shows the run's artifacts at its pause", () => {
  const waiting = runEvent(2, "gate_waiting", {
    title: "Approve?",
    run_artifacts: [
      {
        name: "findings.json",
        version: 2,
        node_id: "scan",
        media_type: "application/json",
        size: 12,
      },
      { name: "broken" },
    ],
  });

  expect(pendingGate([waiting])?.runArtifacts).toEqual([
    { name: "findings.json", version: 2, nodeId: "scan", mediaType: "application/json", size: 12 },
  ]);
});

test("only GitHub pull request URLs are offered as links", () => {
  const opened = (url: string) => [runEvent(9, "pr_opened", { url, number: 1 })];

  expect(pullRequestUrl(opened("https://github.com/acme/api/pull/12"))).toBe(
    "https://github.com/acme/api/pull/12",
  );
  expect(pullRequestUrl(opened("javascript:alert(1)"))).toBeNull();
  expect(pullRequestUrl(opened("https://evil.test/acme/api/pull/1"))).toBeNull();
  expect(pullRequestUrl([])).toBeNull();
});

function gate(overrides: Partial<PendingGate>): PendingGate {
  return {
    nodeId: "g",
    title: "Approve?",
    prompt: null,
    artifact: "",
    changes: [],
    changesError: null,
    expiresAt: null,
    runArtifacts: [],
    select: null,
    onReject: "cancel",
    changesLeft: 0,
    iteration: 1,
    waitFor: null,
    evidence: null,
    review: null,
    protectedAttempts: [],
    breaker: null,
    plans: [],
    adaptation: null,
    ...overrides,
  };
}

test("the dock summary is the prompt, else the artifact's first line of text", () => {
  expect(gateSummary(gate({ prompt: "  Approving pushes.  ", artifact: "x" }))).toBe(
    "Approving pushes.",
  );
  expect(
    gateSummary(gate({ artifact: "\n<!-- module: api -->\n\n## The api   module\nmore" })),
  ).toBe("The api module");
  expect(gateSummary(gate({ artifact: "- first item" }))).toBe("first item");
  expect(gateSummary(gate({ artifact: "<b></b>\n<i>bold</i> text" }))).toBe("bold text");
  expect(gateSummary(gate({}))).toBe("");
});

test("a long summary is cut at a word, within the limit", () => {
  const summary = gateSummary(gate({ prompt: "word ".repeat(60) }));

  expect(summary.length).toBeLessThanOrEqual(SUMMARY_MAX);
  expect(summary.endsWith("word…")).toBe(true);
});

const PAGE = {
  node_id: "writer",
  path: "docs/a.md",
  old_path: null,
  status: "added",
  editable: true,
  reason: null,
  before: null,
  after: "# A\n",
};

test("a gate shows the files its writers changed", () => {
  const waiting = runEvent(2, "gate_waiting", {
    title: "Open a PR?",
    changes: [PAGE, { ...PAGE, path: "logo.png", editable: false, reason: "binary", after: null }],
    changes_error: null,
  });

  expect(pendingGate([waiting])?.changes).toEqual([
    {
      nodeId: "writer",
      path: "docs/a.md",
      oldPath: null,
      status: "added",
      editable: true,
      reason: null,
      before: null,
      after: "# A\n",
      protected: null,
      why: null,
    },
    {
      nodeId: "writer",
      path: "logo.png",
      oldPath: null,
      status: "added",
      editable: false,
      reason: "binary",
      before: null,
      after: null,
      protected: null,
      why: null,
    },
  ]);
  const unreadable = runEvent(2, "gate_waiting", { changes: [], changes_error: "git failed" });
  expect(pendingGate([unreadable])?.changesError).toBe("git failed");
});

test("malformed changes are left out, and a file without its text is not editable", () => {
  expect(
    parseChanges([
      null,
      "docs/a.md",
      { ...PAGE, path: 3 },
      { ...PAGE, status: "exploded" },
      { ...PAGE, node_id: undefined },
      { ...PAGE, after: null },
      { ...PAGE, reason: "nonsense", editable: false },
    ]),
  ).toEqual([
    expect.objectContaining({ editable: false, reason: "binary", after: null }),
    expect.objectContaining({ editable: false, reason: "binary", before: null }),
  ]);
  expect(parseChanges({ not: "a list" })).toEqual([]);
});

test("a decision's edits are read, leaving out malformed ones", () => {
  expect(
    parseEdits([
      { node_id: "writer", path: "docs/a.md", content: "" },
      { node_id: "writer", path: "docs/b.md" },
      "x",
    ]),
  ).toEqual([{ nodeId: "writer", path: "docs/a.md", content: "" }]);
  expect(parseEdits(undefined)).toEqual([]);
});

test("a gate says when it expires, if it does", () => {
  const at = "2026-10-30T12:00:00+00:00";
  const expiring = runEvent(2, "gate_waiting", { title: "Go?", expires_at: at });
  const garbled = runEvent(2, "gate_waiting", { title: "Go?", expires_at: "soon" });

  expect(pendingGate([expiring])?.expiresAt).toBe(at);
  expect(pendingGate([garbled])?.expiresAt).toBeNull();
  expect(pendingGate([WAITING])?.expiresAt).toBeNull();
});

test("a gate that takes requests for changes counts the passes it has paused", () => {
  const waiting = (seq: number) => runEvent(seq, "gate_waiting", { title: "Spec", on_changes: 2 });
  const decided = (seq: number) =>
    runEvent(seq, "gate_decided", { decision: "changes", comments: [] });

  expect(pendingGate([waiting(1)])).toMatchObject({ iteration: 1, changesLeft: 2 });
  expect(pendingGate([waiting(1), decided(2), waiting(3)])).toMatchObject({
    iteration: 2,
    changesLeft: 1,
  });
  expect(pendingGate([waiting(1), decided(2), waiting(3), decided(4), waiting(5)])).toMatchObject({
    iteration: 3,
    changesLeft: 0,
  });
});

test("a wait for answers (7.9) names its issue, and only an https address is a link", () => {
  const waiting = (url: string) =>
    runEvent(2, "gate_waiting", {
      title: "Waiting",
      wait_for: { kind: "jira_comment", issue: { key: "KAN-5", url }, after_comment_id: "1" },
    });
  const at = (event: ReturnType<typeof runEvent>) => ({ ...event, node_id: "wait" });

  expect(pendingGate([at(waiting("https://acme.atlassian.net/browse/KAN-5"))])?.waitFor).toEqual({
    issueKey: "KAN-5",
    issueUrl: "https://acme.atlassian.net/browse/KAN-5",
  });
  expect(pendingGate([at(waiting("javascript:alert(1)"))])?.waitFor).toEqual({
    issueKey: "KAN-5",
    issueUrl: null,
  });
  expect(pendingGate([at(runEvent(2, "gate_waiting", { title: "Approve?" }))])?.waitFor).toBeNull();
});

test("a wait for answers is over once it is decided, and the banner goes with it (7.9)", () => {
  const waiting = {
    ...runEvent(2, "gate_waiting", {
      title: "Waiting",
      wait_for: {
        kind: "jira_comment",
        issue: { key: "KAN-7", url: "https://acme.atlassian.net/browse/KAN-7" },
        after_comment_id: "1",
      },
    }),
    node_id: "wait",
  };
  const decided = { ...runEvent(3, "gate_decided", { decision: "approve" }), node_id: "wait" };

  expect(pendingGate([waiting])?.waitFor?.issueKey).toBe("KAN-7");
  expect(pendingGate([waiting, decided])).toBeNull();
});

test("a pause a circuit breaker caused is a pending gate with what tripped", () => {
  const trip = runEvent(2, "breaker_tripped", {
    breaker: "repeat",
    trigger: "errors",
    threshold: 3,
    observed: 3,
    details: { tool: "repo.read_file" },
    reason: "repo.read_file failed 3 times with the same error in one step",
  });
  const waiting = runEvent(3, "gate_waiting", { breaker: "repeat", reason: "x" });

  const gate = pendingGate([runEvent(1, "run_started"), trip, waiting]);

  expect(gate?.breaker?.breaker).toBe("repeat");
  expect(gate?.title).toBe("Paused: repo.read_file failed 3 times with the same error in one step");
  const decided = runEvent(4, "gate_decided", { source: "breaker" });
  expect(pendingGate([trip, waiting, decided])).toBeNull();
});
