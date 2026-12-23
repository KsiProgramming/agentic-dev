"use client";

import { BookOpenIcon, SparklesIcon, UploadIcon } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { DefinitionDraftSheet } from "@/definitions/draft-sheet";
import { DefinitionDraftsList } from "@/definitions/drafts-list";
import { draftHref } from "@/definitions/status";
import { useNow } from "@/runs/use-now";
import { useWorkspaceId } from "@/workspace";

import { useSkills } from "./api";
import { ImportSheet } from "./import-sheet";
import { skillHref } from "./links";
import { SkillsList } from "./skills-list";

/** The Skills section (15.6): the workspace's skills; "Import skill" (also `?import=1`). */
export function SkillsView({
  baseUrl,
  workspaceId: given,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(given);
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const importing = searchParams.get("import") === "1";
  const drafting = searchParams.get("draft") === "1";
  const skills = useSkills(workspaceId, baseUrl);
  const items = skills.data ?? [];
  const now = useNow(60_000, items.length > 0);

  const setImporting = (open: boolean) =>
    router.replace(open ? `${pathname}?import=1` : pathname, { scroll: false });
  const setDrafting = (open: boolean) =>
    router.replace(open ? `${pathname}?draft=1` : pathname, { scroll: false });

  const importButton = (
    <Button type="button" onClick={() => setImporting(true)}>
      <UploadIcon aria-hidden="true" data-icon="inline-start" />
      Import skill
    </Button>
  );

  return (
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title="Skills"
        description="Know-how your agents load when a task matches, written by your team."
        actions={
          <>
            <Button type="button" variant="outline" onClick={() => setDrafting(true)}>
              <SparklesIcon aria-hidden="true" data-icon="inline-start" />
              Draft from a file
            </Button>
            {importButton}
          </>
        }
      />
      {skills.isPending ? (
        <LoadingState rows={4} label="Loading skills…" />
      ) : skills.isError ? (
        <ErrorState message={skills.error.message} onRetry={() => void skills.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={BookOpenIcon}
          message="No skills yet."
          description="Import a SKILL.md or a skill folder, publish it, then attach it to an agent."
          action={importButton}
        />
      ) : (
        <SkillsList skills={items} now={now} />
      )}
      {skills.isSuccess ? (
        <DefinitionDraftsList workspaceId={workspaceId} baseUrl={baseUrl} kind="skill" />
      ) : null}
      <DefinitionDraftSheet
        open={drafting}
        onOpenChange={setDrafting}
        kind="skill"
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        onStarted={(draft) => router.push(draftHref(draft.kind, draft.id))}
        onImport={() => setImporting(true)}
      />
      <ImportSheet
        open={importing}
        onOpenChange={setImporting}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        onImported={(version) => router.push(skillHref(version.skill_id))}
      />
    </div>
  );
}
