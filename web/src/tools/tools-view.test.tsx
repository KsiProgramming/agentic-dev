import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, WORKSPACE } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { ToolConnection, ToolSummary } from "./api";
import { ToolsView } from "./tools-view";

const nav = vi.hoisted(() => ({
  replace: vi.fn(),
  push: vi.fn(),
  search: new URLSearchParams(),
  sheet: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/tools",
  useRouter: () => ({ replace: nav.replace, push: nav.push }),
  useSearchParams: () => nav.search,
}));
vi.mock("./new-tool-sheet", () => ({
  NewToolSheet: (props: { open: boolean; onCreated: (v: { tool_id: string }) => void }) => {
    nav.sheet(props);
    return props.open ? <div role="dialog" aria-label="New tool sheet" /> : null;
  },
}));

const tool = (over: Partial<ToolSummary>): ToolSummary => ({
  tool_id: "lookup-owner",
  connection_id: "team-api",
  description: "Finds the owner of a repository.",
  latest_version: 3,
  published_version: 2,
  writes: false,
  reads_private: true,
  reads_untrusted: false,
  sends_out: false,
  updated_at: new Date(Date.now() - 3_600_000).toISOString(),
  ...over,
});

const TOOLS = `/tools?workspace_id=${DEFAULT_WORKSPACE_ID}`;
void WORKSPACE;
const CONNECTIONS = `/tool-connections?workspace_id=${DEFAULT_WORKSPACE_ID}`;

beforeEach(() => {
  nav.replace.mockReset();
  nav.push.mockReset();
  nav.sheet.mockReset();
  nav.search = new URLSearchParams();
});
afterEach(() => vi.unstubAllGlobals());

function show() {
  return renderWithQueries(<ToolsView baseUrl="http://api.test" />);
}

test("a tool row shows its id, versions, legs and writes, as a table and as a card", async () => {
  stubApi({
    [`GET ${TOOLS}`]: () =>
      json(200, {
        items: [
          tool({}),
          tool({
            tool_id: "file-ticket",
            published_version: null,
            latest_version: 1,
            writes: true,
            sends_out: true,
            reads_private: false,
            reads_untrusted: true,
          }),
        ],
      }),
  });
  show();

  const table = await screen.findByRole("table", { name: "Tools" });
  const owner = within(table).getByText("custom.lookup-owner").closest("tr")!;
  expect(
    within(owner).getByRole("link", { name: "custom.lookup-owner" }).getAttribute("href"),
  ).toBe("/tools/lookup-owner");
  expect(owner.textContent).toContain("Finds the owner of a repository.");
  expect(owner.textContent).toContain("team-api");
  expect(owner.textContent).toContain("v3");
  expect(owner.textContent).toContain("Published v2");
  expect(owner.textContent).toContain("Private data");
  expect(within(owner).queryByText("Draft")).toBeNull();
  expect(within(owner).queryByText("Writes")).toBeNull();

  const ticket = within(table).getByText("custom.file-ticket").closest("tr")!;
  expect(within(ticket).getByText("Draft")).toBeDefined();
  expect(within(ticket).getByText("Writes")).toBeDefined();
  expect(ticket.textContent).toContain("Untrusted input");
  expect(ticket.textContent).toContain("Sends out");

  // The cards below `md` carry the same rows.
  expect(within(screen.getByRole("list", { name: "Tools" })).getAllByRole("listitem")).toHaveLength(
    2,
  );
});

test("with no tools it offers New tool, which opens the sheet", async () => {
  stubApi({ [`GET ${TOOLS}`]: () => json(200, { items: [] }) });
  show();

  expect(await screen.findByText("No tools yet.")).toBeDefined();
  const buttons = screen.getAllByRole("button", { name: "New tool" });
  fireEvent.click(buttons[buttons.length - 1]);
  expect(nav.replace).toHaveBeenCalledWith("/tools?new=1", { scroll: false });
});

test("?new=1 opens the sheet, and a created tool opens its page", async () => {
  nav.search = new URLSearchParams("new=1");
  stubApi({ [`GET ${TOOLS}`]: () => json(200, { items: [] }) });
  show();

  expect(await screen.findByRole("dialog", { name: "New tool sheet" })).toBeDefined();
  const props = nav.sheet.mock.calls.at(-1)![0];
  props.onCreated({ tool_id: "lookup-owner" });
  expect(nav.push).toHaveBeenCalledWith("/tools/lookup-owner");
});

