"use client";

import { PencilIcon, SearchXIcon, SendIcon, UploadIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { ApiError } from "@/api/errors";
import { RelativeTime } from "@/components/display";
import { PageHeader } from "@/components/page-header";
import { PublishDialog } from "@/components/publish-dialog";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { VersionList } from "@/components/version-list";
import { useWorkspaceId } from "@/workspace";

import { usePublishSkill, useSkillVersions, type SkillVersion } from "./api";
import { CompareView } from "./compare-view";
import { Contents } from "./contents";
import { EditSheet } from "./edit-sheet";
import { ImportSheet } from "./import-sheet";
import { UsedBy } from "./used-by";

const TABS = ["contents", "compare", "used-by"] as const;
type Tab = (typeof TABS)[number];

const numberOf = (value: string | null) => (value && /^\d+$/.test(value) ? Number(value) : null);

/** One skill (15.6): its versions, the selected one's contents, a comparison and the workflows
 * that use it. The version (`?version=`), tab (`?tab=`) and compared version (`?against=`) live
 * in the URL. */
export function SkillView({
  skillId,
  workspaceId: given,
  baseUrl,
}: {
  skillId: string;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const workspaceId = useWorkspaceId(given);
  const versions = useSkillVersions(workspaceId, skillId, baseUrl);
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // The version an edit started from: a refetch must not restart an open form on a newer one.
  const [editing, setEditing] = useState<SkillVersion | null>(null);
  const [importing, setImporting] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const publish = usePublishSkill(workspaceId, skillId, baseUrl);

  const title = <span className="font-mono break-all">{skillId}</span>;
  const about = "A skill your agents load when a task matches.";

  // A failed refetch keeps what is shown (and any open sheet).
  if (versions.isError && !versions.data) {
    const unknown = versions.error instanceof ApiError && versions.error.status === 404;
    return (
      <>
        <PageHeader title={title} description={about} />
        {unknown ? (
          <EmptyState
            icon={SearchXIcon}
            message="Unknown skill"
            description={`This workspace has no skill called ${skillId}.`}
            action={
              <Button asChild variant="outline">
                <Link href="/skills">Back to skills</Link>
              </Button>
            }
          />
        ) : (
          <ErrorState message={versions.error.message} onRetry={() => void versions.refetch()} />
        )}
      </>
    );
  }
  const items: SkillVersion[] = versions.data ?? [];
  const latest = items.reduce<SkillVersion | null>(
    (best, v) => (best === null || v.version > best.version ? v : best),
    null,
  );
  const wanted = numberOf(search.get("version"));
  const current = items.find((v) => v.version === wanted) ?? latest;
  if (!current) {
    return (
      <>
        <PageHeader title={title} description={about} />
        <LoadingState rows={5} label="Loading the skill…" />
      </>
    );
  }
  const tab: Tab = TABS.find((t) => t === search.get("tab")) ?? "contents";
  const against = numberOf(search.get("against"));
  const published = items
    .filter((v) => v.published_at !== null)
    .reduce<number | null>((max, v) => (max === null || v.version > max ? v.version : max), null);

  const go = (patch: { version?: number; tab?: Tab; against?: number | null }) => {
    const next = new URLSearchParams(search.toString());
    if (patch.version !== undefined) {
      next.set("version", String(patch.version));
      next.delete("against");
    }
    if (patch.tab !== undefined) next.set("tab", patch.tab);
    if (patch.against !== undefined && patch.against !== null) {
      next.set("against", String(patch.against));
    }
    const query = next.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  };
  const show = (version: SkillVersion) => go({ version: version.version, tab: "contents" });

  return (
    <>
      <PageHeader
        title={title}
        description={`${about} Versions never change: edit by saving a new one.`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" variant="outline" onClick={() => setEditing(current)}>
              <PencilIcon aria-hidden="true" data-icon="inline-start" />
              Edit as new version
            </Button>
            <Button type="button" variant="outline" onClick={() => setImporting(true)}>
              <UploadIcon aria-hidden="true" data-icon="inline-start" />
              Import new version
            </Button>
            <Button
              type="button"
              disabled={current.published_at !== null}
              onClick={() => setPublishing(true)}
            >
              <SendIcon aria-hidden="true" data-icon="inline-start" />
              Publish
            </Button>
          </div>
        }
      />
      <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <section aria-labelledby="versions-title" className="flex min-w-0 flex-col gap-2">
          <h2 id="versions-title" className="text-caption font-medium text-muted-foreground">
            Versions
          </h2>
          <VersionList
            versions={items}
            selected={current.version}
            onSelect={(version) => go({ version })}
          />
        </section>
        <section aria-label={`Version ${current.version}`} className="flex min-w-0 flex-col gap-4">
          <p className="flex flex-wrap items-center gap-2 text-meta text-foreground-secondary">
            <span className="font-medium text-foreground tabular-nums">v{current.version}</span>
            <Badge variant="outline" className="text-foreground">
              {current.published_at !== null ? "Published" : "Draft"}
            </Badge>
            {current.published_at ? (
              <RelativeTime iso={current.published_at} prefix="Published " />
            ) : null}
            <RelativeTime iso={current.created_at} prefix="Saved " />
          </p>
          <Tabs value={tab} onValueChange={(t) => go({ tab: t as Tab })} className="gap-4">
            <TabsList aria-label="Version">
              <TabsTrigger value="contents">Contents</TabsTrigger>
              <TabsTrigger value="compare">Compare</TabsTrigger>
              <TabsTrigger value="used-by">Used by</TabsTrigger>
            </TabsList>
            <TabsContent value="contents">
              <Contents
                key={current.version}
                workspaceId={workspaceId}
                baseUrl={baseUrl}
                version={current}
              />
            </TabsContent>
            <TabsContent value="compare">
              <CompareView
                workspaceId={workspaceId}
                baseUrl={baseUrl}
                versions={items}
                selected={current.version}
                against={against}
                onAgainst={(n) => go({ against: n })}
              />
            </TabsContent>
            <TabsContent value="used-by">
              <UsedBy
                workspaceId={workspaceId}
                baseUrl={baseUrl}
                skillId={skillId}
                published={published}
              />
            </TabsContent>
          </Tabs>
        </section>
      </div>
      <EditSheet
        open={editing !== null}
        onOpenChange={(open) => setEditing(open ? current : null)}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        from={editing ?? current}
        onSaved={show}
      />
      <ImportSheet
        open={importing}
        onOpenChange={setImporting}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        skillId={skillId}
        onImported={(version) => {
          setImporting(false);
          show(version);
        }}
      />
      <PublishDialog
        open={publishing}
        onOpenChange={setPublishing}
        title={`Publish v${current.version} of ${skillId}?`}
        description="Workflows can attach a published version, and there is no unpublish. Once a skill has a published version, its drafts can no longer be attached."
        confirmLabel={`Publish v${current.version}`}
        pending={publish.isPending}
        publish={async () => {
          await publish.mutateAsync(current.version);
          toast.success(`Published version ${current.version} of ${skillId}`);
        }}
        onAlreadyPublished={() => void versions.refetch()}
      >
        {published !== null && published !== current.version ? (
          <Button
            type="button"
            variant="link"
            className="h-auto self-start p-0"
            onClick={() => {
              setPublishing(false);
              go({ tab: "compare", against: published });
            }}
          >
            Compare with v{published}, the published version
          </Button>
        ) : null}
      </PublishDialog>
    </>
  );
}
