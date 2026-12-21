"use client";

import {
  EllipsisIcon,
  CircleAlertIcon,
  EyeOffIcon,
  LayoutTemplateIcon,
  PencilRulerIcon,
  PlayIcon,
  PlusIcon,
  SparklesIcon,
  SquareDashedIcon,
  Undo2Icon,
} from "lucide-react";
import Link from "next/link";

import { createElement, useState } from "react";
import { toast } from "sonner";

import { useHideTemplate, useTemplates, type Template } from "@/api/queries";
import { Percent, RelativeTime } from "@/components/display";
import { EmptyState, ErrorState } from "@/components/states";
import { useWorkspaceId } from "@/workspace";
import { useUnpublishTemplate } from "@/workflows/api";
import { useEditShare } from "@/workflows/edit-share";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { publishedTemplateIcon, templateIcon } from "@/templates/icons";
import { ConnectionChip } from "@/runs/new-run/connection-chip";
import { REQUIREMENT_LABEL, type Readiness } from "@/runs/new-run/readiness";

/** "Edited 14% over 30 days": how much of what runs of this template wrote people changed at
 * their gates (14.3). Quiet: nothing while loading, on an error or without counted runs. */
function TemplateEditShare({
  templateId,
  workspaceId,
  baseUrl,
}: {
  templateId: string;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const workspace = useWorkspaceId(workspaceId);
  const { data } = useEditShare(workspace, { templateId }, true, baseUrl);
  const share = data?.window.last_30_days;
  if (!share || share.share === null) return null;
  return (
    <p className="text-meta text-foreground-secondary" data-testid="template-edit-share">
      Edited <Percent value={share.share} /> over 30 days
    </p>
  );
}

function TemplateCard({
  template,
  readiness,
  onStart,
  onEdit,
  editing,
  workspaceId,
  baseUrl,
}: {
  workspaceId?: string;
  baseUrl?: string;
  template: Template;
  readiness: Readiness;
  onStart: (id: string) => void;
  onEdit?: (id: string) => void;
  editing: boolean;
}) {
  const headingId = `template-${template.id}`;
  return (
    <Card
      role="article"
      aria-labelledby={headingId}
      data-testid="template-card"
      className="flex flex-col"
    >
      <CardHeader className="flex flex-1 flex-col gap-3">
        <span className="flex size-9 items-center justify-center rounded-md border bg-surface-subtle">
          {createElement(templateIcon(template.id), { "aria-hidden": true, className: "size-4" })}
        </span>
        <CardTitle>
          <h2 id={headingId}>{template.name}</h2>
        </CardTitle>
        <CardDescription>{template.description}</CardDescription>
        <TemplateEditShare templateId={template.id} workspaceId={workspaceId} baseUrl={baseUrl} />
      </CardHeader>
      <CardFooter className="flex flex-wrap items-center justify-between gap-3">
        {template.requires.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-caption font-medium text-muted-foreground">Requires</span>
            {template.requires.map((r) => (
              <ConnectionChip key={r} label={REQUIREMENT_LABEL[r]} state={readiness.state[r]} />
            ))}
          </div>
        ) : (
          <span />
        )}
        <div className="flex flex-wrap items-center gap-2">
          {onEdit ? (
            <Button
              type="button"
              variant="outline"
              disabled={editing}
              onClick={() => onEdit(template.id)}
            >
              <PencilRulerIcon aria-hidden="true" data-icon="inline-start" />
              {editing ? "Opening…" : "Edit in builder"}
              <span className="sr-only"> {template.name}</span>
            </Button>
          ) : null}
          <Button type="button" onClick={() => onStart(template.id)}>
            <PlayIcon aria-hidden="true" data-icon="inline-start" />
            Start
            <span className="sr-only"> {template.name}</span>
          </Button>
        </div>
      </CardFooter>
    </Card>
  );
}

/** Why a workspace template is offered, as the API's evidence says it: "4 of 5 runs completed ·
 * 3 rated useful". The rule that judged it is the engine's; this only words it. */
export function evidenceLine(evidence: NonNullable<Template["evidence"]>): string {
  const parts = [
    `${evidence.completed} of ${evidence.runs} ${evidence.runs === 1 ? "run" : "runs"} completed`,
    `${evidence.ups} rated useful`,
  ];
  if (evidence.downs > 0) parts.push(`${evidence.downs} not useful`);
  return parts.join(" · ");
}

/** A stored workflow version the workspace's runs and ratings promoted (9.9). Starting it opens
 * the workflow run sheet at that version; "⋯" holds Hide, behind a confirmation. */
