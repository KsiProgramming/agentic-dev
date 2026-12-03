"use client";

import { CircleAlertIcon, CircleCheckIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";

import { GoalSheet } from "@/architect/goal-sheet";
import { PageHeader } from "@/components/page-header";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { NewRunSheet } from "@/runs/new-run/new-run-sheet";
import { useReadiness } from "@/runs/new-run/readiness";
import { installResult } from "@/settings/github-connection";
import { connectResult } from "@/settings/jira-connection";
import { useWorkflowFromTemplate } from "@/workflows/api";
import { NewWorkflowSheet } from "@/workflows/new-workflow";
import { useWorkspaceId } from "@/workspace";

import { TemplateGallery } from "./template-gallery";
import { isWorkspaceTemplate, WorkspaceTemplateSheet } from "./workspace-template-sheet";

/**
 * The start screen: a blank canvas and the template gallery, the "New run" sheet of the template
 * named by `?template=`, the new workflow sheet with `?blank=1` (5.8) and the goal sheet with `?describe=1` (9.4). GitHub's install comes back here with `&github=connected|error` when it was
 * started from the sheet, and Atlassian's consent with `&jira=connected|error` (7.2); `reason` belongs to whichever
 * of the two is in the URL.
 */
export function TemplatesView({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const readiness = useReadiness({ workspaceId, baseUrl });
  const templateId = searchParams.get("template");
  const blank = searchParams.get("blank") === "1";
  const describe = searchParams.get("describe") === "1";
  const reason = searchParams.get("reason") ?? undefined;
  const githubBanner = installResult(searchParams.get("github") ?? undefined, reason);
  const banner = githubBanner ?? connectResult(searchParams.get("jira") ?? undefined, reason);

  const open = (id: string) =>
    router.replace(`${pathname}?template=${encodeURIComponent(id)}`, { scroll: false });
  const close = () => router.replace(pathname, { scroll: false });
  const openBlank = () => router.replace(`${pathname}?blank=1`, { scroll: false });
  const openDescribe = () => router.replace(`${pathname}?describe=1`, { scroll: false });
  const fromTemplate = useWorkflowFromTemplate(workspaceId, baseUrl);
  const edit = (id: string) =>
    fromTemplate.mutate(id, {
      onSuccess: (workflowId) => router.push(`/workflows/${encodeURIComponent(workflowId)}`),
      onError: (err) => toast.error(err.message),
    });

  return (
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title="Start"
        description="Pick a template, or start from a blank canvas. Every change lands as a pull request you review."
      />
      {banner ? (
        <Alert
          role="status"
          variant={banner.ok ? "default" : "destructive"}
          data-testid={githubBanner ? "github-result" : "jira-result"}
        >
          {banner.ok ? (
            <CircleCheckIcon aria-hidden="true" className="text-status-succeeded" />
          ) : (
            <CircleAlertIcon aria-hidden="true" />
          )}
          <AlertDescription>{banner.text}</AlertDescription>
        </Alert>
      ) : null}
      <TemplateGallery
        readiness={readiness}
        onStart={open}
        onEdit={edit}
        onBlank={openBlank}
        onDescribe={openDescribe}
        editing={fromTemplate.isPending ? (fromTemplate.variables ?? null) : null}
        baseUrl={baseUrl}
        workspaceId={workspaceId}
      />
      <WorkspaceTemplateSheet
        templateId={templateId}
        onClose={close}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
      />
      <NewRunSheet
        open={templateId !== null && !isWorkspaceTemplate(templateId)}
        onOpenChange={(next) => (next ? undefined : close())}
        templateId={templateId}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
      />
      <NewWorkflowSheet
        open={blank}
        onOpenChange={(next) => (next ? undefined : close())}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
      />
      <GoalSheet
        open={describe}
        onOpenChange={(next) => (next ? undefined : close())}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
      />
    </div>
  );
}
