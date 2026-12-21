"use client";

import { ArchiveIcon } from "lucide-react";
import { useId } from "react";

import { useRunRecordSetting, useSaveRunRecordSetting, type RunRecordSetting } from "@/api/queries";
import { failure } from "@/api/errors";
import { ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Switch } from "@/components/ui/switch";
import { useWorkspaceId } from "@/workspace";

import { ConnectionCard } from "./connection-card";

const PURPOSE =
  "A record of each run, written to a branch of the repo it worked on, beside the pull request. An approver still decides each push at the run's gate.";

/**
 * Settings › Integrations › GitHub: the workspace's run record setting (14.5). Each switch saves
 * as soon as it is flipped and says "Saved"; a refusal is shown and the switch keeps its old
 * state. Prompts in a public repo can be read by anyone, and the card says so.
 */
export function RunRecordCard({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const setting = useRunRecordSetting({ workspaceId, baseUrl });
  const save = useSaveRunRecordSetting({ workspaceId, baseUrl });
  const enabledId = useId();
  const promptsId = useId();

  function change(patch: Partial<RunRecordSetting>) {
    if (!setting.data) return;
    save.mutate({ ...setting.data, ...patch });
  }

  return (
    <ConnectionCard
      icon={ArchiveIcon}
      title="Run records"
      purpose={PURPOSE}
      testId="run-record-card"
    >
      {setting.isPending ? (
        <LoadingState rows={2} label="Loading the run record setting…" />
      ) : setting.isError ? (
        <ErrorState message={setting.error.message} onRetry={() => void setting.refetch()} />
      ) : (
        <div className="flex flex-col gap-4">
          <Field orientation="horizontal" data-testid="run-record-enabled">
            <Switch
              id={enabledId}
              checked={setting.data.enabled}
              onCheckedChange={(enabled) => change({ enabled })}
              disabled={save.isPending}
              aria-describedby={`${enabledId}-help`}
            />
            <div className="flex flex-col gap-1">
              <FieldLabel htmlFor={enabledId}>
                Write a run record to <span className="font-mono">agentic/runs/v1</span>
              </FieldLabel>
              <FieldDescription id={`${enabledId}-help`}>
                Metadata about the run: its steps, cost and the pull request. Never secrets, file
                contents, diffs or agent output.
              </FieldDescription>
            </div>
          </Field>
          <Field orientation="horizontal" data-testid="run-record-prompts">
            <Switch
              id={promptsId}
              checked={setting.data.include_prompts}
              onCheckedChange={(include_prompts) => change({ include_prompts })}
              disabled={save.isPending}
              aria-describedby={`${promptsId}-help`}
            />
            <div className="flex flex-col gap-1">
              <FieldLabel htmlFor={promptsId}>Include prompts</FieldLabel>
              <FieldDescription id={`${promptsId}-help`}>
                Each agent step&apos;s instructions and input, and approvers&apos; comments. Prompts
                in a public repo can be read by anyone.
              </FieldDescription>
            </div>
          </Field>
          <p className="text-meta text-foreground-secondary" aria-live="polite">
            {save.isPending ? "Saving…" : save.isSuccess ? "Saved" : ""}
          </p>
          {save.isError ? (
            <Alert variant="destructive">
              <AlertDescription>{failure(save.error)}</AlertDescription>
            </Alert>
          ) : null}
        </div>
      )}
    </ConnectionCard>
  );
}
