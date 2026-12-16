"use client";

import { ChevronRightIcon } from "lucide-react";
import { useState } from "react";

import { IdChip, TruncatedPath } from "@/components/display";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { AgentMessage } from "@/runs/console/agent-message";

import { useGoalFile, type GoalFileView } from "./api";

/** The file as it is named in a header: its repo path (cut from the left), else its name. */
export function GoalFileName({ file }: { file: Pick<GoalFileView, "name" | "path"> }) {
  return file.path ? (
    <TruncatedPath path={file.path} className="max-w-[28ch] align-bottom" />
  ) : (
    <span className="font-mono text-caption break-all">{file.name}</span>
  );
}

/**
 * The "Goal file" disclosure of a draft (9.11): the file the Architect planned from, shown as
 * sanitised Markdown (raw HTML and images dropped, like every agent or repo text). The text is
 * read only once the disclosure is opened, so a draft page costs nothing more without it.
 */
export function GoalFileDisclosure({
  workspaceId,
  draftId,
  file,
  baseUrl,
}: {
  workspaceId: string;
  draftId: string;
  file: GoalFileView;
  baseUrl?: string;
}) {
  const [open, setOpen] = useState(false);
  const text = useGoalFile(workspaceId, draftId, open, baseUrl);
  return (
    <section className="overflow-hidden rounded-lg border bg-card" data-testid="goal-file">
      <Collapsible open={open} onOpenChange={setOpen}>
        <h2 className="border-b-0 bg-surface-subtle text-section font-semibold data-[open=true]:border-b">
          <CollapsibleTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              className="h-auto w-full justify-start gap-2 rounded-none px-4 py-3 text-section font-semibold hover:bg-transparent"
            >
              <ChevronRightIcon
                aria-hidden="true"
                className="size-4 shrink-0 text-muted-foreground transition-transform data-[open=true]:rotate-90"
                data-open={open}
              />
              Goal file
              <span className="min-w-0 truncate text-meta font-normal text-muted-foreground">
                {file.name}
              </span>
            </Button>
          </CollapsibleTrigger>
        </h2>
        <CollapsibleContent className="border-t px-4 py-3">
          {text.isError ? (
            <ErrorState message={text.error.message} onRetry={() => void text.refetch()} />
          ) : text.isPending ? (
            <LoadingState rows={4} label="Loading the goal file…" />
          ) : (
            <div className="flex flex-col gap-3">
              <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-foreground-secondary">
                <GoalFileName file={text.data.file} />
                <span>{text.data.file.source === "repo" ? "From the repo" : "Uploaded"}</span>
                <IdChip id={text.data.file.sha256.slice(0, 12)} label="file hash" />
              </p>
              <AgentMessage text={text.data.text} />
            </div>
          )}
        </CollapsibleContent>
      </Collapsible>
    </section>
  );
}
