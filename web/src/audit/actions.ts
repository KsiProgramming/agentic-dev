import {
  BadgeCheckIcon,
  BanIcon,
  BookmarkMinusIcon,
  BookmarkPlusIcon,
  CircleCheckIcon,
  CircleSlashIcon,
  CircleXIcon,
  CoinsIcon,
  EraserIcon,
  MessageCircleQuestionIcon,
  EyeOffIcon,
  FileDiffIcon,
  FlagIcon,
  FileSearchIcon,
  FileTextIcon,
  FlaskConicalIcon,
  FilePenIcon,
  FilePlusIcon,
  HistoryIcon,
  FolderPlusIcon,
  GaugeIcon,
  ListChecksIcon,
  MessageSquareIcon,
  MessageSquareOffIcon,
  PackageXIcon,
  PauseIcon,
  PlayIcon,
  PlugIcon,
  PlugZapIcon,
  RotateCcwIcon,
  ServerCogIcon,
  ThumbsUpIcon,
  TimerOffIcon,
  ToggleLeftIcon,
  Trash2Icon,
  UnplugIcon,
  WebhookIcon,
  WrenchIcon,
  ZapIcon,
  type LucideIcon,
  SendHorizontalIcon,
  SparklesIcon,
} from "lucide-react";

import { shortId } from "@/components/display/short-id";
import { formatPrice, formatUsd } from "@/runs/cost";

import type { components } from "@/api/schema";
import { formatAbsolute, repoLabel } from "@/runs/summaries";

/** One entry of `GET /workspaces/{id}/audit`. */
export type AuditEvent = components["schemas"]["AuditEventOut"];
export type AuditPage = components["schemas"]["AuditPage"];
export type AuditAction = AuditEvent["action"];

/** What the filter groups actions by. */
export type AuditCategory = "runs" | "approvals" | "workflows" | "settings";

interface ActionInfo {
  label: string;
  icon: LucideIcon;
  category: AuditCategory;
}

