"use client";

import { useId } from "react";

import { ErrorState, LoadingState } from "@/components/states";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { useNodeTypes } from "@/workflows/node-types";

/** The platform tools an agent may be granted, as the agent manifest lists them. A team tool
 * (`custom.*`) is not one a skill can need (15.3). */
export function usePlatformTools(workspaceId: string, baseUrl?: string) {
  const types = useNodeTypes(baseUrl, workspaceId);
  const agent = types.data?.find((m) => m.kind === "agent");
  const tools = (agent?.tools ?? []).filter((t) => !t.name.startsWith("custom."));
  return { types, tools };
}

/** "Tools this skill needs": a `SKILL.md` does not carry them, so the person says. A tool already
 * chosen that the list does not know stays ticked and visible. */
export function ToolsChecklist({
  workspaceId,
  baseUrl,
  value,
  onChange,
  error,
}: {
  workspaceId: string;
  baseUrl?: string;
  value: readonly string[];
  onChange: (next: string[]) => void;
  error?: string;
}) {
  const { types, tools } = usePlatformTools(workspaceId, baseUrl);
  const id = useId();
  const names = [...new Set([...tools.map((t) => t.name), ...value])];
  return (
    <fieldset className="flex min-w-0 flex-col gap-2" aria-describedby={`${id}-help`}>
      <legend className="text-meta font-medium text-foreground">Tools this skill needs</legend>
      <p id={`${id}-help`} className="text-caption text-muted-foreground">
        A node that attaches the skill must grant them. A skill never grants a tool itself.
      </p>
      {types.isPending ? (
        <LoadingState rows={3} label="Loading the tools…" />
      ) : types.isError ? (
        <ErrorState message={types.error.message} onRetry={() => void types.refetch()} />
      ) : (
        <ul className="grid gap-x-4 gap-y-2 sm:grid-cols-2">
          {names.map((name) => (
            <li key={name} className="flex min-w-0 items-center gap-2">
              <Checkbox
                id={`${id}-${name}`}
                checked={value.includes(name)}
                onCheckedChange={(checked) =>
                  onChange(checked === true ? [...value, name] : value.filter((n) => n !== name))
                }
              />
              <Label htmlFor={`${id}-${name}`} className="min-w-0 font-mono text-caption break-all">
                {name}
              </Label>
            </li>
          ))}
        </ul>
      )}
      {error ? (
        <p role="alert" className="text-caption text-status-failed">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}
