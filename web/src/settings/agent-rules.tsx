"use client";

import { LoaderCircleIcon, ScrollTextIcon } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";

import { failure } from "@/api/errors";
import { useAgentRules, useSaveAgentRules } from "@/api/queries";
import { ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import { numberFormat } from "@/lib/locale";
import { useWorkspaceId } from "@/workspace";

import { ConnectionCard } from "./connection-card";

/** The most characters the API accepts. */
export const AGENT_RULES_MAX = 8000;

const PURPOSE =
  "Instructions every agent of this workspace's runs is told, before the run's task: house style, tools to prefer, things never to do. A repository's own rule files come after them.";

/** Characters as the API counts them (code points, not UTF-16 units). */
const length = (text: string) => [...text].length;

/**
 * Settings › Integrations: the workspace's rules (15.1), one text every agent is told. Saved text
 * is shown in the textarea as plain text, never as markup. Blank means no rules. Save is off
 * while the text is unchanged or over the cap.
 */
export function AgentRulesCard({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const rules = useAgentRules({ workspaceId, baseUrl });
  const save = useSaveAgentRules({ workspaceId, baseUrl });
  const fieldId = useId();
  // The edit is kept with the saved text it started from: once that changes (a save, a retry),
  // the saved text shows again.
  const [draft, setDraft] = useState<{ from: string; text: string } | null>(null);

  const saved = rules.data?.text ?? "";
  const text = draft && draft.from === saved ? draft.text : saved;
  const count = length(text);
  const over = count > AGENT_RULES_MAX;
  const unchanged = text.trim() === saved.trim();

  return (
    <ConnectionCard
      icon={ScrollTextIcon}
      title="Workspace rules"
      purpose={PURPOSE}
      testId="agent-rules-card"
    >
      {rules.isPending ? (
        <LoadingState rows={3} label="Loading the workspace rules…" />
      ) : rules.isError ? (
        <ErrorState message={rules.error.message} onRetry={() => void rules.refetch()} />
      ) : (
        <form
          className="flex flex-col gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (over || unchanged) return;
            save.mutate(
              { text },
              { onSuccess: () => toast.success("Workspace rules saved. New runs get them.") },
            );
          }}
        >
          <Field>
            <FieldLabel htmlFor={fieldId}>Rules</FieldLabel>
            <Textarea
              id={fieldId}
              value={text}
              rows={6}
              placeholder="For example: Write documentation in British English."
              aria-invalid={over || undefined}
              aria-describedby={`${fieldId}-count`}
              onChange={(event) => setDraft({ from: saved, text: event.target.value })}
            />
            <FieldDescription
              id={`${fieldId}-count`}
              className={over ? "text-status-failed" : undefined}
            >
              <span data-testid="agent-rules-count" className="tabular-nums">
                {numberFormat().format(count)} / {numberFormat().format(AGENT_RULES_MAX)}
              </span>
              {over ? " · Too long: shorten it to save." : null}
            </FieldDescription>
          </Field>
          {save.isError ? (
            <Alert variant="destructive">
              <AlertDescription>{failure(save.error)}</AlertDescription>
            </Alert>
          ) : null}
          <div>
            <Button type="submit" disabled={over || unchanged || save.isPending}>
              {save.isPending ? (
                <LoaderCircleIcon
                  aria-hidden="true"
                  data-icon="inline-start"
                  className="motion-safe:animate-spin"
                />
              ) : null}
              Save
            </Button>
          </div>
        </form>
      )}
    </ConnectionCard>
  );
}
