"use client";

import { GitCompareIcon, RotateCwIcon, SearchXIcon, SendIcon, WorkflowIcon } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { ApiError } from "@/api/errors";
import { RelativeTime } from "@/components/display";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { VersionList } from "@/components/version-list";
import { AgainstSelect } from "@/skills/compare-view";
import { defaultAgainst } from "@/skills/compare";
import { PlainText } from "@/tools/explorer/parts";
import { useWorkspaceId } from "@/workspace";

import { usePromptUses, usePromptVersions, type PromptVersion } from "./api";
import { CaptureSheet } from "./capture-sheet";
import { PromptDiff } from "./diff";
import { PublishPromptDialog } from "./publish";

const TABS = ["contents", "compare", "used-by"] as const;
type Tab = (typeof TABS)[number];

const numberOf = (value: string | null) => (value && /^\d+$/.test(value) ? Number(value) : null);

/** One team prompt (15.9): its versions, the selected one's contents, a comparison and the
 * workflows that use it. The version (`?version=`), tab (`?tab=`) and compared version
 * (`?against=`) live in the URL, as a skill's do. */
export function PromptView({
  promptId,
  workspaceId: given,
  baseUrl,
}: {
  promptId: string;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const workspaceId = useWorkspaceId(given);
  const versions = usePromptVersions(workspaceId, promptId, baseUrl);
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  // The version a capture compares with: a refetch must not restart an open sheet on another.
  const [capturing, setCapturing] = useState<PromptVersion | null>(null);
  const [publishing, setPublishing] = useState(false);

  const title = <span className="font-mono break-all">{promptId}</span>;
  const about = "A team prompt an agent node can take its instructions from.";

  // A failed refetch keeps what is shown (and any open sheet).
  if (versions.isError && !versions.data) {
    const unknown = versions.error instanceof ApiError && versions.error.status === 404;
    return (
      <>
        <PageHeader title={title} description={about} />
        {unknown ? (
          <EmptyState
            icon={SearchXIcon}
            message="Unknown prompt"
            description={`This workspace has no team prompt called ${promptId}.`}
            action={
              <Button asChild variant="outline">
                <Link href="/tools?tab=prompts">Back to prompts</Link>
              </Button>
            }
          />
        ) : (
          <ErrorState message={versions.error.message} onRetry={() => void versions.refetch()} />
        )}
      </>
    );
  }
  const items: PromptVersion[] = versions.data ?? [];
  const latest = items.reduce<PromptVersion | null>(
    (best, v) => (best === null || v.version > best.version ? v : best),
    null,
  );
  const wanted = numberOf(search.get("version"));
  const current = items.find((v) => v.version === wanted) ?? latest;
  if (!current) {
    return (
      <>
        <PageHeader title={title} description={about} />
        <LoadingState rows={5} label="Loading the prompt…" />
      </>
    );
  }
  const tab: Tab = TABS.find((t) => t === search.get("tab")) ?? "contents";
  const against = numberOf(search.get("against"));
  const published = items
    .filter((v) => v.published_at !== null)
    .reduce<number | null>((max, v) => (max === null || v.version > max ? v.version : max), null);

  const go = (patch: { version?: number; tab?: Tab; against?: number }) => {
    const next = new URLSearchParams(search.toString());
    if (patch.version !== undefined) {
      next.set("version", String(patch.version));
      next.delete("against");
    }
    if (patch.tab !== undefined) next.set("tab", patch.tab);
    if (patch.against !== undefined) next.set("against", String(patch.against));
    const query = next.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  };

  return (
    <>
      <PageHeader
        title={title}
        description={`${about} Versions never change: capture again to save a new one.`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" variant="outline" onClick={() => setCapturing(current)}>
              <RotateCwIcon aria-hidden="true" data-icon="inline-start" />
              Capture again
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
              <Contents version={current} />
            </TabsContent>
            <TabsContent value="compare">
              <Compare
                versions={items}
                selected={current}
                against={against}
                onAgainst={(n) => go({ against: n })}
              />
            </TabsContent>
            <TabsContent value="used-by">
              <UsedBy
                workspaceId={workspaceId}
                baseUrl={baseUrl}
                promptId={promptId}
                published={published}
              />
            </TabsContent>
          </Tabs>
        </section>
      </div>
      <CaptureSheet
        open={capturing !== null}
        onOpenChange={(open) => setCapturing(open ? current : null)}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        connectionId={(capturing ?? current).source.connection}
        promptName={(capturing ?? current).source.prompt}
        base={capturing ?? current}
        onSaved={(version) => go({ version: version.version, tab: "contents" })}
      />
      <PublishPromptDialog
        open={publishing}
        onOpenChange={setPublishing}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        promptId={promptId}
        version={current.version}
        onAlreadyPublished={() => void versions.refetch()}
      />
    </>
  );
}

const heading = "text-caption font-medium text-muted-foreground";

function Contents({ version }: { version: PromptVersion }) {
  const { source } = version;
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <section aria-label="Description" className="flex flex-col gap-1">
        <h3 className={heading}>Description</h3>
        <p className="text-meta break-words">{version.description}</p>
      </section>
      <section aria-label="Source" className="flex flex-col gap-1">
        <h3 className={heading}>Captured from</h3>
        <p className="text-meta break-all text-foreground-secondary">
          Prompt <span className="font-mono text-foreground">{source.prompt}</span> of{" "}
          <Link
            href={`/tools/connections/${encodeURIComponent(source.connection)}`}
            className="font-mono text-foreground hover:underline"
          >
            {source.connection}
          </Link>
          , <RelativeTime iso={source.captured_at} />
        </p>
      </section>
      <section aria-label="Arguments" className="flex flex-col gap-1">
        <h3 className={heading}>Arguments</h3>
        {version.arguments.length === 0 ? (
          <p className="text-meta text-foreground-secondary">This version takes no arguments.</p>
        ) : (
          <ul aria-label="Arguments" className="flex flex-col gap-1">
            {version.arguments.map((arg) => (
              <li key={arg.name} className="flex flex-wrap items-baseline gap-x-2 text-meta">
                <span className="font-mono break-all">{arg.name}</span>
                <span className="text-caption text-muted-foreground">
                  {arg.required ? "Required" : "Optional"}
                </span>
                {arg.description ? (
                  <span className="min-w-0 break-words text-foreground-secondary">
                    {arg.description}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-label="Instructions" className="flex min-w-0 flex-col gap-1">
        <h3 className={heading}>Instructions</h3>
        <PlainText text={version.text} mono />
      </section>
    </div>
  );
}

/** The selected version against another one: the published one, else the one before. */
function Compare({
  versions,
  selected,
  against,
  onAgainst,
}: {
  versions: PromptVersion[];
  selected: PromptVersion;
  against: number | null;
  onAgainst: (version: number) => void;
}) {
  const other = against ?? defaultAgainst(versions, selected.version);
  const before = versions.find((v) => v.version === other && v.version !== selected.version);
  if (!before) {
    return (
      <EmptyState
        icon={GitCompareIcon}
        message="There is no other version to compare with."
        description="Capture the prompt again, then compare the two here."
      />
    );
  }
  return (
    <div className="flex min-w-0 flex-col gap-4" data-testid="compare-view">
      <AgainstSelect
        versions={versions}
        selected={selected.version}
        value={before.version}
        onChange={onAgainst}
      />
      <PromptDiff
        key={`${before.version}-${selected.version}`}
        before={before}
        after={selected}
        beforeName={`v${before.version}`}
        afterName={`v${selected.version}`}
      />
    </div>
  );
}

/** The workflows whose latest version takes instructions from the prompt. */
function UsedBy({
  workspaceId,
  baseUrl,
  promptId,
  published,
}: {
  workspaceId: string;
  baseUrl?: string;
  promptId: string;
  published: number | null;
}) {
  const uses = usePromptUses(workspaceId, promptId, baseUrl);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      {uses.isPending ? (
        <LoadingState label="Loading the workflows…" />
      ) : uses.isError ? (
        <ErrorState message={uses.error.message} onRetry={() => void uses.refetch()} />
      ) : uses.data.length === 0 ? (
        <EmptyState
          icon={WorkflowIcon}
          message="No workflow uses this prompt."
          description="Choose it as an agent's instructions in the builder's side panel."
          action={
            <Button asChild variant="outline">
              <Link href="/workflows">Go to workflows</Link>
            </Button>
          }
        />
      ) : (
        <ul aria-label="Workflows that use it" className="flex flex-col gap-2">
          {uses.data.map((use) => (
            <li key={use.workflow_id}>
              <Card size="sm" className="gap-2 px-3" data-workflow-id={use.workflow_id}>
                <span className="flex flex-wrap items-baseline gap-x-2">
                  <Link
                    href={`/workflows/${encodeURIComponent(use.workflow_id)}`}
                    className="text-meta font-medium text-foreground hover:underline"
                  >
                    {use.name}
                  </Link>
                  <span className="font-mono text-caption break-all text-foreground-secondary">
                    {use.workflow_id} · version {use.latest_version}
                  </span>
                </span>
                <ul aria-label={`Steps of ${use.name}`} className="flex flex-col gap-1">
                  {use.nodes.map((node) => (
                    <li
                      key={node.node_id}
                      className="flex flex-wrap items-baseline gap-x-2 text-meta text-foreground-secondary"
                    >
                      <Link
                        href={`/workflows/${encodeURIComponent(use.workflow_id)}?node=${encodeURIComponent(node.node_id)}`}
                        className="font-mono break-all text-foreground hover:underline"
                      >
                        {node.node_id}
                      </Link>
                      <span className="tabular-nums">v{node.version} pinned</span>
                      {published !== null && node.version < published ? (
                        <span className="tabular-nums">v{published} available</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </Card>
            </li>
          ))}
        </ul>
      )}
      <p className="text-caption text-muted-foreground">
        Only the latest version of each workflow is counted; older versions are not.
      </p>
    </div>
  );
}
