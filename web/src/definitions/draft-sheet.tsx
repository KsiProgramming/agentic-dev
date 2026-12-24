"use client";

import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";

import type { Definition } from "./api";
import { DraftRequestForm } from "./request-form";

const TEXT = {
  tool: "An agent reads the file and drafts up to 8 team tools. You check each one in the form and save it: nothing is created by the draft.",
  skill:
    "An agent reads the file and drafts one skill. You check it in the form and save it: nothing is created by the draft.",
};

/** "Draft from a file" (15.5) for tools and skills: a side sheet from 768 px, a full-height
 * bottom sheet below. */
export function DefinitionDraftSheet({
  open,
  onOpenChange,
  kind,
  workspaceId,
  baseUrl,
  onStarted,
  onImport,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  kind: "tool" | "skill";
  workspaceId: string;
  baseUrl?: string;
  onStarted: (draft: Definition) => void;
  onImport?: () => void;
}) {
  const wide = useMediaQuery(MD_UP);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        size="sm"
        className="gap-0 data-[side=bottom]:h-svh"
        data-testid="definition-draft-sheet"
      >
        <SheetHeader className="border-b">
          <SheetTitle>Draft from a file</SheetTitle>
          <SheetDescription>{TEXT[kind]}</SheetDescription>
        </SheetHeader>
        {/* Mounted only while open, so a closed sheet asks the API for nothing. */}
        {open ? (
          <div className="min-h-0 flex-1 overflow-y-auto p-4">
            <DraftRequestForm
              workspaceId={workspaceId}
              baseUrl={baseUrl}
              kind={kind}
              onStarted={onStarted}
              onImport={onImport}
              onCancel={() => onOpenChange(false)}
            />
          </div>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
