import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";

import { PublishDialog } from "./publish-dialog";
import { WS, toolVersion } from "./tool-fixtures";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

const PUBLISH = `POST /tools/owner/publish?workspace_id=${WS}`;

function show(tested: boolean, routes = {}) {
  const onOpenChange = vi.fn();
  const onPublished = vi.fn();
  const fetch = stubApi({
    [`GET /tools/owner/versions?workspace_id=${WS}`]: () => json(200, { items: [] }),
    [`GET /tools?workspace_id=${WS}`]: () => json(200, { items: [] }),
    ...routes,
  });
  renderWithQueries(
    <PublishDialog
      open
      onOpenChange={onOpenChange}
      workspaceId={WS}
      baseUrl="http://api.test"
      toolId="owner"
      version={3}
      tested={tested}
      onPublished={onPublished}
    />,
  );
  return { fetch, onOpenChange, onPublished };
}

test("it asks, says there is no unpublish, and warns when the version was not tested", () => {
  show(false);
  expect(screen.getByRole("alertdialog", { name: "Publish v3 of custom.owner?" })).toBeTruthy();
  expect(screen.getByText(/no unpublish/)).toBeTruthy();
  expect(screen.getByTestId("untested-warning").textContent).toMatch(/not been tested/);
});

test("it does not warn when the version was tested", () => {
  show(true);
  expect(screen.queryByTestId("untested-warning")).toBeNull();
});

test("confirming publishes that version and closes", async () => {
  const published = toolVersion({
    version: 3,
    published: true,
    published_at: "2026-12-02T10:00:00Z",
  });
  const { fetch, onOpenChange, onPublished } = show(true, {
    [PUBLISH]: () => json(200, published),
  });
  fireEvent.click(screen.getByRole("button", { name: "Publish v3" }));
  await waitFor(() => expect(onPublished).toHaveBeenCalledWith(published));
  expect(onOpenChange).toHaveBeenCalledWith(false);
  const call = fetch.mock.calls.find(([r]) => r.method === "POST")![0];
  expect(await call.clone().json()).toEqual({ version: 3 });
});

test("an already published version is said so and the dialog stays open", async () => {
  const { onPublished } = show(true, {
    [PUBLISH]: () => json(409, { detail: { code: "already_published", message: "Done." } }),
  });
  fireEvent.click(screen.getByRole("button", { name: "Publish v3" }));
  expect(await screen.findByText("This version is already published.")).toBeTruthy();
  expect(onPublished).not.toHaveBeenCalled();
});
