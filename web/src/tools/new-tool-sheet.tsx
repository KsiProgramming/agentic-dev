"use client";

import { DefinitionSheet } from "./definition-form";
import type { ToolVersion } from "./api";

/** The "New tool" sheet: the definition form in a sheet. */
export function NewToolSheet({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  /** Called with version 1 once the tool is saved as a draft. */
  onCreated: (version: ToolVersion) => void;
}) {
  return (
    <DefinitionSheet
      open={open}
      onOpenChange={onOpenChange}
      title="New tool"
      description="Define a tool your agents can call. It starts as a draft: test it, then publish it."
      mode={{ kind: "new" }}
      workspaceId={workspaceId}
      baseUrl={baseUrl}
      onSaved={(version) => {
        onOpenChange(false);
        onCreated(version);
      }}
    />
  );
}
