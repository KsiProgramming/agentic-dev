import { ExternalLinkIcon, FolderGit2Icon } from "lucide-react";
import Link from "next/link";

import { IdChip } from "@/components/display";

import { RerunOf } from "./rerun";

interface Triggered {
  trigger: string;
  rerun_of?: string | null;
  rerun_from?: { node_id: string } | null;
  jira_issue?: { site: string; key: string; url: string } | null;
  pr_review?: { number: number; comment_url: string } | null;
  architect_draft_id?: string | null;
  evaluation?: { workflow_id: string; case: string } | null;
}

/** Whose Copilot a run used (8.2, 8.3): "Copilot of <login>", or "Claude + Copilot of <login>"
 * for a run that mixes them (`mixed`). Nothing for a run on Claude. */
export function CopilotFact({ login, mixed = false }: { login?: string | null; mixed?: boolean }) {
  if (!login) return null;
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5" data-testid="copilot-login">
      <FolderGit2Icon aria-hidden="true" className="size-3.5 shrink-0" />
      <span>{mixed ? "Claude + Copilot of" : "Copilot of"}</span>{" "}
      <span title={login} className="truncate font-mono">
        {login}
      </span>
    </span>
  );
}

/** The providers a run used (8.3) as a quiet fact: nothing for a run that stayed on Claude,
 * "Copilot of <login>" for one on a person's Copilot, "Claude + Copilot of <login>" for a mix.
 * An API from before 8.3 sends no `providers`: only the login says. */
export function ProvidersFact({
  run,
}: {
  run: { copilot_login?: string | null; providers?: readonly string[] };
}) {
  const copilot = run.providers ? run.providers.includes("copilot") : !!run.copilot_login;
  if (!copilot) return null;
  const mixed = (run.providers ?? []).includes("claude");
  if (run.copilot_login) return <CopilotFact login={run.copilot_login} mixed={mixed} />;
  return (
    <span data-testid="copilot-login" className="inline-flex items-center gap-1.5">
      <FolderGit2Icon aria-hidden="true" className="size-3.5 shrink-0" />
      {mixed ? "Claude + Copilot" : "Copilot"}
    </span>
  );
}

/** What started a run, as words: "Manual", "API", "Rerun", "Jira" (7.3), "GitHub" (7.6) or, for
 * a run an Autonomous Architect draft started (9.7), "Architect · draft <id8>". */
export function triggerText(run: Triggered): string {
  if (run.trigger === "manual") return "Manual";
  if (run.trigger === "api") return "API";
  if (run.trigger === "jira") return run.jira_issue ? `Jira · ${run.jira_issue.key}` : "Jira";
  if (run.trigger === "github") {
    return run.pr_review ? `GitHub · PR #${run.pr_review.number} review` : "GitHub";
  }
  if (run.trigger === "architect") {
    return run.architect_draft_id
      ? `Architect · draft ${run.architect_draft_id.slice(0, 8)}`
      : "Architect";
  }
  if (run.trigger === "evaluation") {
    return run.evaluation ? `Evaluation · ${run.evaluation.case}` : "Evaluation";
  }
  return "Rerun";
}

const LINK =
  "relative z-10 inline-flex items-center gap-1 text-foreground-secondary hover:text-foreground hover:underline";

/** What started the run: "Manual", "API", "Rerun of <id>" (a link to it), "Jira · PROJ-12"
 * (the key links to the issue in Jira) or, for a follow-up of a pull request review (7.6),
 * "GitHub · PR #42 review" (linking to the comment that asked) and "Follow-up of <id>". The
 * links sit above a row's stretched link. */
export function RunTrigger({ run }: { run: Triggered }) {
  if (run.trigger === "github") return <ReviewTrigger run={run} />;
  if (run.trigger === "architect") return <ArchitectTrigger run={run} />;
  if (run.rerun_of) {
    return <RerunOf runId={run.rerun_of} fromStep={run.rerun_from?.node_id} />;
  }
  if (run.trigger === "evaluation" && run.evaluation) {
    return (
      <span>
        Evaluation ·{" "}
        <Link
          href={`/workflows/${encodeURIComponent(run.evaluation.workflow_id)}`}
          className={`${LINK} font-mono`}
        >
          {run.evaluation.case}
          <span className="sr-only"> (opens the workflow)</span>
        </Link>
      </span>
    );
  }
  const issue = run.jira_issue;
  if (run.trigger === "jira" && issue) {
    // The URL is built by the API from the site it stored, never taken from a delivery.
    const safe = issue.url.startsWith("https://");
    return (
      <span>
        Jira ·{" "}
        {safe ? (
          <a
            href={issue.url}
            target="_blank"
            rel="noreferrer"
            className="relative z-10 inline-flex items-center gap-1 font-mono text-foreground-secondary hover:text-foreground hover:underline"
          >
            {issue.key}
            <ExternalLinkIcon aria-hidden="true" className="size-3" />
            <span className="sr-only">(opens Jira in a new tab)</span>
          </a>
        ) : (
          <span className="font-mono">{issue.key}</span>
        )}
      </span>
    );
  }
  return <span>{triggerText(run)}</span>;
}

/** "Architect · draft <id8>", the id linking to the draft page: no person reviewed the workflow
 * this run is of, and that is said here, in grey text like every other trigger. */
function ArchitectTrigger({ run }: { run: Triggered }) {
  const id = run.architect_draft_id;
  if (!id) return <span>Architect</span>;
  return (
    <span>
      Architect · draft{" "}
      <Link
        href={`/workflows/drafts/${encodeURIComponent(id)}`}
        className="relative z-10 font-mono text-foreground-secondary hover:text-foreground hover:underline"
      >
        {id.slice(0, 8)}
      </Link>
    </span>
  );
}

function ReviewTrigger({ run }: { run: Triggered }) {
  const review = run.pr_review;
  // The link is the comment's page on github.com, as the API stored it; nothing else is linked.
  const url = review?.comment_url ?? "";
  const safe = url.startsWith("https://github.com/");
  const label = review ? `PR #${review.number} review` : null;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1">
      <span>
        GitHub
        {label ? (
          <>
            {" · "}
            {safe ? (
              <a href={url} target="_blank" rel="noreferrer" className={LINK}>
                {label}
                <ExternalLinkIcon aria-hidden="true" className="size-3" />
                <span className="sr-only">(opens the comment on GitHub in a new tab)</span>
              </a>
            ) : (
              <span>{label}</span>
            )}
          </>
        ) : null}
      </span>
      {run.rerun_of ? (
        <span>
          {" · "}Follow-up of{" "}
          <IdChip
            id={run.rerun_of}
            label="run"
            href={`/runs/${run.rerun_of}`}
            className="relative z-10"
          />
        </span>
      ) : null}
    </span>
  );
}
