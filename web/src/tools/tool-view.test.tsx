import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, test, vi } from "vitest";

import { json, stubApi, type Routes } from "@/testing/api";

import type { ToolVersion } from "./api";
import { ToolView } from "./tool-view";
import { CONNECTIONS_ROUTE, HTTP_CONNECTION, WS, testResult, toolVersion } from "./tool-fixtures";
import { VersionList } from "./version-list";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));
vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

afterEach(() => vi.unstubAllGlobals());

const VERSIONS = `GET /tools/owner/versions?workspace_id=${WS}`;

test("the version list is newest first, with Draft or Published and the warnings", () => {
  const versions = [
    toolVersion({ version: 1, published: true, published_at: new Date().toISOString() }),
    toolVersion({ version: 3, warnings: ["the server does not say this tool is read-only"] }),
    toolVersion({ version: 2 }),
  ];
  const onSelect = vi.fn();
  render(<VersionList versions={versions} selected={3} onSelect={onSelect} />);

  const rows = within(screen.getByRole("list", { name: "Versions" })).getAllByRole("button");
  expect(rows.map((r) => r.textContent?.slice(0, 2))).toEqual(["v3", "v2", "v1"]);
  expect(rows[0]!.textContent).toContain("Draft");
  expect(rows[2]!.textContent).toContain("Published");
  expect(rows[0]!.getAttribute("aria-current")).toBe("true");
  expect(screen.getByText(/does not say this tool is read-only/)).toBeTruthy();

  fireEvent.click(rows[2]!);
  expect(onSelect).toHaveBeenCalledWith(1);
});

function show(routes: Routes) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const fetch = stubApi({
    [CONNECTIONS_ROUTE]: () => json(200, { items: [HTTP_CONNECTION] }),
    ...routes,
  });
  render(
    <QueryClientProvider client={client}>
      <ToolView toolId="owner" workspaceId={WS} baseUrl="http://api.test" />
    </QueryClientProvider>,
  );
  return fetch;
}

test("an unknown tool says so and links back to the tools", async () => {
  show({ [VERSIONS]: () => json(404, { detail: "tool owner not found" }) });
  expect(await screen.findByText("Unknown tool")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Back to tools" }).getAttribute("href")).toBe("/tools");
});

test("it shows the latest version read-only, and publishing marks it published", async () => {
  let published = false;
  const v1 = toolVersion({ version: 1, published: true, published_at: "2026-12-01T10:00:00Z" });
  const v2 = () =>
    toolVersion({
      version: 2,
      description: "Second.",
      published,
      published_at: published ? "2026-12-02T10:00:00Z" : null,
    });
  const fetch = show({
    [VERSIONS]: () => json(200, { items: [v2(), v1] }),
    [`POST /tools/owner/publish?workspace_id=${WS}`]: () => {
      published = true;
      return json(200, v2());
    },
    [`GET /tools?workspace_id=${WS}`]: () => json(200, { items: [] }),
  });

  expect(await screen.findByRole("heading", { name: "custom.owner" })).toBeTruthy();
  const definition = await screen.findByTestId("version-definition");
  expect(within(definition).getByText("Second.")).toBeTruthy();
  expect(within(definition).getByText("/owner")).toBeTruthy();
  expect(within(definition).getByText("team-api")).toBeTruthy();
  expect(within(definition).getByText("Private data")).toBeTruthy();

  // Selecting another version shows that one.
  fireEvent.click(screen.getByRole("button", { name: /^v1/ }));
  expect(
    within(await screen.findByTestId("version-definition")).getByText("Finds the owner of a path."),
  ).toBeTruthy();
  expect((screen.getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled).toBe(
    true,
  );

  fireEvent.click(screen.getByRole("button", { name: /^v2/ }));
  fireEvent.click(screen.getByRole("button", { name: "Publish" }));
  // Not tested in this session: it warns.
  expect(await screen.findByTestId("untested-warning")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Publish v2" }));
  await waitFor(() =>
    expect((screen.getByRole("button", { name: "Publish" }) as HTMLButtonElement).disabled).toBe(
      true,
    ),
  );
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(true);
});

test("a version tested in this session is published without the warning", async () => {
  show({
    [VERSIONS]: () => json(200, { items: [toolVersion({ version: 1 })] }),
    [`POST /tools/owner/versions/1/test?workspace_id=${WS}`]: () => json(200, testResult()),
  });
  await screen.findByTestId("version-definition");
  fireEvent.click(screen.getByRole("button", { name: "Test" }));
  fireEvent.click(await screen.findByRole("tab", { name: "Test" }));
  fireEvent.change(await screen.findByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  await screen.findByText("The call succeeded");

  fireEvent.click(screen.getByRole("button", { name: "Publish" }));
  await screen.findByRole("alertdialog");
  expect(screen.queryByTestId("untested-warning")).toBeNull();
});

test("New version opens the form from the selected version", async () => {
  const items: ToolVersion[] = [toolVersion({ version: 2, path: "/owner-two" })];
  show({ [VERSIONS]: () => json(200, { items }) });
  await screen.findByTestId("version-definition");
  fireEvent.click(screen.getByRole("button", { name: "New version" }));
  expect(await screen.findByRole("heading", { name: "New version of custom.owner" })).toBeTruthy();
  expect(((await screen.findByLabelText("Path")) as HTMLInputElement).value).toBe("/owner-two");
});

test("a version of a never-published tool is a draft even though a workflow may pin it", () => {
  // The API's `published` says a workflow may pin the version; `published_at` says it was published.
  render(
    <VersionList
      versions={[toolVersion({ version: 1, published: true, published_at: null })]}
      selected={1}
      onSelect={() => {}}
    />,
  );
  expect(screen.getByText("Draft")).toBeTruthy();
  expect(screen.queryByText("Published")).toBeNull();
});

test("an MCP version that is not marked read-only keeps its warning after a reload", () => {
  // The server's `warnings` come only with the create response; the stored version has none.
  const mcp = toolVersion({
    version: 1,
    writes: false,
    annotations: null,
    warnings: [],
    endpoint: {
      connection_id: "wiki",
      kind: "mcp",
      base_url: "https://x.test/mcp",
      auth: "none",
      header_name: null,
    },
  });
  const { rerender } = render(<VersionList versions={[mcp]} selected={1} onSelect={() => {}} />);
  expect(screen.getByText(/readOnlyHint/)).toBeTruthy();
  rerender(
    <VersionList
      versions={[{ ...mcp, annotations: { readOnlyHint: true } }]}
      selected={1}
      onSelect={() => {}}
    />,
  );
  expect(screen.queryByText(/readOnlyHint/)).toBeNull();
});
