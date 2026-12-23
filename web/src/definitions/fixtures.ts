import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { Definition, DraftedTool } from "./api";

export const WS = DEFAULT_WORKSPACE_ID;
export const DRAFT_ID = "9a9a9a9a-1111-4222-8333-444444444444";
export const Q = `workspace_id=${WS}`;

export const FILE_TEXT =
  "# Team service\n\nBase URL `https://api.team.test/v1`.\n\n## Owner\n\n`POST /owner` reads only.\n";

export function draftedTool(over: Partial<DraftedTool> = {}): DraftedTool {
  return {
    id: "owner",
    description: "Finds who owns a path.",
    method: "POST",
    base_url: "https://api.team.test/v1",
    path: "/owner",
    input_schema: {
      type: "object",
      properties: { path: { type: "string" }, team_hint: { type: "string" } },
      required: ["path"],
      additionalProperties: false,
    },
    output_schema: null,
    timeout_s: 12,
    sections: ["§1.1"],
    said_about: [
      { question: "writes", says: "reads only", section: "§1.1", verbatim: true },
      { question: "sends_out", says: "Nothing leaves", section: "§1", verbatim: false },
    ],
    connection: null,
    fields_not_in_file: ["team_hint"],
    ...over,
  };
}

export function definition(over: Partial<Definition> = {}): Definition {
  return {
    id: DRAFT_ID,
    kind: "tool",
    status: "ready",
    failure: null,
    file: {
      source: "upload",
      name: "team-service.md",
      size: 120,
      sha256: "a".repeat(64),
      redactions: 0,
    },
    note: "",
    workflow: null,
    provider: "claude",
    model: null,
    usage: {
      input_tokens: 1200,
      output_tokens: 300,
      cost_usd: 0.0123,
      cost_complete: true,
      models: ["claude-sonnet-5-5"],
      seconds: 14,
      rounds: 1,
    },
    created_at: "2026-12-23T10:00:00Z",
    started_at: "2026-12-23T10:00:01Z",
    finished_at: "2026-12-23T10:00:15Z",
    cancel_requested: false,
    tools: { tools: [draftedTool()], not_drafted: [], rejected: [] },
    skill: null,
    template: null,
    saved: {},
    ...over,
  };
}
