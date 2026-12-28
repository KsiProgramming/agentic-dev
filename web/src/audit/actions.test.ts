import { describe, expect, test } from "vitest";

import { actionInfo, actionsOf, describe as describeEvent, type AuditEvent } from "./actions";
import { auditEvent } from "./testing";

function line(overrides: Partial<AuditEvent>): string {
  return describeEvent(auditEvent(overrides));
}

describe("describe", () => {
  test.each<[string, Partial<AuditEvent>, string]>([
    [
      "a template run with a repo and budget",
      {
        details: {
          template_id: "generate-docs",
          repo_url: "https://github.com/acme/docs",
          budget_usd: "5.00",
        },
      },
      "Started generate-docs on acme/docs · budget $5.00",
    ],
    ["a run of a raw workflow", { details: {} }, "Started a workflow"],
    [
      "a rerun",
      {
        action: "run.rerun",
        details: { rerun_of: "9f8e7d6c-0000-4000-8000-000000000000", budget_usd: null },
      },
      "Rerun of 9f8e7d6c",
    ],
    [
      "a cancel request",
      { action: "run.cancel_requested", details: { status: "waiting" } },
      "Asked to cancel while waiting",
    ],
    [
      "a failed run",
      {
        action: "run.ended",
        actor: { type: "system", id: null },
        details: { status: "failed", failure_reason: "node w: boom", estimated_usd: "0.0420" },
      },
      "Failed · node w: boom · $0.042",
    ],
    [
      "a run that cost nothing",
      { action: "run.ended", details: { status: "completed", estimated_usd: "0E-8" } },
      "Succeeded",
    ],
    [
      "a repo a run created",
      {
        action: "repo.created",
        actor: { type: "system", id: null },
        details: { full_name: "acme/docs-new", private: true },
      },
      "Created the private repo acme/docs-new",
    ],
    [
      "an approval with edits and a comment",
      {
        action: "gate.approved",
        node_id: "approve",
        details: { comment: "looks good", edited_files: 2, edited_paths: ["a.md", "b.md"] },
      },
      "Approved approve with edits to 2 files · “looks good”",
    ],
    [
      "a rejection",
      { action: "gate.rejected", node_id: "approve", details: { comment: null, edited_files: 0 } },
      "Rejected approve",
    ],
    [
      "a circuit breaker pause",
      {
        action: "breaker.tripped",
        actor: { type: "system", id: null },
        node_id: "b",
        details: {
          breaker: "repeat",
          trigger: "errors",
          threshold: 3,
          observed: 3,
          tool: "repo.read_file",
        },
      },
      "A circuit breaker paused b: repeat tripped · on repo.read_file",
    ],
    [
      "a resume after a pause",
      { action: "breaker.resumed", node_id: "b", details: { comment: "try again" } },
      "Resumed b after a circuit breaker · “try again”",
    ],
    [
      "a cancel at a pause",
      { action: "breaker.cancelled", node_id: "b", details: { comment: null } },
      "Cancelled the run paused at b by a circuit breaker",
    ],
    [
      "a Claude key",
      {
        action: "connection.added",
        run_id: null,
        details: { provider: "claude", key_hint: "1234", replaced: true },
      },
      "Replaced Claude key ····1234",
    ],
    [
      "a GitHub disconnect",
      {
        action: "connection.removed",
        run_id: null,
        details: { provider: "github", key_hint: null, account_login: "acme" },
      },
      "Removed GitHub (acme)",
    ],
    [
      "a Jira connection",
      {
        action: "connection.added",
        run_id: null,
        details: { provider: "jira", account_login: "Ada Example", sites: 2, replaced: false },
      },
      "Added Jira (Ada Example)",
    ],
    [
      "a Jira connection Atlassian refuses",
      {
        action: "connection.needs_attention",
        run_id: null,
        details: { provider: "jira", reason: "invalid_grant" },
      },
      "Jira needs reconnecting · Atlassian refused to renew its access",
    ],
    [
      "a Jira site turned off",
      {
        action: "jira.site_updated",
        run_id: null,
        details: { site: "Acme", cloud_id: "c1", enabled: false },
      },
      "Turned off Acme",
    ],
    [
      "picked Jira projects",
      {
        action: "jira.projects_changed",
        run_id: null,
        details: { site: "Acme", cloud_id: "c1", count: 3, keys: ["API", "WEB"] },
      },
      "3 projects of Acme · API, WEB and 1 more",
    ],
    [
      "mapped Jira fields",
      {
        action: "jira.fields_mapped",
        run_id: null,
        details: {
          site: "Acme",
          cloud_id: "c1",
          project: "API",
          fields: { acceptance_criteria: "customfield_1", story_points: "customfield_2" },
        },
      },
      "API: acceptance criteria, story points",
    ],
    [
      "a Jira mapping cleared",
      {
        action: "jira.fields_mapped",
        run_id: null,
        details: { site: "Acme", cloud_id: "c1", project: "API", fields: {} },
      },
      "API: no field mapped",
    ],
    [
      "a Jira trigger added",
      {
        action: "jira.trigger_created",
        run_id: null,
        details: { project_key: "API", on: "status", value: "In Progress", enabled: true },
      },
      "When an issue in API moves to In Progress",
    ],
    [
      "a Jira trigger turned off",
      {
        action: "jira.trigger_updated",
        run_id: null,
        details: { project_key: "API", on: "label", value: "agent", enabled: false },
      },
      "When an issue in API gets the label agent · off",
    ],
    [
      "a run started from Jira",
      { action: "jira.trigger_fired", details: { issue_key: "API-12", trigger_id: "t" } },
      "API-12",
    ],
    [
      "a Jira trigger that could not start",
      {
        action: "jira.trigger_failed",
        run_id: null,
        details: { issue_key: "API-12", reason: "GitHub is not connected" },
      },
      "API-12 · GitHub is not connected",
    ],
    [
      "a follow-up a review comment started",
      {
        action: "github.review_received",
        details: { pr_url: "https://github.com/acme/hello/pull/42", author: "alice" },
      },
      "PR #42 · by @alice",
    ],
    [
      "a review comment that started nothing",
      {
        action: "github.review_ignored",
        run_id: null,
        details: { pr_url: "https://github.com/acme/hello/pull/42", reason: "not_allowed" },
      },
      "PR #42 · the author has no write access",
    ],
    [
      "a Jira webhook refused",
      {
        action: "jira.webhook_failed",
        run_id: null,
        details: { cloud_id: "c1", error: "url_conflict" },
      },
      "c1 · url_conflict",
    ],
    [
      "lowered limits and a budget",
      {
        action: "policy.updated",
        details: {
          before: { agents_alive: null, budget_usd: null },
          after: { agents_alive: 4, budget_usd: "10" },
        },
      },
      "agents alive default → 4, budget none → $10.00",
    ],
    [
      "prices",
      {
        action: "pricing.updated",
        details: { added: ["a"], changed: ["b", "c"], removed: [] },
      },
      "added a; changed b, c",
    ],
    [
      "provider settings",
      {
        action: "workspace.settings_changed",
        details: { changed: ["default_provider", "copilot_credit_usd"] },
      },
      "Changed default provider, AI credit price",
    ],
    [
      "workflow created",
      { action: "workflow.created", details: { workflow_id: "docs", version: 1 } },
      "Created docs v1",
    ],
    [
      "workflow changed",
      {
        action: "workflow.updated",
        details: { workflow_id: "docs", version: 3, base_version: 2, op_count: 4 },
      },
      "Changed docs v3 · 4 edits",
    ],
    [
      "workflow version restored",
      {
        action: "workflow.restored",
        details: { workflow_id: "docs", version: 4, base_version: 3, restored_from: 1 },
      },
      "Restored docs v1 as v4",
    ],
    [
      "workflow version published",
      { action: "workflow.published", details: { workflow_id: "review", version: 2 } },
      "Published review v2",
    ],
    [
      "a version published with an override",
      {
        action: "workflow.published",
        details: {
          workflow_id: "review",
          version: 3,
          gate: { state: "override", override_reason: "The case is wrong" },
        },
      },
      "Published review v3 with an override: The case is wrong",
    ],
    [
      "a sealed golden case added",
      {
        action: "workflow.case_added",
        details: { workflow_id: "docs", case: "api", hash: "ab", sealed: true },
      },
      "Added sealed golden case api of docs",
    ],
    [
      "a run rated useful",
      { action: "run.rated", details: { value: "up" } },
      "Rated the run useful",
    ],
    [
      "a run rated not useful",
      { action: "run.rated", details: { value: "down" } },
      "Rated the run not useful",
    ],
    [
      "a rating removed",
      { action: "run.rating_cleared", details: { value: "up" } },
      'Removed the "useful" rating of the run',
    ],
    [
      "a question asked",
      { action: "run.question_asked", details: { question_id: "q1", provider: "copilot" } },
      "Asked the run a question (copilot)",
    ],
    [
      "a question asked, provider unknown",
      { action: "run.question_asked", details: {} },
      "Asked the run a question",
    ],
    [
      "a template promoted",
      { action: "template.promoted", details: { workflow_id: "report", version: 2 } },
      "report v2 is now offered as a template",
    ],
    [
      "a template moved to another version",
      { action: "template.promoted", details: { workflow_id: "report", version: 1, replaces: 2 } },
      "report v1 is now offered as a template in place of v2",
    ],
    [
      "a template withdrawn",
      {
        action: "template.withdrawn",
        details: { workflow_id: "report", version: 2, reason: "not_more_ups_than_downs" },
      },
      "report v2 is no longer offered as a template · not more runs rated useful than not useful",
    ],
    [
      "a template hidden",
      { action: "template.hidden", details: { workflow_id: "report", version: 2 } },
      "Hid report v2 from the templates",
    ],
    [
      "a template published",
      {
        action: "template.published",
        details: {
          workflow_id: "report",
          version: 3,
          template_version: 2,
          parameters: 2,
          replaces: 2,
        },
      },
      "Published report v3 as a template (version 2) · 2 parameters · replaces v2",
    ],
    [
      "a skill created",
      {
        action: "skill.created",
        details: { skill_id: "adr-writer", version: 1, file_count: 2, tools: ["repo.read_file"] },
      },
      "Created the skill adr-writer v1 · 2 files · 1 tool",
    ],
    [
      "a skill version published",
      { action: "skill.published", details: { skill_id: "adr-writer", version: 2, file_count: 0 } },
      "Published the skill adr-writer v2",
    ],
    [
      "a tool connection added",
      {
        action: "tool_connection.created",
        details: { connection_id: "team", kind: "http", host: "tools.example.com", auth: "bearer" },
      },
      "Added the tool connection team · http · tools.example.com · auth: bearer",
    ],
    [
      "a draft from a file",
      {
        action: "definition_draft.created",
        details: { kind: "tool", source: "upload", size: 900, redactions: 1 },
      },
      "Drafted a tool from a file · 1 value replaced",
    ],
    [
      "a tool published",
      {
        action: "tool.published",
        details: { tool_id: "lookup_owner", version: 2, host: "tools.example.com", writes: true },
      },
      "Published the tool lookup_owner v2 · tools.example.com · writes",
    ],
    [
      "a tool tested and refused",
      {
        action: "tool.tested",
        details: { tool_id: "lookup_owner", version: 2, ok: false, code: "address_refused" },
      },
      "Tested the tool lookup_owner v2 · address_refused",
    ],
    [
      "an MCP server's resources listed",
      {
        action: "tool_connection.listed",
        details: {
          connection_id: "stub",
          host: "tools.example.com",
          ok: true,
          code: null,
          list: "resource_templates",
          count: 1,
        },
      },
      "Listed the resource templates of stub · 1 resource template · tools.example.com",
    ],
    [
      "a tool tried from the explorer",
      {
        action: "tool_connection.tool_tried",
        details: {
          connection_id: "stub",
          host: "tools.example.com",
          ok: false,
          code: "mcp_error",
          tool: "lookup",
        },
      },
      "Tried the tool lookup of stub · mcp_error · tools.example.com",
    ],
    [
      "a template unpublished",
      {
        action: "template.unpublished",
        details: { workflow_id: "report", version: 3, template_version: 2 },
      },
      "Unpublished the template report v3 (template version 2)",
    ],
    [
      "workflow extracted from another",
      {
        action: "workflow.created",
        details: {
          workflow_id: "review",
          version: 1,
          extracted_from: { workflow_id: "docs", version: 3 },
        },
      },
      "Created review v1 from steps of docs v3",
    ],
  ])("%s", (_, overrides, expected) => {
    expect(line(overrides)).toBe(expected);
  });

  test("malformed details are ignored, not shown", () => {
    expect(
      line({
        action: "gate.approved",
        node_id: null,
        details: { comment: 42, edited_files: "many", edited_paths: "x" },
      }),
    ).toBe("Approved a gate");
    expect(line({ action: "policy.updated", details: { before: "x", after: [1] } })).toBe(
      "Run limits saved",
    );
    expect(line({ action: "pricing.updated", details: { added: [1, null] } })).toBe("Prices saved");
  });

  test("markup in details stays text", () => {
    expect(
      line({ action: "gate.rejected", node_id: "g", details: { comment: "<img src=x>" } }),
    ).toBe("Rejected g · “<img src=x>”");
  });

  test("an action the page does not know shows its name", () => {
    const unknown = { action: "workflow.archived" } as unknown as Partial<AuditEvent>;
    expect(line(unknown)).toBe("workflow.archived");
    expect(actionInfo("workflow.archived")).toEqual({ label: "workflow.archived", icon: null });
  });
});

