"use client";

import { BookOpenTextIcon } from "lucide-react";
import type { ReactNode } from "react";

import { IdChip, StatStrip, StatTile } from "@/components/display";
import { EmptyState, ErrorState, LoadingState } from "@/components/states";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { numberFormat } from "@/lib/locale";
import { LG_UP, useMediaQuery } from "@/lib/use-media-query";

import {
  useRepoProfile,
  type ProfiledModule,
  type RepoProfileFacts,
  type RepoProfileOut,
  type RunProfile,
} from "../use-repo-profile";

/** The checks the platform can run on a module, in words. */
export function moduleChecks(module: ProfiledModule): string {
  const checks: string[] = [];
  if (module.checks.lint.length > 0) checks.push(`lint (${module.checks.lint.join(", ")})`);
  if (module.checks.restore) checks.push("build");
  if (module.checks.test) checks.push(module.checks.coverage ? "tests, coverage" : "tests");
  return checks.length > 0 ? checks.join(" · ") : "none";
}

function moduleStack(module: ProfiledModule): string {
  const parts = [
    module.languages
      .slice(0, 3)
      .map((l) => l.language)
      .join(", "),
    module.package_manager,
    module.test_runner,
    ...module.frameworks,
  ].filter((part): part is string => Boolean(part));
  return parts.length > 0 ? parts.join(" · ") : "—";
}

/**
 * The run's profile of its repository (9.1): the commit, who built it, the counts, the summary
 * and the modules with the checks the platform can run on each. Everything in it is repo content
 * or a model's words, so it is shown as text, never as HTML.
 */
export function RepoProfileSheet({
  workspaceId,
  profile,
  open,
  onOpenChange,
  baseUrl,
}: {
  workspaceId: string;
  /** The run's `repo_profile` event, or `null` when it has none. */
  profile: RunProfile | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  baseUrl?: string;
}) {
  const wide = useMediaQuery(LG_UP);
  const found = useRepoProfile(workspaceId, profile?.repo ?? "", profile?.sha ?? "", {
    enabled: open && profile !== null && profile.status !== "failed",
    baseUrl,
  });

  let body: ReactNode;
  if (profile === null || profile.status === "failed" || (found.isSuccess && found.data === null)) {
    body = (
      <EmptyState
        icon={BookOpenTextIcon}
        message="No profile for this run"
        description={
          profile?.status === "failed"
            ? "The repository could not be profiled; the run went on without it."
            : "This run has no repository profile."
        }
        className="p-4"
      />
    );
  } else if (found.isPending) {
    body = <LoadingState rows={4} label="Loading the repository profile…" className="p-4" />;
  } else if (found.isError) {
    body = (
      <ErrorState
        message={found.error.message}
        onRetry={() => void found.refetch()}
        className="p-4"
      />
    );
  } else if (found.data) {
    body = <ProfileBody stored={found.data} profile={profile} />;
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        className="gap-0 data-[side=bottom]:h-svh data-[side=right]:w-[min(900px,92vw)]! data-[side=right]:max-w-none!"
      >
        <SheetHeader>
          <SheetTitle>Repository profile</SheetTitle>
          <SheetDescription>
            What the platform found in the repository at the commit this run started from.
          </SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>
      </SheetContent>
    </Sheet>
  );
}

function ProfileBody({ stored, profile }: { stored: RepoProfileOut; profile: RunProfile }) {
  const facts = stored.facts as unknown as RepoProfileFacts;
  const number = numberFormat();
  return (
    <div className="flex flex-col gap-4 p-4">
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-meta text-foreground-secondary">
        <span className="flex items-center gap-1.5">
          Commit <IdChip id={stored.sha} label="commit" />
        </span>
        {profile.status === "built" ? (
          <span>Built by this run</span>
        ) : stored.built_by_run_id ? (
          <span className="flex items-center gap-1.5">
            Reused from run{" "}
            <IdChip
              id={stored.built_by_run_id}
              label="run"
              href={`/runs/${stored.built_by_run_id}`}
            />
          </span>
        ) : (
          <span>Reused</span>
        )}
      </p>
      <StatStrip columns={4} label="Repository profile">
        <StatTile label="Modules" value={number.format(facts.modules.length)} />
        <StatTile label="Languages" value={number.format(facts.languages.length)} />
        <StatTile label="Files" value={number.format(facts.files)} />
        <StatTile label="CI files" value={number.format(facts.ci_files.length)} />
      </StatStrip>
      <section aria-labelledby="profile-summary" className="flex flex-col gap-1">
        <h3 id="profile-summary" className="text-caption font-medium text-muted-foreground">
          Summary
        </h3>
        {stored.summary ? (
          <>
            <p className="text-body whitespace-pre-wrap">{stored.summary}</p>
            <p className="text-caption text-foreground-secondary">
              Written by <span className="font-mono">{stored.summary_model ?? "a model"}</span>
            </p>
          </>
        ) : (
          <p className="text-meta text-foreground-secondary">
            {stored.summary_error
              ? "No summary: it could not be written. The next run at this commit tries again."
              : "No summary yet."}
          </p>
        )}
      </section>
      <section aria-labelledby="profile-modules" className="flex flex-col gap-2">
        <h3 id="profile-modules" className="text-caption font-medium text-muted-foreground">
          Modules
        </h3>
        <div className="hidden md:block">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Module</TableHead>
                <TableHead>Stack</TableHead>
                <TableHead>Checks</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {facts.modules.map((m) => (
                <TableRow key={m.path}>
                  <TableCell className="font-mono">
                    {m.path === "." ? "repo root" : m.path}
                  </TableCell>
                  <TableCell className="text-foreground-secondary">{moduleStack(m)}</TableCell>
                  <TableCell className="text-foreground-secondary">{moduleChecks(m)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
        <ul className="flex flex-col gap-2 md:hidden">
          {facts.modules.map((m) => (
            <li key={m.path} className="flex flex-col gap-0.5 rounded-lg border p-3 text-meta">
              <span className="font-mono break-all">{m.path === "." ? "repo root" : m.path}</span>
              <span className="text-foreground-secondary">{moduleStack(m)}</span>
              <span className="text-foreground-secondary">Checks: {moduleChecks(m)}</span>
            </li>
          ))}
        </ul>
        {facts.truncated.modules ? (
          <p className="text-caption text-foreground-secondary">More modules than are listed.</p>
        ) : null}
      </section>
      {facts.rule_files.length > 0 || facts.ci_files.length > 0 ? (
        <p className="text-meta text-foreground-secondary">
          {facts.rule_files.length > 0 ? (
            <span>
              Agent rules: <span className="font-mono">{facts.rule_files.join(", ")}</span>.{" "}
            </span>
          ) : null}
          {facts.ci_files.length > 0 ? (
            <span>
              CI: <span className="font-mono break-all">{facts.ci_files.join(", ")}</span>.
            </span>
          ) : null}
        </p>
      ) : null}
    </div>
  );
}
