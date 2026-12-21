import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { RemoteTool, TestResult, ToolConnection, ToolVersion } from "./api";

/** Shared by the tests of the tool page. */
export const WS = DEFAULT_WORKSPACE_ID;
export const CONNECTIONS_ROUTE = `GET /tool-connections?workspace_id=${WS}`;

export const HTTP_CONNECTION: ToolConnection = {
  connection_id: "team-api",
  name: "Team API",
  kind: "http",
  base_url: "https://api.team.test",
  auth: "bearer",
  header_name: null,
  key_hint: "cret",
  has_secret: true,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

export const MCP_CONNECTION: ToolConnection = {
  ...HTTP_CONNECTION,
  connection_id: "team-mcp",
  name: "Team MCP",
  kind: "mcp",
  base_url: "https://mcp.team.test",
};

export const REMOTE_TOOLS: RemoteTool[] = [
  {
    name: "lookup_owner",
    description: "Finds who owns a path.",
    input_schema: { type: "object", properties: { path: { type: "string" } } },
    output_schema: null,
    annotations: { readOnlyHint: true },
  },
  {
    name: "post_release_note",
    description: "Posts a note.",
    input_schema: { type: "object", properties: {} },
    output_schema: null,
    annotations: null,
  },
];

export const PATH_SCHEMA = {
  type: "object",
  properties: { path: { type: "string" } },
  required: ["path"],
  additionalProperties: false,
};

export function toolVersion(over: Partial<ToolVersion> = {}): ToolVersion {
  const kind = over.endpoint?.kind ?? "http";
  return {
    tool_id: "owner",
    version: 1,
    endpoint: {
      connection_id: kind === "mcp" ? "team-mcp" : "team-api",
      kind,
      base_url: kind === "mcp" ? "https://mcp.team.test" : "https://api.team.test",
      auth: "bearer",
      header_name: null,
    },
    path: kind === "mcp" ? null : "/owner",
    remote_tool: kind === "mcp" ? "lookup_owner" : null,
    description: "Finds the owner of a path.",
    input_schema: PATH_SCHEMA,
    output_schema: null,
    annotations: null,
    writes: false,
    reads_private: true,
    reads_untrusted: false,
    sends_out: false,
    timeout_s: 10,
    input_schema_sha256: "abc",
    created_at: "2026-12-01T10:00:00Z",
    published_at: null,
    published: false,
    warnings: [],
    ...over,
  };
}

export function testResult(over: Partial<TestResult> = {}): TestResult {
  return {
    ok: true,
    status: 200,
    ms: 125000,
    code: null,
    text: '{"owner":"team-docs"}',
    data: { owner: "team-docs" },
    input_valid: true,
    input_problem: null,
    output_checked: false,
    output_valid: null,
    output_problem: null,
    bytes_out: 17,
    bytes_in: 21,
    ...over,
  };
}
