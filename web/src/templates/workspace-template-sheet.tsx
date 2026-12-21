"use client";

import { useTemplates } from "@/api/queries";
import type { WorkflowSpec } from "@/runs/graph/spec-graph";
import { WorkflowRunSheet } from "@/runs/new-run/new-run-sheet";
import { useWorkflowVersion } from "@/workflows/api";

/** The id a workspace template has in the gallery and in `?template=` (9.9). */
const PREFIX = "workspace:";

export const isWorkspaceTemplate = (id: string) => id.startsWith(PREFIX);

/**
 * The workflow run sheet at the version a workspace template is (9.9), opened by `?template=` with
 * a `workspace:<workflow id>` id. A run from it is `POST /runs` with that stored version: the
 * sheet is the one the builder opens, so it asks for the same connections, repo, input and
 * budget. It waits for the version's spec, so it knows which agents name their own provider.
 */
export function WorkspaceTemplateSheet({
  templateId,
  onClose,
  workspaceId,
  baseUrl,
}: {
  templateId: string | null;
  onClose: () => void;
  workspaceId: string;
  baseUrl?: string;
}) {
  const wanted = templateId !== null && isWorkspaceTemplate(templateId) ? templateId : null;
  const templates = useTemplates({ baseUrl, workspaceId });
  const template = wanted ? templates.data?.find((t) => t.id === wanted) : undefined;
  const workflow = template?.workflow ?? null;
  const version = useWorkflowVersion(
    workspaceId,
    workflow?.id ?? "",
    workflow?.version ?? null,
    baseUrl,
  );
  if (!template || !workflow || !version.data) return null;
  return (
    <WorkflowRunSheet
      open
      onOpenChange={(next) => (next ? undefined : onClose())}
      workflow={{
        id: workflow.id,
        version: workflow.version,
        name: template.name,
        requires: template.requires,
        input: template.input ?? null,
        spec: version.data.spec as unknown as WorkflowSpec,
      }}
      parameters={template.origin === "published" ? template.parameters : undefined}
      workspaceId={workspaceId}
      baseUrl={baseUrl}
    />
  );
}
