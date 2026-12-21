"use client";

import { useMemo } from "react";

import type { ToolManifest } from "@/workflows/node-types";

import { useTools, type ToolSummary } from "./api";

/**
 * The team's published tools as the side panel's picker offers them (15.7): each at its latest
 * published version. A tool never published is a draft and no workflow can pin it, so it is not
 * offered.
 */
export interface TeamTool {
  /** The tool id; nodes name it `custom.<id>`. */
  id: string;
  name: string;
  version: number;
  description: string;
  writes: boolean;
  reads_private: boolean;
  reads_untrusted: boolean;
  sends_out: boolean;
}

export const CUSTOM_PREFIX = "custom.";

export function teamToolsOf(items: readonly ToolSummary[]): TeamTool[] {
  return items.flatMap((t) =>
    t.published_version === null
      ? []
      : [
          {
            id: t.tool_id,
            name: `${CUSTOM_PREFIX}${t.tool_id}`,
            version: t.published_version,
            description: t.description,
            writes: t.writes,
            reads_private: t.reads_private,
            reads_untrusted: t.reads_untrusted,
            sends_out: t.sends_out,
          },
        ],
  );
}

/** The team's published tools; empty while they load or when the request fails (the picker then
 * offers none, and the rest of the panel works). */
export function useTeamTools(workspaceId: string | undefined, baseUrl?: string): TeamTool[] {
  const tools = useTools(workspaceId ?? "", baseUrl, Boolean(workspaceId));
  const items = tools.data;
  return useMemo(() => (workspaceId && items ? teamToolsOf(items) : []), [workspaceId, items]);
}

/** A tool's manifest for the legs badges. */
export function manifestOf(tool: TeamTool): ToolManifest {
  return {
    name: tool.name,
    description: tool.description.slice(0, 200) || tool.name,
    reads_private: tool.reads_private,
    reads_untrusted: tool.reads_untrusted,
    sends_out: tool.sends_out,
  };
}