test("a failed load says so and Retry asks again", async () => {
  let calls = 0;
  stubApi({
    [`GET ${TOOLS}`]: () => {
      calls += 1;
      return calls === 1 ? json(500, { detail: "boom" }) : json(200, { items: [tool({})] });
    },
  });
  show();

  expect(await screen.findByText("boom")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect((await screen.findAllByText("custom.lookup-owner")).length).toBeGreaterThan(0);
});

test("while loading it shows a skeleton", () => {
  stubApi({ [`GET ${TOOLS}`]: () => new Promise<Response>(() => {}) });
  show();

  expect(screen.getByText("Loading tools…")).toBeDefined();
});

test("the Connections tab is in the URL and swaps the page action", async () => {
  stubApi({ [`GET ${TOOLS}`]: () => json(200, { items: [] }) });
  show();
  await screen.findByText("No tools yet.");

  const tab = screen.getByRole("tab", { name: "Connections" });
  fireEvent.mouseDown(tab);
  fireEvent.click(tab);
  expect(nav.replace).toHaveBeenCalledWith("/tools?tab=connections", { scroll: false });
});

test("on ?tab=connections the page action is Add connection", async () => {
  nav.search = new URLSearchParams("tab=connections");
  const connection: ToolConnection = {
    connection_id: "team-api",
    name: "Team API",
    kind: "http",
    base_url: "https://api.example.com",
    auth: "bearer",
    header_name: null,
    key_hint: "wxyz",
    has_secret: true,
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
  };
  stubApi({
    [`GET ${TOOLS}`]: () => json(200, { items: [] }),
    [`GET ${CONNECTIONS}`]: () => json(200, { items: [connection] }),
  });
  show();

  expect(await screen.findByText("Team API")).toBeDefined();
  expect(screen.getByRole("button", { name: "Add connection" })).toBeDefined();
  expect(screen.queryByRole("button", { name: "New tool" })).toBeNull();
  await waitFor(() => expect(screen.getByText(/Secret set/)).toBeDefined());
});

/** The API with no tools and no connections, and a POST that answers the connection it got. */
function emptyApi() {
  return stubApi({
    [`GET ${TOOLS}`]: () => json(200, { items: [] }),
    [`GET ${CONNECTIONS}`]: () => json(200, { items: [] }),
    [`POST ${CONNECTIONS}`]: () => json(201, {}),
  });
}

async function save(id: string) {
  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  const fill = (label: string, value: string) =>
    fireEvent.change(within(dialog).getByLabelText(label), { target: { value } });
  fill("Id", id);
  fill("Name", "Docs");
  fill("Base URL", "https://mcp.example.com/mcp");
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));
}

const value = (label: string) => (screen.getByLabelText(label) as HTMLSelectElement).value;

test.each(["", "tab=connections"])(
  "Explore MCP server is on the tab '%s' and puts the dialog in the URL",
  async (query) => {
    nav.search = new URLSearchParams(query);
    emptyApi();
    show();

    fireEvent.click(screen.getByRole("button", { name: "Explore MCP server" }));
    expect(nav.replace).toHaveBeenCalledWith(`/tools?${query ? `${query}&` : ""}explore=1`, {
      scroll: false,
    });
  },
);

test("?explore=1 opens the dialog on MCP with no authentication, and Cancel leaves it", async () => {
  nav.search = new URLSearchParams("explore=1");
  emptyApi();
  show();

  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  expect(value("Kind")).toBe("mcp");
  expect(value("Authentication")).toBe("none");
  expect(within(dialog).queryByLabelText("Secret")).toBeNull();
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(nav.replace).toHaveBeenCalledWith("/tools", { scroll: false });
});

test("a saved MCP server opens its explorer, leaving no open dialog behind", async () => {
  nav.search = new URLSearchParams("explore=1");
  const replaced = vi.spyOn(window.history, "replaceState");
  emptyApi();
  show();

  await save("docs-mcp");
  await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/tools/connections/docs-mcp"));
  expect(replaced).toHaveBeenCalledWith(null, "", "/tools?tab=connections");
  replaced.mockRestore();
});

test("Add connection starts on HTTP: an MCP one opens its explorer, an HTTP one stays", async () => {
  nav.search = new URLSearchParams("tab=connections");
  const fetch = emptyApi();
  show();
  const open = () => fireEvent.click(screen.getAllByRole("button", { name: "Add connection" })[0]);

  open();
  await screen.findByRole("dialog", { name: "Add connection" });
  expect(value("Kind")).toBe("http");
  expect(value("Authentication")).toBe("bearer");
  fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "none" } });
  await save("team-api");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(nav.push).not.toHaveBeenCalled();
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(true);

  open();
  await screen.findByRole("dialog", { name: "Add connection" });
  fireEvent.change(screen.getByLabelText("Kind"), { target: { value: "mcp" } });
  fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "none" } });
  await save("docs-mcp");
  await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/tools/connections/docs-mcp"));
});

test("a dialog dismissed while saving does not move the user when the save answers", async () => {
  nav.search = new URLSearchParams("explore=1");
  let answer: (response: Response) => void = () => {};
  const fetch = stubApi({
    [`GET ${TOOLS}`]: () => json(200, { items: [] }),
    [`GET ${CONNECTIONS}`]: () => json(200, { items: [] }),
    [`POST ${CONNECTIONS}`]: () => new Promise<Response>((resolve) => (answer = resolve)),
  });
  const view = show();

  await save("docs-mcp");
  await waitFor(() => expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(true));
  view.unmount();
  answer(json(201, {}));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(nav.push).not.toHaveBeenCalled();
});

test("asking to explore while Add connection is open preselects MCP", async () => {
  nav.search = new URLSearchParams("tab=connections");
  emptyApi();
  const view = show();
  fireEvent.click(screen.getAllByRole("button", { name: "Add connection" })[0]);
  await screen.findByRole("dialog", { name: "Add connection" });
  expect(value("Kind")).toBe("http");

  nav.search = new URLSearchParams("tab=connections&explore=1");
  view.rerender(<ToolsView baseUrl="http://api.test" />);
  await waitFor(() => expect(value("Kind")).toBe("mcp"));
});
