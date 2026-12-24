import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";

import { EditSheet } from "./edit-sheet";
import { NODE_TYPES, Q, version } from "./fixtures";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

const FROM = { draft_id: "9a9a9a9a-1111-4222-8333-444444444444", item: "skill" };

function show(routes: Routes) {
  const onSaved = vi.fn();
  const fetch = stubApi(
    new Proxy<Routes>(routes, {
      get: (found, key: string) => found[key] ?? (() => json(200, NODE_TYPES)),
    }),
  );
  renderWithQueries(
    <EditSheet
      open
      onOpenChange={vi.fn()}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
      drafted={{
        skill: { name: "brief", description: "Write a brief.", body: "# Brief", tools: [] },
        from: FROM,
      }}
      onSaved={onSaved}
    />,
  );
  return { fetch, onSaved };
}

const posted = async (fetch: ReturnType<typeof stubApi>) =>
  Promise.all(
    fetch.mock.calls
      .filter(([r]) => r.method === "POST")
      .map(async ([r]) => [new URL(r.url).pathname, await r.clone().json()] as const),
  );

test("a drafted skill is a new skill with an editable name, saved with from_draft", async () => {
  const { fetch, onSaved } = show({ [`POST /skills?${Q}`]: () => json(201, version()) });
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: "team-brief" } });
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));

  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  const [[path, body]] = await posted(fetch);
  expect(path).toBe("/skills");
  expect(body.from_draft).toEqual(FROM);
  expect(body.skill_md).toContain('name: "team-brief"');
});

test("a name that exists offers to save as a new version of that skill", async () => {
  const { fetch, onSaved } = show({
    [`POST /skills?${Q}`]: () =>
      json(409, {
        detail: { code: "skill_exists", message: "brief exists", skill_id: "brief" },
      }),
    [`POST /skills/brief/versions?${Q}`]: () => json(201, version()),
  });
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  fireEvent.click(await screen.findByRole("button", { name: "Save as a new version of brief" }));

  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  const calls = await posted(fetch);
  expect(calls[1][0]).toBe("/skills/brief/versions");
  expect(calls[1][1].from_draft).toEqual(FROM);
});