function WorkspaceTemplateCard({
  template,
  readiness,
  onStart,
  onHide,
  hiding,
  workspaceId,
  baseUrl,
}: {
  template: Template;
  readiness: Readiness;
  onStart: (id: string) => void;
  onHide: (template: Template) => void;
  hiding: boolean;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const [confirming, setConfirming] = useState(false);
  const [unpublishing, setUnpublishing] = useState(false);
  const headingId = `template-${template.id}`;
  const workflow = template.workflow;
  const published = template.origin === "published";
  const unpublish = useUnpublishTemplate(workspaceId ?? "", workflow?.id ?? "", baseUrl);
  const icon = published ? publishedTemplateIcon(template.icon) : templateIcon(template.id);
  return (
    <Card
      role="article"
      aria-labelledby={headingId}
      data-testid="workspace-template-card"
      className="flex flex-col"
    >
      <CardHeader className="flex flex-1 flex-col gap-3">
        <div className="flex items-start justify-between gap-3">
          <span className="flex size-9 items-center justify-center rounded-md border bg-surface-subtle">
            {createElement(icon, { "aria-hidden": true, className: "size-4" })}
          </span>
          {/* Not modal: a modal menu hides the page with `aria-hidden` while it stays focusable. */}
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                aria-label={`More actions for ${template.name}`}
              >
                <EllipsisIcon aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {published && workflow ? (
                <>
                  <DropdownMenuItem asChild>
                    <Link
                      href={`/workflows/${encodeURIComponent(workflow.id)}?version=${workflow.version}`}
                    >
                      <PencilRulerIcon aria-hidden="true" />
                      Edit in builder
                    </Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem onSelect={() => setUnpublishing(true)}>
                    <Undo2Icon aria-hidden="true" />
                    Unpublish
                  </DropdownMenuItem>
                </>
              ) : (
                <DropdownMenuItem onSelect={() => setConfirming(true)}>
                  <EyeOffIcon aria-hidden="true" />
                  Hide
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <CardTitle>
          <h3 id={headingId}>{template.name}</h3>
        </CardTitle>
        {template.description ? <CardDescription>{template.description}</CardDescription> : null}
        {workflow ? (
          <p className="font-mono text-meta [overflow-wrap:anywhere] text-foreground-secondary">
            {workflow.id} · version {workflow.version}
          </p>
        ) : null}
        {template.evidence && template.evidence.runs > 0 ? (
          <p data-testid="template-evidence" className="text-meta text-foreground-secondary">
            {evidenceLine(template.evidence)}
          </p>
        ) : published && template.published_at ? (
          <p data-testid="template-published" className="text-meta text-foreground-secondary">
            <RelativeTime iso={template.published_at} prefix="Published " focusable={false} />
          </p>
        ) : null}
      </CardHeader>
      <CardFooter className="flex flex-wrap items-center justify-between gap-3">
        {template.requires.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-caption font-medium text-muted-foreground">Requires</span>
            {template.requires.map((r) => (
              <ConnectionChip key={r} label={REQUIREMENT_LABEL[r]} state={readiness.state[r]} />
            ))}
          </div>
        ) : (
          <span />
        )}
        <Button type="button" onClick={() => onStart(template.id)}>
          <PlayIcon aria-hidden="true" data-icon="inline-start" />
          Start
          <span className="sr-only"> {template.name}</span>
        </Button>
      </CardFooter>
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Hide this template?</AlertDialogTitle>
            <AlertDialogDescription>
              {template.name} (version {workflow?.version}) stops being offered here and to the
              Architect. The workflow stays under Workflows, and a newer version that earns its
              place is offered again.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={hiding}
              onClick={() => onHide(template)}
            >
              Hide
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={unpublishing}
        onOpenChange={(next) => {
          setUnpublishing(next);
          if (!next) unpublish.reset();
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Unpublish this template?</AlertDialogTitle>
            <AlertDialogDescription>
              {template.name} leaves the gallery and the Architect. The workflow and its versions
              are untouched.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {unpublish.isError ? (
            <Alert variant="destructive">
              <CircleAlertIcon aria-hidden="true" />
              <AlertDescription>{unpublish.error.message}</AlertDescription>
            </Alert>
          ) : null}
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              disabled={unpublish.isPending}
              onClick={(event) => {
                // Stays open on a failure, so the error is read where the action was taken.
                event.preventDefault();
                unpublish.mutate(undefined, {
                  onSuccess: () => {
                    setUnpublishing(false);
                    toast.success(`${template.name} is no longer a template`);
                  },
                });
              }}
            >
              Unpublish
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}

/** Starts a workflow from nothing (5.8): opens the new workflow sheet. */
function BlankCanvasCard({ onCreate }: { onCreate: () => void }) {
  return (
    <Card
      role="article"
      aria-labelledby="template-blank-canvas"
      data-testid="blank-canvas-card"
      className="flex flex-col"
    >
      <CardHeader className="flex flex-1 flex-col gap-3">
        <span className="flex size-9 items-center justify-center rounded-md border border-dashed border-border-strong bg-surface-subtle">
          <SquareDashedIcon aria-hidden="true" className="size-4" />
        </span>
        <CardTitle>
          <h2 id="template-blank-canvas">Blank canvas</h2>
        </CardTitle>
        <CardDescription>Draw your own workflow, one step at a time.</CardDescription>
      </CardHeader>
      <CardFooter className="flex justify-end">
        <Button type="button" variant="outline" onClick={onCreate}>
          <PlusIcon aria-hidden="true" data-icon="inline-start" />
          Create
          <span className="sr-only"> a blank workflow</span>
        </Button>
      </CardFooter>
    </Card>
  );
}

/** Describes a goal in words and lets the Architect draft the workflow (9.4): opens the goal
 * sheet. */
function DescribeGoalCard({ onDescribe }: { onDescribe: () => void }) {
  return (
    <Card
      role="article"
      aria-labelledby="template-describe-goal"
      data-testid="describe-goal-card"
      className="flex flex-col"
    >
      <CardHeader className="flex flex-1 flex-col gap-3">
        <span className="flex size-9 items-center justify-center rounded-md border bg-surface-subtle">
          <SparklesIcon aria-hidden="true" className="size-4" />
        </span>
        <CardTitle>
          <h2 id="template-describe-goal">Describe a goal</h2>
        </CardTitle>
        <CardDescription>
          Say what you want in a few words. The Architect drafts a workflow, and you read it before
          anything is saved.
        </CardDescription>
      </CardHeader>
      <CardFooter className="flex justify-end">
        <Button type="button" variant="outline" onClick={onDescribe}>
          <SparklesIcon aria-hidden="true" data-icon="inline-start" />
          Describe
          <span className="sr-only"> a goal for the Architect</span>
        </Button>
      </CardFooter>
    </Card>
  );
}

/** The blank canvas card (5.8), then one card per template from `GET /templates`. Starting one opens the "New run" sheet; editing
 * one opens it as a stored workflow in the builder (5.2). */
export function TemplateGallery({
  readiness,
  onStart,
  onEdit,
  onBlank,
  onDescribe,
  editing = null,
  baseUrl,
  workspaceId,
}: {
  readiness: Readiness;
  /** Shows the blank canvas card first, which calls this. */
  onBlank?: () => void;
  /** Shows the "Describe a goal" card (9.4) beside it, which calls this. */
  onDescribe?: () => void;
  onStart: (id: string) => void;
  onEdit?: (id: string) => void;
  /** The template being opened in the builder. */
  editing?: string | null;
  baseUrl?: string;
  /** Lists the workspace's own templates after the built-in ones (9.9). */
  workspaceId?: string;
}) {
  const templates = useTemplates({ baseUrl, workspaceId });
  const hide = useHideTemplate(workspaceId ?? "", baseUrl);
  const hideTemplate = (template: Template) => {
    if (!template.workflow) return;
    hide.mutate(
      { workflowId: template.workflow.id, version: template.workflow.version },
      {
        onSuccess: () => toast.success(`${template.name} is no longer offered as a template`),
        onError: (err) => toast.error(err.message),
      },
    );
  };

  if (templates.isPending) {
    return (
      <div role="status" className="grid gap-4 md:grid-cols-2">
        <span className="sr-only">Loading templates…</span>
        {[0, 1].map((i) => (
          <Skeleton key={i} aria-hidden="true" className="h-48 rounded-xl" />
        ))}
      </div>
    );
  }
  if (templates.isError) {
    return (
      <ErrorState message={templates.error.message} onRetry={() => void templates.refetch()} />
    );
  }
  if (templates.data.length === 0 && !onBlank) {
    return <EmptyState icon={LayoutTemplateIcon} message="No templates are available yet." />;
  }
  const builtin = templates.data.filter((t) => t.source !== "workspace");
  const own = templates.data.filter((t) => t.source === "workspace");
  return (
    <div className="flex flex-col gap-8">
      <div className="grid gap-4 md:grid-cols-2">
        {onBlank ? <BlankCanvasCard onCreate={onBlank} /> : null}
        {onDescribe ? <DescribeGoalCard onDescribe={onDescribe} /> : null}
        {builtin.map((template) => (
          <TemplateCard
            key={template.id}
            template={template}
            readiness={readiness}
            onStart={onStart}
            onEdit={onEdit}
            editing={editing === template.id}
            workspaceId={workspaceId}
            baseUrl={baseUrl}
          />
        ))}
      </div>
      {own.length > 0 ? (
        <section aria-labelledby="from-your-workspace" className="flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <h2 id="from-your-workspace" className="text-section font-medium">
              From your workspace
            </h2>
            <p className="text-meta text-foreground-secondary">
              Workflows of yours that a person published, or whose runs mostly completed and that
              people rated useful.
            </p>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            {own.map((template) => (
              <WorkspaceTemplateCard
                key={template.id}
                template={template}
                readiness={readiness}
                onStart={onStart}
                onHide={hideTemplate}
                hiding={hide.isPending}
                workspaceId={workspaceId}
                baseUrl={baseUrl}
              />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