test("each category has its actions", () => {
  expect(actionsOf("runs")).toEqual([
    "run.created",
    "run.rerun",
    "run.cancel_requested",
    "run.ended",
    "repo.created",
    "sandbox.remove_requested",
    "sandbox.removed",
    "run.rated",
    "run.rating_cleared",
    "run.question_asked",
    "github.review_received",
    "github.review_ignored",
    "jira.trigger_fired",
    "jira.trigger_failed",
    "run_record.pushed",
    "run_record.skipped",
    "run_record.failed",
  ]);
  expect(actionsOf("approvals")).toEqual([
    "gate.approved",
    "gate.rejected",
    "gate.changes_requested",
    "gate.sent_back_by_checks",
    "gate.sent_back_by_review",
    "gate.findings_sent_back",
    "gate.expired",
    "breaker.tripped",
    "breaker.resumed",
    "breaker.cancelled",
    "breaker.expired",
    "adaptation.proposed",
    "adaptation.applied",
    "adaptation.rejected",
    "adaptation.expired",
    "write.not_as_planned",
    "write.plan_stale",
  ]);
  expect(actionsOf("workflows")).toEqual([
    "workflow.created",
    "workflow.updated",
    "workflow.restored",
    "workflow.published",
    "workflow.case_added",
    "workflow.case_replaced",
    "workflow.case_deleted",
    "workflow.rubric_changed",
    "workflow.evaluation_started",
    "workflow.evaluation_ended",
    "template.promoted",
    "template.withdrawn",
    "template.hidden",
    "template.published",
    "template.unpublished",
    "definition_draft.created",
    "skill.created",
    "skill.versioned",
    "skill.published",
    "prompt.captured",
    "prompt.created",
    "prompt.versioned",
    "prompt.published",
    "tool.created",
    "tool.versioned",
    "tool.published",
    "tool.tested",
  ]);
  expect(actionsOf("settings")).toEqual([
    "tool_connection.created",
    "tool_connection.secret_set",
    "tool_connection.listed",
    "tool_connection.session_opened",
    "tool_connection.resource_read",
    "tool_connection.prompt_rendered",
    "tool_connection.tool_tried",
    "connection.added",
    "connection.removed",
    "connection.needs_attention",
    "jira.site_updated",
    "jira.projects_changed",
    "jira.fields_mapped",
    "jira.trigger_created",
    "jira.trigger_updated",
    "jira.trigger_deleted",
    "jira.webhook_registered",
    "jira.webhook_deleted",
    "jira.webhook_failed",
    "policy.updated",
    "pricing.updated",
    "workspace.settings_changed",
    "workspace.run_record_changed",
    "workspace.agent_rules_changed",
  ]);
});

