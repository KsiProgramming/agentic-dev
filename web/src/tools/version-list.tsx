"use client";

import { VersionList as SharedVersionList } from "@/components/version-list";

import type { ToolVersion } from "./api";
import { warningsOf } from "./legs";

/** The versions of a tool, with the MCP warnings under their version. */
export function VersionList(props: {
  versions: readonly ToolVersion[];
  selected: number;
  onSelect: (version: number) => void;
}) {
  return <SharedVersionList {...props} notesOf={warningsOf} />;
}
