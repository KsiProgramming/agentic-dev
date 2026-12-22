import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { SkillSummary, SkillVersion } from "./api";

/** Shared by the tests of the skill pages. Draft and published set as the API sets them. */
export const WS = DEFAULT_WORKSPACE_ID;
export const Q = `workspace_id=${WS}`;

export const summary = (over: Partial<SkillSummary> = {}): SkillSummary => ({
  skill_id: "module-brief",
  name: "module-brief",
  description: "Write a module brief when asked to.",
  latest_version: 2,
  files: 1,
  published_version: 1,
  published: {
    version: 1,
    description: "Write a module brief when asked to.",
    tools: ["repo.read_file"],
  },
  updated_at: "2026-12-20T10:00:00Z",
  ...over,
});

export const version = (over: Partial<SkillVersion> = {}): SkillVersion => ({
  skill_id: "module-brief",
  version: 1,
  name: "module-brief",
  description: "Write a module brief when asked to.",
  body: "# Brief\n\nEnd with the marker line.",
  files: [{ path: "references/template.md", size: 12, sha256: "aaa" }],
  tools: ["repo.read_file"],
  created_at: "2026-12-19T10:00:00Z",
  published_at: null,
  ...over,
});

export const NODE_TYPES = [
  {
    kind: "agent",
    tools: [
      { name: "repo.read_file", description: "Read a file." },
      { name: "repo.search", description: "Search." },
      { name: "custom.lookup", description: "Team tool." },
    ],
    parameters: { type: "object", properties: {} },
  },
];
