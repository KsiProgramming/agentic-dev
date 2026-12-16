import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { DraftRow } from "./api";
import { DraftsList } from "./drafts-list";

const LIST = `GET /architect/drafts?workspace_id=${DEFAULT_WORKSPACE_ID}&limit=25`;
const ROW: DraftRow = {
  id: "0b7a1c9e-4d2f-4a6b-8c3d-5e6f7a8b9c0d",
  goal: "Document the repo",
  repo: "acme/api",
  status: "valid",
  failure: null,
  rounds: 2,
  cost_usd: 0.0423,
  created_at: "2026-11-29T10:00:00Z",
  finished_at: "2026-11-29T10:00:40Z",
  accepted_workflow_id: null,
  accepted_version: null,
  thread_id: "5c1f0e2a-7b3d-4c8e-9a41-6d2b8f7e3c10",
  kind: "goal",
};

afterEach(() => vi.unstubAllGlobals());

function show() {
  return renderWithQueries(
    <DraftsList workspaceId={DEFAULT_WORKSPACE_ID} baseUrl="http://api.test" />,
  );
}

test("each draft links to its page with its status, repo and cost", async () => {
  stubApi({
    [LIST]: () =>
      json(200, {
        items: [
          ROW,
          {
            ...ROW,
            id: "other",
            goal: "Fix it",
            status: "failed",
            failure: "cancelled",
            cost_usd: null,
          },
        ],
        next_cursor: null,
      }),
  });
  show();

  const table = within(await screen.findByRole("table", { name: "Drafts" }));
  expect(table.getByRole("link", { name: "Document the repo" }).getAttribute("href")).toBe(
    `/workflows/drafts/${ROW.id}`,
  );
  expect(table.getByText("Valid")).toBeDefined();
  expect(table.getByText("Cancelled")).toBeDefined();
  expect(table.getByText("$0.0423")).toBeDefined();
  expect(table.getAllByText("acme/api")).toHaveLength(2);
});

test("an accepted draft links to the workflow it became", async () => {
  stubApi({
    [LIST]: () =>
      json(200, {
        items: [{ ...ROW, accepted_workflow_id: "docs-flow", accepted_version: 2 }],
        next_cursor: null,
      }),
  });
  show();

  const table = within(await screen.findByRole("table", { name: "Drafts" }));
  expect(table.getByRole("link", { name: "docs-flow" }).getAttribute("href")).toBe(
    "/workflows/docs-flow",
  );
});

test("a goal is shown as text, never as markup", async () => {
  stubApi({
    [LIST]: () =>
      json(200, { items: [{ ...ROW, goal: "<b>bold</b> <script>x</script>" }], next_cursor: null }),
  });
  const { container } = show();

  expect(await screen.findAllByText("<b>bold</b> <script>x</script>")).not.toHaveLength(0);
  expect(container.querySelector("b")).toBeNull();
  expect(container.querySelector("script")).toBeNull();
});

test("with no drafts nothing is shown", async () => {
  const fetch = stubApi({ [LIST]: () => json(200, { items: [], next_cursor: null }) });
  const { container } = show();

  await waitFor(() => expect(fetch).toHaveBeenCalled());
  expect(container.querySelector("section")).toBeNull();
  expect(screen.queryByText("Drafts")).toBeNull();
});

test("a failed load says so and retries", async () => {
  let answer = () => json(500, { detail: "Boom" });
  stubApi({ [LIST]: () => answer() });
  show();

  expect(await screen.findByText("Boom")).toBeDefined();
  answer = () => json(200, { items: [ROW], next_cursor: null });
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));

  expect(await screen.findByRole("table", { name: "Drafts" })).toBeDefined();
});

test("a draft made from a file is listed by its name when it has no goal line", async () => {
  const file = {
    source: "upload" as const,
    name: "export.md",
    path: null,
    ref: null,
    size: 3,
    sha256: "a".repeat(64),
  };
  stubApi({
    [LIST]: () =>
      json(200, {
        items: [
          { ...ROW, goal: "", goal_file: file },
          { ...ROW, id: "1c8b2d0f-5e3a-4b7c-9d4e-6f7a8b9c0d1e", goal: "Plan it", goal_file: file },
        ],
        next_cursor: null,
      }),
  });
  show();

  // The table and the cards below `md` both render; the stylesheet hides one.
  const links = await screen.findAllByRole("link", { name: "From export.md" });
  expect(links.map((l) => l.getAttribute("href"))).toEqual([
    `/workflows/drafts/${ROW.id}`,
    `/workflows/drafts/${ROW.id}`,
  ]);
  expect(screen.getAllByRole("link", { name: "Plan it" }).length).toBe(2);
});