test("a write that was not as planned, or whose plan went stale, reads as the platform's doing (13.8)", () => {
  expect(actionInfo("write.not_as_planned").label).toBe("Write not as planned");
  expect(
    describeEvent(
      auditEvent({
        action: "write.not_as_planned",
        node_id: "publish",
        details: { gate: "approve_pr", tool: "github.openPR", fields: ["base", "title"] },
      }),
    ),
  ).toBe("github.openPR at publish did not do what the gate showed · differs in base, title");
  expect(
    describeEvent(
      auditEvent({
        action: "write.plan_stale",
        node_id: "move",
        details: { gate: "approve_pr", tool: "jira.transition", fields: ["from_status"] },
      }),
    ),
  ).toBe(
    "jira.transition at move was refused: what the gate showed no longer held, so nothing was written · differs in from_status",
  );
});

test("a gate the review sent back reads as the independent review's doing (13.6)", () => {
  const sentBack = auditEvent({
    action: "gate.sent_back_by_review",
    node_id: "approve_pr",
    details: { findings: 2 },
  });
  expect(actionInfo("gate.sent_back_by_review").label).toBe("Sent back by review");
  expect(describeEvent(sentBack)).toBe(
    "The independent review sent the writer back at approve_pr · 2 blocking findings",
  );
});
