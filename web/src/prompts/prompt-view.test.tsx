import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID as WS } from "@/workspace";

import { promptSummary, promptVersion } from "./fixtures";
import { PromptView } from "./prompt-view";
import { PromptsSection } from "./prompts-section";

const nav = vi.hoisted(() => ({ replace: vi.fn(), search: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/tools/prompts/review",
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => nav.search,
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("next/dynamic", () => ({ default: () => () => <div>diff</div> }));

beforeEach(() => {
  nav.replace.mockReset();
  nav.search = new URLSearchParams();
});
afterEach(() => vi.unstubAllGlobals());

const Q = `workspace_id=${WS}`;
const VERSIONS = `GET /prompts/review/versions?${Q}`;
const published = promptVersion({ published: true, published_at: "2026-12-24T11:00:00Z" });
const draft = promptVersion({ version: 2, text: "Review {{area}} <b>well</b>." });

function show(routes: Routes = {}) {
  const fetch = stubApi({
    [VERSIONS]: () => json(200, { items: [draft, published] }),
    ...routes,
  });
  renderWithQueries(<PromptView promptId="review" baseUrl="http://api.test" />);
  return fetch;
}

test("shows the latest version as text and publishes it after asking", async () => {
  const fetch = show({
    [`POST /prompts/review/publish?${Q}`]: () => json(200, draft),
  });
  const text = await screen.findByRole("region", { name: "Instructions" });
  expect(text.textContent).toContain("<b>well</b>");
  expect(text.querySelector("b")).toBeNull();
  expect(screen.getByRole("list", { name: "Versions" }).textContent).toContain("v2");
  expect(screen.getByRole("link", { name: "team-mcp" }).getAttribute("href")).toBe(
    "/tools/connections/team-mcp",
  );
  fireEvent.click(screen.getByRole("button", { name: "Publish" }));
  const dialog = await screen.findByRole("alertdialog", { name: "Publish v2 of review?" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Publish v2" }));
  await waitFor(() => expect(requested(fetch)).toContain(`POST /prompts/review/publish?${Q}`));
});

test("compares with the published version", async () => {
  nav.search = new URLSearchParams("tab=compare");
  show();
  const view = await screen.findByTestId("compare-view");
  expect(within(view).getByRole("combobox", { name: "Compare v2 with" })).toBeTruthy();
  expect(within(view).getByRole("list", { name: "Changes" }).textContent).toContain("Instructions");
});

test("lists the workflows that use it", async () => {
  nav.search = new URLSearchParams("tab=used-by&version=1");
  show({
    [`GET /prompts/review/used-by?${Q}`]: () =>
      json(200, {
        items: [
          {
            workflow_id: "docs",
            name: "Generate docs",
            latest_version: 3,
            nodes: [{ node_id: "write", version: 1 }],
          },
        ],
      }),
  });
  const list = await screen.findByRole("list", { name: "Workflows that use it" });
  expect(list.textContent).toContain("v1 pinned");
  expect(within(list).getByRole("link", { name: "write" }).getAttribute("href")).toBe(
    "/workflows/docs?node=write",
  );
});

test("an unknown prompt is said to be unknown", async () => {
  show({ [VERSIONS]: () => json(404, { detail: "prompt review not found" }) });
  expect(await screen.findByText("Unknown prompt")).toBeTruthy();
});

test("the list links each prompt, and says when there is none", async () => {
  stubApi({
    [`GET /prompts?${Q}`]: () => json(200, { items: [promptSummary()] }),
  });
  renderWithQueries(<PromptsSection workspaceId={WS} baseUrl="http://api.test" />);
  const table = await screen.findByRole("table", { name: "Team prompts" });
  expect(within(table).getByRole("link", { name: "review" }).getAttribute("href")).toBe(
    "/tools/prompts/review",
  );
  expect(within(table).getByText("Draft")).toBeTruthy();
});

test("an empty list points to the connections", async () => {
  stubApi({ [`GET /prompts?${Q}`]: () => json(200, { items: [] }) });
  renderWithQueries(<PromptsSection workspaceId={WS} baseUrl="http://api.test" />);
  expect(await screen.findByText("No team prompts yet.")).toBeTruthy();
});