const ACTIONS: Record<AuditAction, ActionInfo> = {
  "run.created": { label: "Run started", icon: PlayIcon, category: "runs" },
  "run.rerun": { label: "Run rerun", icon: RotateCcwIcon, category: "runs" },
  "run.cancel_requested": { label: "Cancel requested", icon: BanIcon, category: "runs" },
  "run.ended": { label: "Run ended", icon: FlagIcon, category: "runs" },
  "repo.created": { label: "Repo created", icon: FolderPlusIcon, category: "runs" },
  "sandbox.remove_requested": {
    label: "Sandbox removal asked",
    icon: Trash2Icon,
    category: "runs",
  },
  "sandbox.removed": { label: "Sandbox removed", icon: PackageXIcon, category: "runs" },
  "gate.approved": { label: "Gate approved", icon: CircleCheckIcon, category: "approvals" },
  "gate.rejected": { label: "Gate rejected", icon: CircleXIcon, category: "approvals" },
  "gate.changes_requested": {
    label: "Changes requested",
    icon: MessageSquareIcon,
    category: "approvals",
  },
  "gate.sent_back_by_checks": {
    label: "Sent back by checks",
    icon: FlaskConicalIcon,
    category: "approvals",
  },
  "gate.sent_back_by_review": {
    label: "Sent back by review",
    icon: FileSearchIcon,
    category: "approvals",
  },
  "gate.findings_sent_back": {
    label: "Findings sent back",
    icon: SendHorizontalIcon,
    category: "approvals",
  },
  "gate.expired": { label: "Gate expired", icon: TimerOffIcon, category: "approvals" },
  "breaker.tripped": { label: "Run paused by a breaker", icon: PauseIcon, category: "approvals" },
  "breaker.resumed": { label: "Run resumed", icon: PlayIcon, category: "approvals" },
  "breaker.cancelled": { label: "Run cancelled at a pause", icon: BanIcon, category: "approvals" },
  "breaker.expired": { label: "Pause expired", icon: TimerOffIcon, category: "approvals" },
  "adaptation.proposed": {
    label: "Change proposed to a run",
    icon: SparklesIcon,
    category: "approvals",
  },
  "adaptation.applied": { label: "Run adapted", icon: CircleCheckIcon, category: "approvals" },
  "adaptation.rejected": {
    label: "Proposed change rejected",
    icon: CircleXIcon,
    category: "approvals",
  },
  "adaptation.expired": { label: "Proposal expired", icon: TimerOffIcon, category: "approvals" },
  "write.not_as_planned": {
    label: "Write not as planned",
    icon: FileDiffIcon,
    category: "approvals",
  },
  "write.plan_stale": {
    label: "Write refused: plan stale",
    icon: CircleSlashIcon,
    category: "approvals",
  },
  "workflow.created": { label: "Workflow created", icon: FilePlusIcon, category: "workflows" },
  "workflow.updated": { label: "Workflow changed", icon: FilePenIcon, category: "workflows" },
  "workflow.restored": { label: "Version restored", icon: HistoryIcon, category: "workflows" },
  "workflow.published": {
    label: "Version published",
    icon: BadgeCheckIcon,
    category: "workflows",
  },
  "workflow.case_added": { label: "Golden case added", icon: FilePlusIcon, category: "workflows" },
  "workflow.case_replaced": {
    label: "Golden case replaced",
    icon: FilePenIcon,
    category: "workflows",
  },
  "workflow.case_deleted": {
    label: "Golden case deleted",
    icon: Trash2Icon,
    category: "workflows",
  },
  "workflow.rubric_changed": { label: "Rubric changed", icon: FilePenIcon, category: "workflows" },
  "workflow.evaluation_started": {
    label: "Evaluation started",
    icon: PlayIcon,
    category: "workflows",
  },
  "workflow.evaluation_ended": {
    label: "Evaluation ended",
    icon: ListChecksIcon,
    category: "workflows",
  },
  "run.rated": { label: "Run rated", icon: ThumbsUpIcon, category: "runs" },
  "run.rating_cleared": { label: "Rating removed", icon: EraserIcon, category: "runs" },
  "run.question_asked": {
    label: "Question asked",
    icon: MessageCircleQuestionIcon,
    category: "runs",
  },
  "template.promoted": {
    label: "Offered as a template",
    icon: BookmarkPlusIcon,
    category: "workflows",
  },
  "template.withdrawn": {
    label: "No longer a template",
    icon: BookmarkMinusIcon,
    category: "workflows",
  },
  "template.hidden": { label: "Template hidden", icon: EyeOffIcon, category: "workflows" },
  "template.published": {
    label: "Published as a template",
    icon: BookmarkPlusIcon,
    category: "workflows",
  },
  "template.unpublished": {
    label: "Template unpublished",
    icon: BookmarkMinusIcon,
    category: "workflows",
  },
  "definition_draft.created": {
    label: "Draft from a file started",
    icon: FileTextIcon,
    category: "workflows",
  },
  "skill.created": { label: "Skill created", icon: SparklesIcon, category: "workflows" },
  "skill.versioned": { label: "Skill version added", icon: FilePlusIcon, category: "workflows" },
  "skill.published": {
    label: "Skill version published",
    icon: BadgeCheckIcon,
    category: "workflows",
  },
  "prompt.captured": { label: "Prompt captured", icon: SparklesIcon, category: "workflows" },
  "prompt.created": { label: "Team prompt created", icon: SparklesIcon, category: "workflows" },
  "prompt.versioned": {
    label: "Team prompt version added",
    icon: FilePlusIcon,
    category: "workflows",
  },
  "prompt.published": {
    label: "Team prompt published",
    icon: CircleCheckIcon,
    category: "workflows",
  },
  "tool_connection.created": {
    label: "Tool connection added",
    icon: PlugIcon,
    category: "settings",
  },
  "tool_connection.secret_set": {
    label: "Tool connection secret set",
    icon: PlugZapIcon,
    category: "settings",
  },
  "tool_connection.listed": {
    label: "Tool connection listed",
    icon: PlugIcon,
    category: "settings",
  },
  "tool_connection.session_opened": {
    label: "MCP explorer opened",
    icon: PlugIcon,
    category: "settings",
  },
  "tool_connection.resource_read": {
    label: "MCP resource read",
    icon: PlugIcon,
    category: "settings",
  },
  "tool_connection.prompt_rendered": {
    label: "MCP prompt rendered",
    icon: PlugIcon,
    category: "settings",
  },
  "tool_connection.tool_tried": {
    label: "MCP tool tried",
    icon: FlaskConicalIcon,
    category: "settings",
  },
  "tool.created": { label: "Tool created", icon: WrenchIcon, category: "workflows" },
  "tool.versioned": { label: "Tool version added", icon: FilePlusIcon, category: "workflows" },
  "tool.published": {
    label: "Tool version published",
    icon: BadgeCheckIcon,
    category: "workflows",
  },
  "tool.tested": { label: "Tool tested", icon: FlaskConicalIcon, category: "workflows" },
  "connection.added": { label: "Connection added", icon: PlugIcon, category: "settings" },
  "connection.removed": { label: "Connection removed", icon: UnplugIcon, category: "settings" },
  "connection.needs_attention": {
    label: "Connection needs attention",
    icon: PlugZapIcon,
    category: "settings",
  },
  "github.review_received": {
    label: "Started from a review",
    icon: MessageSquareIcon,
    category: "runs",
  },
  "github.review_ignored": {
    label: "Review comment not followed up",
    icon: MessageSquareOffIcon,
    category: "runs",
  },
  "jira.site_updated": { label: "Jira site changed", icon: ToggleLeftIcon, category: "settings" },
  "jira.projects_changed": {
    label: "Jira projects changed",
    icon: ListChecksIcon,
    category: "settings",
  },
  "jira.fields_mapped": { label: "Jira fields mapped", icon: ListChecksIcon, category: "settings" },
  "jira.trigger_created": { label: "Jira trigger added", icon: ZapIcon, category: "settings" },
  "jira.trigger_updated": { label: "Jira trigger changed", icon: ZapIcon, category: "settings" },
  "jira.trigger_deleted": { label: "Jira trigger deleted", icon: Trash2Icon, category: "settings" },
  "jira.trigger_fired": { label: "Started from Jira", icon: ZapIcon, category: "runs" },
  "jira.trigger_failed": { label: "Jira trigger not started", icon: CircleXIcon, category: "runs" },
  "jira.webhook_registered": {
    label: "Jira webhook registered",
    icon: WebhookIcon,
    category: "settings",
  },
  "jira.webhook_deleted": {
    label: "Jira webhook removed",
    icon: WebhookIcon,
    category: "settings",
  },
  "jira.webhook_failed": {
    label: "Jira webhook failed",
    icon: WebhookIcon,
    category: "settings",
  },
  "policy.updated": { label: "Run limits changed", icon: GaugeIcon, category: "settings" },
  "pricing.updated": { label: "Prices changed", icon: CoinsIcon, category: "settings" },
  "workspace.settings_changed": {
    label: "Provider settings changed",
    icon: ServerCogIcon,
    category: "settings",
  },
  "workspace.run_record_changed": {
    label: "Run record setting changed",
    icon: FilePenIcon,
    category: "settings",
  },
  "workspace.agent_rules_changed": {
    label: "Workspace rules changed",
    icon: FilePenIcon,
    category: "settings",
  },
  "run_record.pushed": { label: "Run record pushed", icon: FilePlusIcon, category: "runs" },
  "run_record.skipped": { label: "Run record skipped", icon: BanIcon, category: "runs" },
  "run_record.failed": { label: "Run record failed", icon: CircleXIcon, category: "runs" },
};

