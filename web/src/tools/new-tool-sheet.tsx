"use client";

import type { ToolVersion } from "./api";

/** The "New tool" sheet: the definition form in a sheet. Group 4 builds it (a stub until then). */
export function NewToolSheet(_props: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  /** Called with version 1 once the tool is saved as a draft. */
  onCreated: (version: ToolVersion) => void;
}) {
  return null;
}
