"use client";

import { BookOpenIcon, PencilIcon, SparklesIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import { DraftActivity } from "@/architect/draft-activity";
import {
  Duration,
  IdChip,
  Money,
  StatStrip,
  StatTile,
  TokenCount,
  TruncatedPath,
} from "@/components/display";
import { UntrustedMarkdown } from "@/components/markdown";
import { PageHeader } from "@/components/page-header";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import { StatusBadge } from "@/components/status-badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { EditSheet } from "@/skills/edit-sheet";
import { skillHref } from "@/skills/links";
import { DefinitionSheet, type ToolPrefill } from "@/tools/definition-form";
import { toolHref } from "@/tools/tools-list";
import { useWorkspaceId } from "@/workspace";

import {
  isLive,
  useDefinition,
  useDefinitionEvents,
  useDefinitionFile,
  type Definition,
  type DraftedSkill,
  type DraftedTool,
} from "./api";
import { CancelDefinitionButton } from "./cancel-button";
import { DefinitionDraftSheet } from "./draft-sheet";
import { sectionName, sectionTitles } from "./sections";
import {
  NOT_DRAFTED_REASON,
  badgeOfDefinition,
  draftHref,
  outcomeText,
  usageOfDraft,
} from "./status";

/** The rounds the agent gets to hand in a draft that passes the checks. */
const MAX_ROUNDS = 3;

type Titles = Record<string, string>;

function Section({
  title,
  count,
  children,
}: {
  title: string;
  count?: number;
  children: ReactNode;
}) {
  return (
    <section className="overflow-hidden rounded-lg border bg-card">
      <h2 className="flex items-baseline gap-2 border-b bg-surface-subtle px-4 py-3 text-section font-semibold">
        {title}
        {count !== undefined ? (
          <span className="text-meta font-normal text-muted-foreground tabular-nums">{count}</span>
        ) : null}
      </h2>
      <div className="px-4 py-2">{children}</div>
    </section>
  );
}

/** The sections of the file an item cites, by number and title. */
function Cited({ ids, titles }: { ids: string[] | undefined; titles: Titles }) {
  if (!ids || ids.length === 0) return null;
  return (
    <p className="text-caption break-words text-foreground-secondary">
      From {ids.map((id) => sectionName(id, titles)).join(", ")}
    </p>
  );
}

/** What the agent drafted a tool as, for the form. */
export function prefillOf(draftId: string, tool: DraftedTool, titles: Titles): ToolPrefill {
  return {
    id: tool.id,
    connectionId: tool.connection?.id ?? "",
    remoteTool: "",
    description: tool.description,
    path: tool.connection?.path ?? tool.path,
    timeoutS: tool.timeout_s,
    inputSchema: tool.input_schema,
    outputSchema: tool.output_schema ?? null,
    file: {
      from: { draft_id: draftId, item: tool.id },
      baseUrl: tool.base_url ?? "",
      path: tool.path,
      saidAbout: tool.said_about ?? [],
      notFound: tool.fields_not_in_file ?? [],
      titles,
    },
  };
}

function ToolItems({
  draft,
  titles,
  onOpen,
}: {
  draft: Definition;
  titles: Titles;
  onOpen: (tool: DraftedTool) => void;
}) {
  const set = draft.tools;
  if (!set) return null;
  const others = set.not_drafted.length + set.rejected.length;
  return (
    <>
      {set.tools.length > 0 ? (
        <Section title="Drafted tools" count={set.tools.length}>
          <ul aria-label="Drafted tools" className="flex flex-col divide-y divide-divider">
            {set.tools.map((tool) => {
              const saved = draft.saved[tool.id];
              return (
                <li
                  key={tool.id}
                  data-testid="drafted-tool"
                  className="flex flex-col gap-2 py-3 md:flex-row md:items-start md:justify-between"
                >
                  <div className="flex min-w-0 flex-col gap-1">
                    <span className="font-mono text-meta font-medium break-all">
                      custom.{tool.id}
                    </span>
                    <span className="font-mono text-caption break-all text-foreground-secondary">
                      {tool.method} {tool.path}
                    </span>
                    <p className="max-w-prose text-meta break-words text-foreground-secondary">
                      {tool.description}
                    </p>
                    <Cited ids={tool.sections} titles={titles} />
                  </div>
                  {saved ? (
                    <p className="shrink-0 text-meta text-foreground-secondary">
                      Saved as{" "}
                      <Link
                        href={toolHref(saved.id)}
                        className="font-mono text-foreground underline"
                      >
                        custom.{saved.id}
                      </Link>
                      , version <span className="tabular-nums">{saved.version}</span>
                    </p>
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="self-start"
                      aria-label={`Open in form: custom.${tool.id}`}
                      onClick={() => onOpen(tool)}
                    >
                      <PencilIcon aria-hidden="true" data-icon="inline-start" />
                      Open in form
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        </Section>
      ) : null}
      {others > 0 ? (
        <Section title="Cannot be a tool" count={others}>
          <ul aria-label="Cannot be a tool" className="flex flex-col divide-y divide-divider">
            {set.not_drafted.map((item, i) => (
              <li key={`n${i}`} className="flex flex-col gap-1 py-3">
                <span className="font-mono text-meta break-all">
                  {item.method} {item.path || item.title}
                </span>
                <p className="max-w-prose text-meta text-foreground-secondary">
                  {NOT_DRAFTED_REASON[item.reason]}
                </p>
                <Cited ids={item.sections} titles={titles} />
              </li>
            ))}
            {set.rejected.map((item, i) => (
              <li key={`r${i}`} className="flex flex-col gap-1 py-3">
                <span className="font-mono text-meta break-all">
                  {item.method} {item.path || item.id}
                </span>
                {item.problems.map((p, at) => (
                  <p
                    key={at}
                    className="max-w-prose text-meta break-words text-foreground-secondary"
                  >
                    <span className="font-mono">{p.field}</span>: {p.message}
                  </p>
                ))}
              </li>
            ))}
          </ul>
        </Section>
      ) : null}
    </>
  );
}

function SkillItem({
  draft,
  skill,
  titles,
  onOpen,
}: {
  draft: Definition;
  skill: DraftedSkill;
  titles: Titles;
  onOpen: () => void;
}) {
  const saved = draft.saved.skill;
  return (
    <Section title="Drafted skill">
      <div data-testid="drafted-skill" className="flex min-w-0 flex-col gap-2 py-2">
        <div className="flex flex-col gap-2 md:flex-row md:items-start md:justify-between">
          <div className="flex min-w-0 flex-col gap-1">
            <span className="font-mono text-meta font-medium break-all">{skill.name}</span>
            <p className="max-w-prose text-meta break-words text-foreground-secondary">
              {skill.description}
            </p>
            <Cited ids={skill.sections} titles={titles} />
          </div>
          {saved ? (
            <p className="shrink-0 text-meta text-foreground-secondary">
              Saved as{" "}
              <Link href={skillHref(saved.id)} className="font-mono text-foreground underline">
                {saved.id}
              </Link>
              , version <span className="tabular-nums">{saved.version}</span>
            </p>
          ) : (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="self-start"
              onClick={onOpen}
            >
              <PencilIcon aria-hidden="true" data-icon="inline-start" />
              Open in form
            </Button>
          )}
        </div>
        {skill.tools && skill.tools.length > 0 ? (
          <p className="flex flex-wrap items-center gap-1.5">
            <span className="text-caption font-medium text-muted-foreground">Tools it needs</span>
            {skill.tools.map((name) => (
              <Badge key={name} variant="outline" className="font-mono text-foreground">
                {name}
              </Badge>
            ))}
          </p>
        ) : null}
        <div className="max-h-96 min-w-0 overflow-auto rounded-md border p-3">
          <UntrustedMarkdown text={skill.body} htmlAsText />
        </div>
      </div>
    </Section>
  );
}

function FileDisclosure({ name, text }: { name: string; text: string }) {
  return (
    <section className="overflow-hidden rounded-lg border bg-card" data-testid="definition-file">
      <Collapsible>
        <h2 className="bg-surface-subtle text-section font-semibold">
          <CollapsibleTrigger asChild>
            <Button
              type="button"
              variant="ghost"
              className="h-auto w-full justify-start gap-2 rounded-none px-4 py-3 text-section font-semibold hover:bg-transparent"
            >
              The file
              <span className="min-w-0 truncate font-mono text-meta font-normal text-muted-foreground">
                {name}
              </span>
            </Button>
          </CollapsibleTrigger>
        </h2>
        <CollapsibleContent className="border-t px-4 py-3">
          {/* Comments and raw HTML are shown as text: the agent read them too. */}
          <UntrustedMarkdown text={text} htmlAsText />
        </CollapsibleContent>
      </Collapsible>
    </section>
  );
}

/**
 * One draft made from a file (15.5): its status, cost and duration, what was drafted (opened in
 * the usual forms and saved by a person), what cannot be a tool, the agent's activity and the
 * file. Everything from the file or the agent is shown as text or sanitised Markdown.
 */
export function DefinitionDraftView({
  draftId,
  workspaceId: given,
  baseUrl,
}: {
  draftId: string;
  workspaceId?: string;
  baseUrl?: string;
}) {
  const workspaceId = useWorkspaceId(given);
  const router = useRouter();
  const query = useDefinition(workspaceId, draftId, baseUrl);
  const draft = query.data ?? undefined;
  const events = useDefinitionEvents(workspaceId, draftId, draft?.status, baseUrl);
  const file = useDefinitionFile(workspaceId, draftId, draft !== undefined, baseUrl);
  const [tool, setTool] = useState<DraftedTool | null>(null);
  const [editing, setEditing] = useState(false);
  const [again, setAgain] = useState(false);

  if (query.isPending) return <LoadingState rows={6} label="Loading the draft…" />;
  if (query.isError) {
    return <ErrorState message={query.error.message} onRetry={() => void query.refetch()} />;
  }
  if (!draft || draft.kind === "template") {
    return (
      <EmptyState
        icon={SparklesIcon}
        message="There is no such draft."
        description="It may belong to another workspace."
        action={
          <Button asChild>
            <Link href="/tools">Back to tools</Link>
          </Button>
        }
      />
    );
  }

  const kind = draft.kind;
  const titles = file.data ? sectionTitles(file.data.text, file.data.name) : {};
  const badge = badgeOfDefinition(draft.status, draft.failure);
  const live = isLive(draft.status);
  const usage = draft.usage;
  const outcome = outcomeText(draft);
  const redactions = draft.file.redactions;

  return (
    <div className="flex w-full flex-col gap-6">
      <PageHeader
        title={
          <span className="break-all">
            {kind === "tool" ? "Tools" : "Skill"} from {draft.file.name}
          </span>
        }
        aside={<StatusBadge status={badge.status} label={badge.label} />}
        icon={kind === "skill" ? <BookOpenIcon /> : <SparklesIcon />}
        description={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {draft.file.source === "repo" && draft.file.path ? (
              <span className="flex min-w-0 items-center gap-2">
                <span className="font-mono">{draft.file.repo}</span>
                <TruncatedPath path={draft.file.path} />
              </span>
            ) : (
              <span>Uploaded file</span>
            )}
            {draft.note ? <span className="break-words">“{draft.note}”</span> : null}
            <IdChip id={draft.id} label="draft id" />
          </span>
        }
        actions={
          live ? (
            <CancelDefinitionButton workspaceId={workspaceId} draft={draft} baseUrl={baseUrl} />
          ) : (
            <Button type="button" variant="outline" size="sm" onClick={() => setAgain(true)}>
              <SparklesIcon aria-hidden="true" data-icon="inline-start" />
              {draft.status === "ready" ? "Draft another file" : "Try again"}
            </Button>
          )
        }
      />
      <StatStrip columns={4} label="Draft">
        <StatTile
          label="Rounds"
          value={usage ? `${usage.rounds} of ${MAX_ROUNDS}` : "—"}
          secondary="Submissions the platform checked"
        />
        <StatTile label="Duration" value={<Duration ms={usage ? usage.seconds * 1000 : null} />} />
        <StatTile
          label="Tokens"
          value={usage ? <TokenCount value={usage.input_tokens} label="in" /> : "—"}
          secondary={usage ? <TokenCount value={usage.output_tokens} label="out" /> : "None yet"}
        />
        <StatTile
          label="Cost"
          value={usage ? <Money usage={usageOfDraft(usage)} /> : "—"}
          secondary={usage?.models.join(", ") || "No model calls yet"}
        />
      </StatStrip>
      {redactions > 0 ? (
        <Alert role="status" data-testid="redactions">
          <AlertDescription>
            {redactions === 1
              ? "1 token-shaped value was"
              : `${redactions} token-shaped values were`}{" "}
            replaced before the file was stored or sent to a model.
          </AlertDescription>
        </Alert>
      ) : null}
      {outcome ? (
        <Alert variant="destructive" data-testid="definition-outcome">
          <AlertDescription>{outcome}</AlertDescription>
        </Alert>
      ) : null}
      {live ? (
        <p role="status" className="text-meta text-foreground-secondary">
          {draft.status === "queued"
            ? "Waiting for a worker to pick the draft up…"
            : "The agent is reading the file. This page updates as it works."}
        </p>
      ) : null}
      {file.isError ? (
        <ErrorState message={file.error.message} onRetry={() => void file.refetch()} />
      ) : null}
      <ToolItems draft={draft} titles={titles} onOpen={setTool} />
      {draft.skill ? (
        <SkillItem
          draft={draft}
          skill={draft.skill}
          titles={titles}
          onOpen={() => setEditing(true)}
        />
      ) : null}
      <Section title="Activity" count={events.data?.length}>
        {events.isError ? (
          <ErrorState message={events.error.message} onRetry={() => void events.refetch()} />
        ) : events.isPending ? (
          <LoadingState rows={3} label="Loading the activity…" />
        ) : events.data.length === 0 ? (
          <EmptyState
            icon={SparklesIcon}
            message="Nothing yet."
            description="The agent's calls show here as it works."
          />
        ) : (
          <DraftActivity events={events.data} agent="The agent" />
        )}
      </Section>
      {file.data ? <FileDisclosure name={file.data.name} text={file.data.text} /> : null}

      {tool ? (
        <DefinitionSheet
          open
          onOpenChange={(open) => (open ? undefined : setTool(null))}
          title={`Tool from ${draft.file.name}`}
          description="Check what was drafted and answer the safety questions. Saving stores a draft version."
          mode={{ kind: "new", prefill: prefillOf(draft.id, tool, titles) }}
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          onSaved={() => setTool(null)}
        />
      ) : null}
      {draft.skill ? (
        <EditSheet
          open={editing}
          onOpenChange={setEditing}
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          drafted={{ skill: draft.skill, from: { draft_id: draft.id, item: "skill" } }}
          onSaved={() => undefined}
        />
      ) : null}
      <DefinitionDraftSheet
        open={again}
        onOpenChange={setAgain}
        kind={kind}
        workspaceId={workspaceId}
        baseUrl={baseUrl}
        onStarted={(next) => {
          setAgain(false);
          router.push(draftHref(next.kind, next.id));
        }}
        onImport={kind === "skill" ? () => router.push("/skills?import=1") : undefined}
      />
    </div>
  );
}
