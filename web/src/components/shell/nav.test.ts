import { describe, expect, test } from "vitest";

import { breadcrumbsFor, isActive, NAV_ITEMS } from "./nav";

describe("isActive", () => {
  test.each([
    ["/runs", "/runs", true],
    ["/runs/1a2b", "/runs", true],
    ["/runsx", "/runs", false],
    ["/settings", "/runs", false],
  ])("%s under %s is %s", (pathname, href, expected) => {
    expect(isActive(pathname, href)).toBe(expected);
  });
});

describe("breadcrumbsFor", () => {
  test("a section page is the only crumb", () => {
    expect(breadcrumbsFor("/settings")).toEqual([{ label: "Settings" }]);
    expect(breadcrumbsFor("/audit")).toEqual([{ label: "Audit log" }]);
    expect(breadcrumbsFor("/inbox")).toEqual([{ label: "Inbox" }]);
  });

  test("a workflow links back to Workflows, with its id in full", () => {
    expect(breadcrumbsFor("/workflows")).toEqual([{ label: "Workflows" }]);
    expect(breadcrumbsFor("/workflows/audit-codebase")).toEqual([
      { label: "Workflows", href: "/workflows" },
      { label: "audit-codebase", title: undefined, mono: true },
    ]);
  });

  test("a tool links back to Tools, with its id in full", () => {
    expect(breadcrumbsFor("/tools")).toEqual([{ label: "Tools" }]);
    expect(breadcrumbsFor("/tools/lookup-the-repository-owner")).toEqual([
      { label: "Tools", href: "/tools" },
      { label: "lookup-the-repository-owner", title: undefined, mono: true },
    ]);
  });

  test("Tools and Skills sit between Templates and Settings", () => {
    const hrefs = NAV_ITEMS.map((item) => item.href);
    expect(hrefs.indexOf("/tools")).toBe(hrefs.indexOf("/templates") + 1);
    expect(hrefs.indexOf("/settings")).toBe(hrefs.indexOf("/skills") + 1);
  });

  test("an evaluated workflow or template is under Evals, by its readable id", () => {
    for (const kind of ["workflows", "templates"]) {
      expect(breadcrumbsFor(`/evals/${kind}/generate-docs`)).toEqual([
        { label: "Evals", href: "/evals" },
        { label: "generate-docs", mono: true },
      ]);
    }
    expect(breadcrumbsFor("/evals")).toEqual([{ label: "Evals" }]);
  });

  test("a run links back to Runs and shortens its id", () => {
    const id = "1a2b3c4d-0000-0000-0000-000000000000";
    expect(breadcrumbsFor(`/runs/${id}`)).toEqual([
      { label: "Runs", href: "/runs" },
      { label: "1a2b3c4d", title: id, mono: true },
    ]);
  });

  test("a settings sub-page is named, not shown as an id", () => {
    expect(breadcrumbsFor("/settings/integrations")).toEqual([
      { label: "Settings", href: "/settings" },
      { label: "Integrations" },
    ]);
    expect(breadcrumbsFor("/settings/limits")[1]).toEqual({ label: "Limits and budgets" });
  });

  test("a short segment is kept whole", () => {
    expect(breadcrumbsFor("/runs/abc")[1]).toEqual({ label: "abc", title: undefined, mono: true });
  });

  test("a path outside the sections has none", () => {
    expect(breadcrumbsFor("/")).toEqual([]);
  });
});

test("an explorer page sits under Tools, then Connections", () => {
  expect(breadcrumbsFor("/tools/connections/team-mcp")).toEqual([
    { label: "Tools", href: "/tools" },
    { label: "Connections", href: "/tools?tab=connections" },
    { label: "team-mcp", mono: true },
  ]);
});

test("a skill's id shows in full, after Skills, which follows Tools", () => {
  const hrefs = NAV_ITEMS.map((i) => i.href);
  expect(hrefs.indexOf("/skills")).toBe(hrefs.indexOf("/tools") + 1);
  expect(breadcrumbsFor("/skills/write-module-briefs")).toEqual([
    { label: "Skills", href: "/skills" },
    { label: "write-module-briefs", title: undefined, mono: true },
  ]);
});

test("a team prompt's page sits under Tools, then Prompts", () => {
  expect(breadcrumbsFor("/tools/prompts/review-area")).toEqual([
    { label: "Tools", href: "/tools" },
    { label: "Prompts", href: "/tools?tab=prompts" },
    { label: "review-area", mono: true },
  ]);
});