export const AUDIT_CATEGORIES: readonly { id: AuditCategory; label: string }[] = [
  { id: "runs", label: "Runs" },
  { id: "approvals", label: "Approvals" },
  { id: "workflows", label: "Workflows" },
  { id: "settings", label: "Settings" },
];

/** The actions of a filter category, as `GET /workspaces/{id}/audit` takes them. */
export function actionsOf(category: AuditCategory): AuditAction[] {
  return (Object.keys(ACTIONS) as AuditAction[]).filter((a) => ACTIONS[a].category === category);
}

/** An action's label and icon; an action this page does not know yet shows its name. */
export function actionInfo(action: string): { label: string; icon: LucideIcon | null } {
  const info = (ACTIONS as Record<string, ActionInfo | undefined>)[action];
  return info ?? { label: action, icon: null };
}

// `details` is data written by the API, read defensively: a field of the wrong type is absent.
type Details = AuditEvent["details"];

function text(details: Details, key: string): string | null {
  const value = details[key];
  return typeof value === "string" && value !== "" ? value : null;
}

function count(details: Details, key: string): number {
  const value = details[key];
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function strings(details: Details, key: string): string[] {
  const value = details[key];
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

function record(details: Details, key: string): Details {
  const value = details[key];
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Details)
    : {};
}

const PROVIDERS: Record<string, string> = { claude: "Claude", github: "GitHub", jira: "Jira" };

/** Why a connection needs attention, from the API's fixed reasons. */
const ATTENTION: Record<string, string> = {
  invalid_grant: "Atlassian refused to renew its access",
  unauthorized: "Atlassian no longer accepts its access",
  scopes: "a permission is missing",
};

/** Why a `@<app> fix this` comment started nothing (7.6). */
const REVIEW_IGNORED: Record<string, string> = {
  not_allowed: "the author has no write access",
  no_run: "no run opened this pull request",
  not_enabled: "its workflow does not follow up reviews",
  busy: "a run on it has not ended",
  limit: "it had all its follow-ups",
  pr_closed: "the pull request is closed",
  no_head: "the run pushed nothing to follow up",
  start_failed: "the follow-up could not start",
};

/** "PR #42" from a pull request URL in an entry's details. */
function pullRequest(d: Details): string | null {
  const url = text(d, "pr_url");
  const number = url?.match(/\/pull\/(\d+)$/)?.[1];
  return number ? `PR #${number}` : url;
}

const LIMITS: [key: string, label: string][] = [
  ["agents_alive", "agents alive"],
  ["agents_spawned", "agents spawned"],
  ["max_depth", "nesting depth"],
  ["loop_iterations", "loop iterations"],
  ["feature_passes", "feature passes"],
  ["wall_time_s", "wall time (s)"],
  ["approval_ttl_s", "approval time to live (s)"],
  ["budget_usd", "budget"],
  ["sandbox_ttl_s", "sandbox kept (s)"],
  ["branch_retention_days", "saved commits kept (days)"],
  ["review_rounds", "follow-ups per pull request"],
];

const END_STATUS: Record<string, string> = {
  completed: "Succeeded",
  failed: "Failed",
  cancelled: "Cancelled",
};

function usd(amount: string | null): string | null {
  if (amount === null) return null;
  const n = Number(amount);
  return Number.isFinite(n) ? formatPrice(n) : null;
}

function limit(key: string, value: Details[string] | undefined): string {
  if (value === null || value === undefined) return key === "budget_usd" ? "none" : "default";
  if (key === "budget_usd") return usd(String(value)) ?? String(value);
  return String(value);
}

function plural(n: number, one: string): string {
  return `${n} ${one}${n === 1 ? "" : "s"}`;
}

function join(...parts: (string | null | false)[]): string {
  return parts.filter(Boolean).join(" · ");
}

/** Why a workspace template was withdrawn (`template.withdrawn`'s `reason`), in words. */
const WITHDRAWN: Record<string, string> = {
  hidden: "hidden by a person",
  too_few_runs: "too few runs",
  too_few_completed: "too few of its runs completed",
  too_few_ups: "too few runs rated useful",
  not_more_ups_than_downs: "not more runs rated useful than not useful",
};

/** One line saying what an entry did, as plain text (never HTML). */
/** " with an override: <reason>" of a publication the golden cases refused (17.3). */
function overrideNote(d: Details): string {
  const reason = text(record(d, "gate"), "override_reason");
  return reason ? ` with an override: ${reason}` : "";
}

export function describe(event: AuditEvent): string {
  const d = event.details;
  switch (event.action) {
    case "run.created":
    case "run.rerun": {
      const of = event.action === "run.rerun" ? text(d, "rerun_of") : null;
      const template = text(d, "template_id");
      const repo = text(d, "repo_url");
      const budget = usd(text(d, "budget_usd"));
      return join(
        [
          of ? `Rerun of ${shortId(of)}` : template ? `Started ${template}` : "Started a workflow",
          repo ? `on ${repoLabel(repo)}` : null,
        ]
          .filter(Boolean)
          .join(" "),
        budget && `budget ${budget}`,
      );
    }
    case "run.cancel_requested": {
      const status = text(d, "status");
      return status ? `Asked to cancel while ${status}` : "Asked to cancel";
    }
    case "run.ended": {
      const status = text(d, "status");
      const spent = Number(text(d, "estimated_usd") ?? Number.NaN);
      const cost = Number.isFinite(spent) && spent > 0 ? formatUsd(spent) : null;
      return join(
        status ? (END_STATUS[status] ?? status) : "Ended",
        status === "failed" && text(d, "failure_reason"),
        status === "cancelled" && text(d, "cancel_reason"),
        cost && `${d.cost_complete === false ? "≥ " : ""}${cost}`,
        text(d, "pr_url"),
      );
    }
    case "repo.created": {
      const name = text(d, "full_name");
      const visibility = d.private === true ? "private " : d.private === false ? "public " : "";
      return `Created the ${visibility}repo ${name ?? "of the run"}`;
    }
    case "gate.changes_requested": {
      const comments = count(d, "comments");
      return `Asked for changes at ${event.node_id ?? "a gate"} (${plural(comments, "comment")})`;
    }
    case "gate.sent_back_by_checks": {
      const failed = Array.isArray(d.checks)
        ? d.checks.filter((c): c is string => typeof c === "string")
        : [];
      return join(
        `The checks sent the writer back at ${event.node_id ?? "a gate"}`,
        failed.length > 0 && `${failed.join(" and ")} failed`,
      );
    }
    case "gate.sent_back_by_review": {
      const findings = count(d, "findings");
      return join(
        `The independent review sent the writer back at ${event.node_id ?? "a gate"}`,
        findings > 0 && `${plural(findings, "blocking finding")}`,
      );
    }
    case "gate.findings_sent_back": {
      const findings = count(d, "findings");
      const dismissed = count(d, "dismissed");
      return join(
        `Findings sent back at ${event.node_id ?? "a gate"}`,
        findings > 0 && plural(findings, "finding"),
        dismissed > 0 && `${dismissed} dismissed`,
      );
    }
    case "gate.approved":
    case "gate.rejected": {
      const edited = count(d, "edited_files");
      const comment = text(d, "comment");
      return join(
        `${event.action === "gate.approved" ? "Approved" : "Rejected"} ${event.node_id ?? "a gate"}` +
          (edited > 0 ? ` with edits to ${plural(edited, "file")}` : ""),
        comment && `“${comment}”`,
      );
    }
    case "breaker.tripped": {
      const tool = text(d, "tool");
      return join(
        `A circuit breaker paused ${event.node_id ?? "a step"}: ${text(d, "breaker") ?? "a breaker"} tripped`,
        tool && `on ${tool}`,
      );
    }
    case "breaker.resumed": {
      const comment = text(d, "comment");
      return join(
        `Resumed ${event.node_id ?? "a step"} after a circuit breaker`,
        comment && `“${comment}”`,
      );
    }
    case "breaker.cancelled": {
      const comment = text(d, "comment");
      return join(
        `Cancelled the run paused at ${event.node_id ?? "a step"} by a circuit breaker`,
        comment && `“${comment}”`,
      );
    }
    case "breaker.expired": {
      const at = text(d, "expires_at");
      return join(
        `${event.node_id ?? "A paused step"} was not resumed in time; the run was cancelled`,
        at && `due ${formatAbsolute(at)}`,
      );
    }
    case "adaptation.proposed": {
      return join(
        `The Architect proposed a ${text(d, "class") === "params" ? "parameter tweak" : "structural change"} to ${event.node_id ?? "a step"}`,
        d.auto === true ? "applied on its own" : "waiting for a decision",
      );
    }
    case "adaptation.applied": {
      const source = text(d, "source");
      const how =
        source === "auto"
          ? "on its own (parameter tweak)"
          : source === "autonomous"
            ? "on its own (Autonomous run)"
            : "by a person";
      return join(
        `Applied the Architect's change to ${event.node_id ?? "the run"} ${how}`,
        typeof d.revision === "number" && `revision ${d.revision}`,
      );
    }
    case "adaptation.rejected":
      return `Rejected the Architect's change to ${event.node_id ?? "the run"}`;
    case "adaptation.expired": {
      const at = text(d, "expires_at");
      return join(
        "The Architect's proposal was not decided in time; the run was cancelled",
        at && `due ${formatAbsolute(at)}`,
      );
    }
    case "write.not_as_planned":
    case "write.plan_stale": {
      const tool = text(d, "tool") ?? "A write";
      const fields = strings(d, "fields");
      const where = event.node_id ? ` at ${event.node_id}` : "";
      return join(
        event.action === "write.plan_stale"
          ? `${tool}${where} was refused: what the gate showed no longer held, so nothing was written`
          : `${tool}${where} did not do what the gate showed`,
        fields.length > 0 && `differs in ${fields.join(", ")}`,
      );
    }
    case "gate.expired": {
      const at = text(d, "expires_at");
      return join(
        `${event.node_id ?? "A gate"} expired with no decision; the run was cancelled`,
        at && `due ${formatAbsolute(at)}`,
      );
    }
    case "sandbox.remove_requested": {
      const until = text(d, "kept_until");
      return join(
        "Asked to remove the run's sandbox now",
        until && `it was kept until ${formatAbsolute(until)}`,
      );
    }
    case "sandbox.removed": {
      const until = text(d, "kept_until");
      return join(
        "Removed the run's sandbox; what its writers changed is still saved",
        until && `kept until ${formatAbsolute(until)}`,
      );
    }
    case "workflow.created":
    case "workflow.updated":
    case "workflow.restored":
    case "workflow.published": {
      const workflow = text(d, "workflow_id") ?? "A workflow";
      const version = count(d, "version");
      const at = version > 0 ? ` v${version}` : "";
      if (event.action === "workflow.published") {
        return `Published ${workflow}${at}${overrideNote(d)}`;
      }
      if (event.action === "workflow.created") {
        const source = record(d, "extracted_from");
        const from = typeof source.workflow_id === "string" ? source.workflow_id : null;
        const fromVersion = typeof source.version === "number" ? ` v${source.version}` : "";
        return `Created ${workflow}${at}` + (from ? ` from steps of ${from}${fromVersion}` : "");
      }
      if (event.action === "workflow.restored") {
        const from = count(d, "restored_from");
        return `Restored ${workflow}${from > 0 ? ` v${from}` : ""} as${at || " the latest"}`;
      }
      const ops = count(d, "op_count");
      const edits = ops > 0 ? ` · ${ops} ${ops === 1 ? "edit" : "edits"}` : "";
      return `Changed ${workflow}${at}${edits}`;
    }
    case "run.rated":
    case "run.rating_cleared": {
      const value = text(d, "value");
      const how = value === "up" ? "useful" : value === "down" ? "not useful" : null;
      if (event.action === "run.rated") return how ? `Rated the run ${how}` : "Rated the run";
      return how ? `Removed the "${how}" rating of the run` : "Removed the rating of the run";
    }
    case "run.question_asked": {
      const provider = text(d, "provider");
      const name = provider ? (PROVIDERS[provider] ?? provider) : null;
      return name ? `Asked the run a question (${name})` : "Asked the run a question";
    }
    case "template.promoted":
    case "template.withdrawn":
    case "template.hidden": {
      const workflow = text(d, "workflow_id") ?? "A workflow";
      const version = count(d, "version");
      const which = `${workflow}${version > 0 ? ` v${version}` : ""}`;
      if (event.action === "template.hidden") return `Hid ${which} from the templates`;
      if (event.action === "template.withdrawn") {
        const reason = text(d, "reason");
        return join(
          `${which} is no longer offered as a template`,
          reason && (WITHDRAWN[reason] ?? reason),
        );
      }
      const replaces = count(d, "replaces");
      return `${which} is now offered as a template${replaces > 0 ? ` in place of v${replaces}` : ""}`;
    }
    case "workflow.case_added":
    case "workflow.case_replaced":
    case "workflow.case_deleted": {
      const workflow = text(d, "workflow_id") ?? "a workflow";
      const verb = {
        "workflow.case_added": "Added",
        "workflow.case_replaced": "Replaced",
        "workflow.case_deleted": "Deleted",
      }[event.action];
      const sealed = d.sealed === true ? "sealed " : "";
      return `${verb} ${sealed}golden case ${text(d, "case") ?? ""} of ${workflow}`;
    }
    case "workflow.rubric_changed": {
      const workflow = text(d, "workflow_id") ?? "a workflow";
      return `${d.hash === null ? "Removed" : "Set"} the rubric of ${workflow}`;
    }
    case "workflow.evaluation_started":
    case "workflow.evaluation_ended": {
      const workflow = text(d, "workflow_id") ?? "A workflow";
      const version = count(d, "version");
      const which = `${workflow}${version > 0 ? ` v${version}` : ""}`;
      if (event.action === "workflow.evaluation_started") return `Started evaluating ${which}`;
      const status = text(d, "status");
      return join(`Evaluation of ${which} ended`, status);
    }
    case "template.published":
    case "template.unpublished": {
      const workflow = text(d, "workflow_id") ?? "A workflow";
      const version = count(d, "version");
      const templateVersion = count(d, "template_version");
      const which = `${workflow}${version > 0 ? ` v${version}` : ""}`;
      if (event.action === "template.unpublished") {
        return `Unpublished the template ${which}${templateVersion > 0 ? ` (template version ${templateVersion})` : ""}`;
      }
      const parameters = count(d, "parameters");
      const replaces = count(d, "replaces");
      return join(
        `Published ${which} as a template${templateVersion > 0 ? ` (version ${templateVersion})` : ""}`,
        parameters > 0 ? `${parameters} parameter${parameters === 1 ? "" : "s"}` : "no parameters",
        replaces > 0 ? `replaces v${replaces}` : null,
        overrideNote(d).replace(/^ /, "") || null,
      );
    }
    case "definition_draft.created": {
      const redactions = count(d, "redactions");
      return join(
        `Drafted a ${text(d, "kind") ?? "definition"} from a file`,
        redactions > 0 ? `${redactions} value${redactions === 1 ? "" : "s"} replaced` : null,
      );
    }
    case "skill.created":
    case "skill.versioned":
    case "skill.published": {
      const skill = text(d, "skill_id") ?? "A skill";
      const version = count(d, "version");
      const at = version > 0 ? ` v${version}` : "";
      const files = count(d, "file_count");
      const tools = Array.isArray(d.tools) ? d.tools.length : 0;
      const verb =
        event.action === "skill.created"
          ? "Created"
          : event.action === "skill.versioned"
            ? "Added a version of"
            : "Published";
      return join(
        `${verb} the skill ${skill}${at}`,
        files > 0 ? `${files} file${files === 1 ? "" : "s"}` : null,
        tools > 0 ? `${tools} tool${tools === 1 ? "" : "s"}` : null,
      );
    }
    case "prompt.captured": {
      const from = text(d, "connection_id") ?? "a connection";
      return join(`Captured a prompt from ${from}`, text(d, "code"));
    }
    case "prompt.created":
    case "prompt.versioned":
    case "prompt.published": {
      const id = text(d, "prompt_id") ?? "A prompt";
      const version = count(d, "version");
      const at = version > 0 ? ` v${version}` : "";
      const verb =
        event.action === "prompt.created"
          ? "Created"
          : event.action === "prompt.versioned"
            ? "Added a version of"
            : "Published";
      return `${verb} the team prompt ${id}${at}`;
    }
    case "tool_connection.created": {
      const id = text(d, "connection_id") ?? "A connection";
      return join(
        `Added the tool connection ${id}`,
        text(d, "kind"),
        text(d, "host"),
        text(d, "auth") && `auth: ${text(d, "auth")}`,
      );
    }
    case "tool_connection.secret_set": {
      const hint = text(d, "key_hint");
      return `Set the secret of ${text(d, "connection_id") ?? "a tool connection"}${hint ? ` (····${hint})` : ""}`;
    }
    case "tool_connection.listed": {
      const n = count(d, "count");
      const what = (text(d, "list") ?? "tools").replace("_", " ");
      const one = what.replace(/s$/, "");
      return join(
        `Listed the ${what} of ${text(d, "connection_id") ?? "a tool connection"}`,
        d.ok === false ? (text(d, "code") ?? "failed") : `${n} ${n === 1 ? one : what}`,
        text(d, "host"),
      );
    }
    case "tool_connection.session_opened":
    case "tool_connection.resource_read":
    case "tool_connection.prompt_rendered":
    case "tool_connection.tool_tried": {
      const id = text(d, "connection_id") ?? "a tool connection";
      const named = text(d, "tool") ?? text(d, "prompt");
      const what = {
        "tool_connection.session_opened": `Explored ${id}`,
        "tool_connection.resource_read": `Read a resource of ${id}`,
        "tool_connection.prompt_rendered": `Rendered the prompt ${named ?? ""} of ${id}`,
        "tool_connection.tool_tried": `Tried the tool ${named ?? ""} of ${id}`,
      }[event.action];
      return join(what, d.ok === false ? (text(d, "code") ?? "failed") : null, text(d, "host"));
    }
    case "tool.created":
    case "tool.versioned":
    case "tool.published": {
      const tool = text(d, "tool_id") ?? "A tool";
      const version = count(d, "version");
      const at = version > 0 ? ` v${version}` : "";
      const verb =
        event.action === "tool.created"
          ? "Created"
          : event.action === "tool.versioned"
            ? "Added a version of"
            : "Published";
      return join(
        `${verb} the tool ${tool}${at}`,
        text(d, "host"),
        d.writes === true ? "writes" : null,
      );
    }
    case "tool.tested": {
      const tool = text(d, "tool_id") ?? "A tool";
      const version = count(d, "version");
      const outcome = d.ok === true ? "passed" : (text(d, "code") ?? "failed");
      return join(`Tested the tool ${tool}${version > 0 ? ` v${version}` : ""}`, outcome);
    }
    case "connection.added":
    case "connection.removed": {
      const provider = text(d, "provider");
      const name = (provider && PROVIDERS[provider]) ?? provider ?? "a connection";
      const hint = text(d, "key_hint");
      const account = text(d, "account_login");
      const what = hint ? `${name} key ····${hint}` : account ? `${name} (${account})` : name;
      if (event.action === "connection.removed") return `Removed ${what}`;
      return `${d.replaced === true ? "Replaced" : "Added"} ${what}`;
    }
    case "connection.needs_attention": {
      const provider = text(d, "provider");
      const name = (provider && PROVIDERS[provider]) ?? provider ?? "A connection";
      const reason = text(d, "reason");
      return join(`${name} needs reconnecting`, reason && (ATTENTION[reason] ?? reason));
    }
    case "jira.site_updated": {
      const site = text(d, "site") ?? "a site";
      return `${d.enabled === false ? "Turned off" : "Turned on"} ${site}`;
    }
    case "jira.projects_changed": {
      const site = text(d, "site") ?? "a site";
      const total = count(d, "count");
      const keys = strings(d, "keys");
      if (total === 0) return `No project of ${site} may be used`;
      const more = total - keys.length;
      return join(
        `${plural(total, "project")} of ${site}`,
        keys.length > 0 && `${keys.join(", ")}${more > 0 ? ` and ${more} more` : ""}`,
      );
    }
    case "jira.fields_mapped": {
      const project = text(d, "project") ?? "a project";
      const fields = d.fields;
      const roles =
        fields && typeof fields === "object" && !Array.isArray(fields) ? Object.keys(fields) : [];
      const named = roles.map((r) =>
        r === "acceptance_criteria"
          ? "acceptance criteria"
          : r === "story_points"
            ? "story points"
            : r,
      );
      return named.length > 0 ? `${project}: ${named.join(", ")}` : `${project}: no field mapped`;
    }
    case "jira.trigger_created":
    case "jira.trigger_updated":
    case "jira.trigger_deleted": {
      const project = text(d, "project_key") ?? "a project";
      const value = text(d, "value") ?? "";
      const when = d.on === "label" ? `gets the label ${value}` : `moves to ${value}`;
      return join(
        `When an issue in ${project} ${when}`,
        d.enabled === false && event.action !== "jira.trigger_deleted" && "off",
      );
    }
    case "github.review_received":
      return join(pullRequest(d), text(d, "author") && `by @${text(d, "author")}`);
    case "github.review_ignored": {
      const reason = text(d, "reason");
      return join(pullRequest(d), reason && (REVIEW_IGNORED[reason] ?? reason));
    }
    case "jira.trigger_fired":
      return text(d, "issue_key") ?? "An issue moved";
    case "jira.trigger_failed":
      return join(text(d, "issue_key"), text(d, "reason"));
    case "jira.webhook_registered":
      return join(text(d, "cloud_id"), strings(d, "projects").join(", "));
    case "jira.webhook_deleted":
      return text(d, "cloud_id") ?? "A site";
    case "jira.webhook_failed":
      return join(text(d, "cloud_id"), text(d, "error"));
    case "policy.updated": {
      const before = record(d, "before");
      const after = record(d, "after");
      const changes = LIMITS.filter(([key]) => (before[key] ?? null) !== (after[key] ?? null)).map(
        ([key, label]) => `${label} ${limit(key, before[key])} → ${limit(key, after[key])}`,
      );
      return changes.length > 0 ? changes.join(", ") : "Run limits saved";
    }
    case "pricing.updated": {
      const groups: [string, string[]][] = [
        ["added", strings(d, "added")],
        ["changed", strings(d, "changed")],
        ["removed", strings(d, "removed")],
      ];
      const parts = groups.filter(([, models]) => models.length > 0);
      return parts.length > 0
        ? parts.map(([verb, models]) => `${verb} ${models.join(", ")}`).join("; ")
        : "Prices saved";
    }
    case "workspace.settings_changed": {
      const labels: Record<string, string> = {
        default_provider: "default provider",
        copilot_model: "Copilot model",
        copilot_credit_usd: "AI credit price",
      };
      const changed = strings(d, "changed").map((key) => labels[key] ?? key);
      return changed.length > 0 ? `Changed ${changed.join(", ")}` : "Provider settings saved";
    }
    default:
      return actionInfo(event.action).label;
  }
}
