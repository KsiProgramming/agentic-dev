import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import type { Template } from "@/api/queries";
import {
  CLAUDE,
  CONNECTIONS_PATH,
  DOCS_TEMPLATE,
  GITHUB,
  json,
  renderWithQueries,
  REPOS,
  REPOS_PATH,
  requested,
  stubApi,
  type Routes,
} from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { evidenceLine } from "./template-gallery";
import { TemplatesView } from "./templates-view";

const navigation = vi.hoisted(() => ({
  search: new URLSearchParams(),
  replace: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => navigation.search,
  usePathname: () => "/templates",
  useRouter: () => ({ replace: navigation.replace, push: navigation.push }),
}));

const RUN_ID = "00000000-0000-0000-0000-0000000000c1";
const SCOPED = `GET /templates?workspace_id=${DEFAULT_WORKSPACE_ID}`;

const MINE: Template = {
  ...DOCS_TEMPLATE,
  id: "workspace:report-1",
  name: "Weekly report",
  description: "Writes the weekly report.",
  parameters: { type: "object", properties: {} },
  requires: ["claude"],
  source: "workspace",
  workflow: { id: "report-1", version: 3 },
  evidence: { runs: 5, completed: 4, ups: 3, downs: 0 },
};

beforeEach(() => {
  navigation.search = new URLSearchParams();
  navigation.replace.mockReset();
  navigation.push.mockReset();
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function routes(listed: Template[], extra: Routes = {}): Routes {
  return {
    "GET /templates": () => json(200, [DOCS_TEMPLATE]),
    [SCOPED]: () => json(200, listed),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
    [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
    ...extra,
  };
}

function show() {
  return renderWithQueries(<TemplatesView baseUrl="http://api.test" />);
}

test("the evidence is worded from the counts the API gives", () => {
  expect(evidenceLine({ runs: 5, completed: 4, ups: 3, downs: 0 })).toBe(
    "4 of 5 runs completed · 3 rated useful",
  );
  expect(evidenceLine({ runs: 1, completed: 1, ups: 2, downs: 1 })).toBe(
    "1 of 1 run completed · 2 rated useful · 1 not useful",
  );
});

test("a workspace template follows the built-in cards, with where it comes from and why", async () => {
  stubApi(routes([DOCS_TEMPLATE, MINE]));
  show();

  const section = within(await screen.findByRole("region", { name: "From your workspace" }));
  const card = within(section.getByTestId("workspace-template-card"));
  expect(card.getByRole("heading", { name: "Weekly report" })).toBeDefined();
  expect(card.getByText("Writes the weekly report.")).toBeDefined();
  expect(card.getByText("report-1 · version 3").className).toContain("font-mono");
  expect(card.getByTestId("template-evidence").textContent).toBe(
    "4 of 5 runs completed · 3 rated useful",
  );
  expect(card.getByText("Claude").parentElement?.textContent).toContain("connected");

  // The built-in card is in the first grid, before the section.
  const built = screen.getByTestId("template-card");
  expect(
    built.compareDocumentPosition(section.getByTestId("workspace-template-card")) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.getAllByTestId("template-card")).toHaveLength(1);
});

test("with no workspace templates there is no section", async () => {
  stubApi(routes([DOCS_TEMPLATE]));
  show();

  await screen.findByTestId("template-card");
  expect(screen.queryByRole("region", { name: "From your workspace" })).toBeNull();
  expect(screen.queryByText("From your workspace")).toBeNull();
});

test("a card's text is shown as text, never as markup", async () => {
  stubApi(
    routes([{ ...MINE, name: "<img src=x onerror=alert(1)>", description: "<b>bold</b> **x**" }]),
  );
  show();

  const card = within(await screen.findByTestId("workspace-template-card"));
  expect(card.getByRole("heading", { name: "<img src=x onerror=alert(1)>" })).toBeDefined();
  expect(card.getByText("<b>bold</b> **x**")).toBeDefined();
  expect(document.querySelector("img[src='x']")).toBeNull();
});

test("Start opens the workflow run sheet at the template's version", async () => {
  stubApi(routes([MINE]));
  show();

  fireEvent.click(
    within(await screen.findByTestId("workspace-template-card")).getByRole("button", {
      name: /Start/,
    }),
  );
  expect(navigation.replace).toHaveBeenCalledWith("/templates?template=workspace%3Areport-1", {
    scroll: false,
  });
});

test("?template=workspace:… starts that stored version and opens the new run", async () => {
  const version = {
    workflow_id: "report-1",
    version: 3,
    base_version: 2,
    created_at: "2026-12-03T10:00:00Z",
    ops: null,
    restored_from: null,
    published_at: null,
    published_version: null,
    spec: {
      spec_version: "0",
      id: "report-1",
      name: "Weekly report",
      root: { type: "agent", id: "a", role: "R", instructions: "Go." },
    },
  };
  const fetch = stubApi(
    routes([MINE], {
      [`GET /workflows/report-1?workspace_id=${DEFAULT_WORKSPACE_ID}&version=3`]: () =>
        json(200, version),
      "POST /runs": () => json(202, { run_id: RUN_ID }),
    }),
  );
  navigation.search = new URLSearchParams({ template: "workspace:report-1" });
  show();

  const sheet = within(await screen.findByTestId("workflow-run-sheet"));
  expect(sheet.getByRole("heading", { name: "New run: Weekly report" })).toBeDefined();
  expect(sheet.getByText(/Runs version 3 of/).textContent).toBe("Runs version 3 of report-1.");
  // Not the built-in sheet.
  expect(screen.queryByTestId("new-run-sheet")).toBeNull();
  // It needs Claude only, so it asks for no repository.
  expect(sheet.queryByRole("combobox", { name: "Repository" })).toBeNull();
  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));

  await waitFor(() => expect(requested(fetch)).toContain("POST /runs"));
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(((await post?.json()) as { stored_workflow: unknown }).stored_workflow).toEqual({
    id: "report-1",
    version: 3,
  });
});

test("Hide asks first, then takes the card away", async () => {
  let listed = [MINE];
  const fetch = stubApi(
    routes([], {
      [SCOPED]: () => json(200, listed),
      [`POST /workspace-templates/report-1/hide?workspace_id=${DEFAULT_WORKSPACE_ID}`]: () => {
        listed = [];
        return new Response(null, { status: 204 });
      },
    }),
  );
  show();

  const card = within(await screen.findByTestId("workspace-template-card"));
  fireEvent.pointerDown(card.getByRole("button", { name: "More actions for Weekly report" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "Hide" }));

  const dialog = within(await screen.findByRole("alertdialog"));
  expect(dialog.getByText("Hide this template?")).toBeDefined();
  expect(requested(fetch).some((r) => r.startsWith("POST"))).toBe(false);
  fireEvent.click(dialog.getByRole("button", { name: "Hide" }));

  await waitFor(() => expect(screen.queryByTestId("workspace-template-card")).toBeNull());
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(await post?.json()).toEqual({ version: 3 });
});

test("keeping it closes the dialog and sends nothing", async () => {
  const fetch = stubApi(routes([MINE]));
  show();

  const card = within(await screen.findByTestId("workspace-template-card"));
  fireEvent.pointerDown(card.getByRole("button", { name: "More actions for Weekly report" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.click(await screen.findByRole("menuitem", { name: "Hide" }));
  fireEvent.click(
    within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Keep it" }),
  );

  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(requested(fetch).some((r) => r.startsWith("POST"))).toBe(false);
  expect(screen.getByTestId("workspace-template-card")).toBeDefined();
});

test("a failed list shows the page's error state with Retry", async () => {
  stubApi(routes([], { [SCOPED]: () => json(500, { detail: "boom" }) }));
  show();

  expect(await screen.findByRole("button", { name: "Retry" })).toBeDefined();
});
