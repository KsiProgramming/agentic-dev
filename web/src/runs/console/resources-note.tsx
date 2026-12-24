import { BookOpenIcon } from "lucide-react";

import type { Step } from "../timeline";
import { resourceFailure } from "./tool-describe";

/**
 * What an agent's step was given by MCP (15.9): the team prompt its instructions came from and the
 * resources it may read, then each read that no tool call shows. Ids and URIs are text.
 */
export function ResourcesNote({
  step,
}: {
  step: Pick<Step, "prompt" | "resources" | "resourceReads">;
}) {
  const { prompt, resources, resourceReads } = step;
  if (!prompt && resources.length === 0 && resourceReads.length === 0) return null;
  return (
    <div className="flex min-w-0 flex-col gap-1 text-meta text-muted-foreground">
      {prompt ? (
        <p data-testid="prompt-note" className="flex min-w-0 flex-wrap items-center gap-x-1.5">
          <span>Team prompt</span>
          <span className="min-w-0 truncate font-mono text-foreground-secondary">{prompt.id}</span>
          <span className="text-foreground-secondary">v{prompt.version}</span>
        </p>
      ) : null}
      {resources.length > 0 ? (
        <p data-testid="resources-note" className="flex min-w-0 flex-wrap gap-x-3 gap-y-1">
          <span>May read</span>
          {resources.map((grant) => (
            <span
              key={`${grant.connection} ${grant.target}`}
              className="min-w-0 font-mono break-all text-foreground-secondary"
            >
              {grant.target} ({grant.connection})
            </span>
          ))}
        </p>
      ) : null}
      {resourceReads.map((read) => (
        <p
          key={read.seq}
          data-testid="resource-read"
          className="flex min-w-0 flex-wrap items-center gap-x-1.5"
        >
          <BookOpenIcon aria-hidden="true" className="size-3.5 shrink-0" />
          <span>{read.code === "ok" ? "Read" : "Did not read"}</span>
          <span className="min-w-0 font-mono break-all text-foreground-secondary">{read.uri}</span>
          <span>from {read.connection}</span>
          {read.cut ? <span>(cut)</span> : null}
          {read.code === "ok" ? null : <span>{resourceFailure(read.code)}</span>}
        </p>
      ))}
    </div>
  );
}
