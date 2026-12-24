import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { FakeEventSource } from "@/runs/testing";
import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";

import {
  CONNECTIONS_ROUTE,
  HTTP_CONNECTION,
  MCP_CONNECTION,
  testResult,
  WS,
} from "../tool-fixtures";
import { ConnectionView } from "./connection-view";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

const BASE = "/tool-connections/team-mcp/explorer-sessions";
const OPEN = `POST ${BASE}?workspace_id=${WS}`;
const at = (method: string, path: string) => `${method} ${BASE}/s1${path}?workspace_id=${WS}`;

const info = (over: Record<string, unknown> = {}) => ({
  session_id: "s1",
  name: "team-tools",
  title: "Team tools",
  version: "1.2.0",
  instructions: "<img src=x onerror=alert(1)> Ask before posting.",
  protocol_version: "2026-07-28",
  capabilities: {
    tools: true,
    resources: true,
    prompts: true,
    logging: false,
    completions: false,
  },
  notification_stream: true,
  expires_at: "2026-12-22T12:30:00Z",
  ...over,
});

const TOOLS = {
  items: [
    {
      name: "lookup_owner",
      description: "Finds who owns a path.",
      input_schema: {
        type: "object",
        properties: { path: { type: "string" } },
        required: ["path"],
      },
      annotations: { readOnlyHint: true },
    },
    {
      name: "post_note",
      description: "Posts a note.",
      input_schema: { type: "object", properties: {} },
      annotations: null,
    },
  ],
};

const RESOURCES = {
  items: [
    { uri: "data://page", name: "page", mime_type: "text/html" },
    { uri: "bin://logo", name: "logo", mime_type: "image/png" },
    { uri: "docs://guide", name: "guide", mime_type: "text/markdown" },
  ],
};

const TEMPLATES = {
  items: [{ uri_template: "notes://{topic}", name: "notes", variables: ["topic"] }],
};

const PROMPTS = {
  items: [
    {
      name: "review",
      description: "Reviews an area.",
      arguments: [
        { name: "area", required: true },
        { name: "tone", required: false },
      ],
    },
  ],
};

const frame = (seq: number, over: Record<string, unknown> = {}) => ({
  seq,
  direction: "client",
  kind: "request",
  method: "tools/list",
  status: "ok",
  error_code: null,
  ms: 12,
  request_bytes: 40,
  response_bytes: 120,
  at: "2026-12-22T12:00:00Z",
  dropped: 0,
  ...over,
});

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  push.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

function show(routes: Routes = {}, connectionId = "team-mcp") {
  const fetch = stubApi({
    [CONNECTIONS_ROUTE]: () => json(200, { items: [HTTP_CONNECTION, MCP_CONNECTION] }),
    [OPEN]: () => json(201, info()),
    [at("DELETE", "")]: () => new Response(null, { status: 204 }),
    [at("GET", "/tools")]: () => json(200, TOOLS),
    [at("GET", "/resources")]: () => json(200, RESOURCES),
    [at("GET", "/resource-templates")]: () => json(200, TEMPLATES),
    [at("GET", "/prompts")]: () => json(200, PROMPTS),
    ...routes,
  });
  const view = renderWithQueries(
    <ConnectionView connectionId={connectionId} workspaceId={WS} baseUrl="http://api.test" />,
  );
  return { fetch, view };
}

async function connected(routes: Routes = {}) {
  const shown = show(routes);
  await screen.findByRole("tab", { name: "Overview" });
  return { ...shown, source: FakeEventSource.latest() };
}

// Radix tabs choose on mouse down.
const openTab = (name: RegExp | string) =>
  fireEvent.mouseDown(screen.getByRole("tab", { name }), { button: 0 });

const send = (source: FakeEventSource, type: string, data: unknown) =>
  act(() => source.send(type, data));

const sentBody = async (fetch: ReturnType<typeof stubApi>, path: string) => {
  const call = fetch.mock.calls.find(([r]) => r.url.includes(path));
  return call ? (call[0].clone().json() as Promise<unknown>) : null;
};

const panel = (name: RegExp) => screen.getByRole("tabpanel", { name });

test("it connects when opened, shows the server, and closes the session when left", async () => {
  const { fetch, view, source } = await connected();
  expect(source.url).toBe(`http://api.test${BASE}/s1/events?workspace_id=${WS}`);
  const overview = panel(/Overview/);
  expect(overview.textContent).toContain("Team tools");
  expect(overview.textContent).toContain("1.2.0");
  expect(overview.textContent).toContain("2026-07-28");
  expect(overview.textContent).toContain("Loggingnot offered");
  // The server's instructions are text, never markup.
  expect(overview.textContent).toContain("<img src=x onerror=alert(1)>");
  expect(overview.querySelector("img")).toBeNull();
  // Nothing is listed until its tab is opened.
  expect(requested(fetch).some((r) => r.includes("/tools?"))).toBe(false);

  view.unmount();
  expect(requested(fetch)).toContain(at("DELETE", ""));
  expect(source.readyState).toBe(FakeEventSource.CLOSED);
});

test("an HTTP connection is not explored, and an unknown one is said to be unknown", async () => {
  const { fetch } = show({}, "team-api");
  expect(await screen.findByText("Only MCP servers can be explored.")).toBeTruthy();
  expect(requested(fetch)).toEqual([CONNECTIONS_ROUTE]);
});

test("an unknown connection", async () => {
  show({}, "nope");
  expect(await screen.findByText("Unknown connection")).toBeTruthy();
});

test("a failed connect says why, and only a click tries again", async () => {
  let attempts = 0;
  const { fetch } = show({
    [OPEN]: () => {
      attempts += 1;
      return attempts === 1
        ? json(422, { detail: { code: "connect_failed", message: "connect_failed: refused" } })
        : json(201, info());
    },
  });
  expect(await screen.findByText("connect_failed: refused")).toBeTruthy();
  expect(requested(fetch).filter((r) => r === OPEN)).toHaveLength(1);

  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("tab", { name: "Overview" })).toBeTruthy();
});

test("a capability the server does not offer says so, and is not asked for", async () => {
  const none = { tools: false, resources: false, prompts: false };
  const { fetch } = await connected({
    [OPEN]: () =>
      json(201, info({ capabilities: { ...none, logging: false, completions: false } })),
  });
  for (const [tab, what] of [
    ["Tools", "tools"],
    ["Resources", "resources"],
    ["Prompts", "prompts"],
  ] as const) {
    openTab(tab);
    expect(screen.getByText(`This server offers no ${what}.`)).toBeTruthy();
  }
  expect(requested(fetch).filter((r) => r.startsWith("GET"))).toEqual([CONNECTIONS_ROUTE]);
});

test("a read-only tool runs at once; any other asks first and sends confirm", async () => {
  const call = at("POST", "/call-tool");
  const { fetch } = await connected({ [call]: () => json(200, testResult({ status: null })) });
  openTab("Tools");
  fireEvent.change(await screen.findByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run" }));
  expect(await screen.findByTestId("test-result")).toBeTruthy();
  expect(await sentBody(fetch, "/call-tool")).toEqual({
    name: "lookup_owner",
    arguments: { path: "docs" },
    confirm: false,
  });

  fetch.mockClear();
  fireEvent.click(screen.getByRole("button", { name: /^post_note/ }));
  fireEvent.click(screen.getByRole("button", { name: "Run" }));
  expect(
    await screen.findByRole("alertdialog", { name: "This calls the server for real" }),
  ).toBeTruthy();
  expect(requested(fetch).filter((r) => r === call)).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Run tool" }));
  await waitFor(() => expect(requested(fetch)).toContain(call));
  expect(await sentBody(fetch, "/call-tool")).toEqual({
    name: "post_note",
    arguments: {},
    confirm: true,
  });
});

test("Make a team tool opens the form filled in, with every leg unanswered", async () => {
  await connected({
    [`GET /tool-connections/team-mcp/remote-tools?workspace_id=${WS}`]: () =>
      json(200, { items: TOOLS.items.map((t) => ({ ...t, output_schema: null })) }),
  });
  openTab("Tools");
  fireEvent.click(await screen.findByRole("button", { name: "Make a team tool" }));

  const sheet = await screen.findByRole("dialog", { name: "Make a team tool" });
  const form = within(sheet);
  await waitFor(() =>
    expect((form.getByLabelText("Connection") as HTMLSelectElement).value).toBe("team-mcp"),
  );
  await form.findByRole("option", { name: "lookup_owner" });
  expect((form.getByLabelText("Tool id") as HTMLInputElement).value).toBe("lookup_owner");
  expect((form.getByLabelText("Server tool") as HTMLSelectElement).value).toBe("lookup_owner");
  expect((form.getByLabelText(/Description/) as HTMLTextAreaElement).value).toBe(
    "Finds who owns a path.",
  );
  expect(form.queryAllByRole("radio", { checked: true })).toHaveLength(0);
});

test("a list change marks the list and Refresh reads it again", async () => {
  let calls = 0;
  const { source } = await connected({
    [at("GET", "/tools")]: () => {
      calls += 1;
      return json(200, TOOLS);
    },
  });
  openTab("Tools");
  await screen.findByRole("button", { name: /^lookup_owner/ });
  expect(screen.queryByText("The server says its tools changed.")).toBeNull();

  send(source, "notification", {
    ...frame(5, {
      direction: "server",
      kind: "notification",
      method: "notifications/tools/list_changed",
      ms: null,
    }),
    message: { method: "notifications/tools/list_changed" },
    message_cut: false,
  });
  expect(await screen.findByText("The server says its tools changed.")).toBeTruthy();
  expect(calls).toBe(1); // It does not reload by itself.
  expect(screen.getByRole("tab", { name: "Notifications 1" })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(calls).toBe(2));
  await waitFor(() => expect(screen.queryByText("The server says its tools changed.")).toBeNull());

  openTab(/Notifications/);
  expect(panel(/Notifications/).textContent).toContain("notifications/tools/list_changed");
});

test("resources: HTML is text, a binary one is only named, Markdown is sanitised", async () => {
  const content = (uri: string, over: Record<string, unknown>) =>
    json(200, { contents: [{ uri, binary: false, size: 10, ...over }] });
  const { fetch } = await connected({
    [at("POST", "/read-resource")]: async (request) => {
      const body = (await request.clone().json()) as { uri?: string };
      if (body.uri === "bin://logo") {
        return content(body.uri, { mime_type: "image/png", binary: true, size: 2048 });
      }
      if (body.uri === "docs://guide") {
        return content(body.uri, {
          mime_type: "text/markdown",
          text: "# Guide\n\n![p](https://t.example/p.png) <b>x</b> [in](?step=1)",
        });
      }
      return content(body.uri ?? "notes://x", {
        mime_type: "text/html",
        text: "<script>window.hacked=1</script><b>bold</b>",
      });
    },
  });
  openTab("Resources");
  fireEvent.click(await screen.findByRole("button", { name: "Read" }));
  const region = await screen.findByRole("region", { name: "Resource content" });
  expect(region.textContent).toContain("<script>window.hacked=1</script><b>bold</b>");
  expect(region.querySelector("script, b")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: /^logo/ }));
  fireEvent.click(screen.getByRole("button", { name: "Read" }));
  expect(await screen.findByText(/Binary content of 2,048 bytes/)).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: /^guide/ }));
  fireEvent.click(screen.getByRole("button", { name: "Read" }));
  const markdown = await screen.findByTestId("untrusted-markdown");
  expect(markdown.querySelector("img, b, a")).toBeNull();

  // A template's variables are fields; the API expands the URI.
  fireEvent.click(screen.getByRole("button", { name: /^notes/ }));
  fireEvent.change(screen.getByLabelText("topic"), { target: { value: "a b" } });
  fetch.mockClear();
  fireEvent.click(screen.getByRole("button", { name: "Read" }));
  await screen.findByRole("region", { name: "Resource content" });
  expect(await sentBody(fetch, "/read-resource")).toEqual({
    uri_template: "notes://{topic}",
    values: { topic: "a b" },
  });
});

test("a prompt asks for its required arguments, then shows the messages with their role", async () => {
  const { fetch } = await connected({
    [at("POST", "/get-prompt")]: () =>
      json(200, {
        messages: [
          { role: "user", type: "text", text: "Review <b>docs</b>" },
          { role: "assistant", type: "image", mime_type: "image/png", size: 3 },
        ],
      }),
  });
  openTab("Prompts");
  fireEvent.click(await screen.findByRole("button", { name: "Render" }));
  expect(await screen.findByText("area is required.")).toBeTruthy();
  expect(await sentBody(fetch, "/get-prompt")).toBeNull();

  fireEvent.change(screen.getByLabelText("area"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Render" }));
  const messages = await screen.findByRole("region", { name: "Rendered messages" });
  expect(messages.textContent).toContain("User");
  expect(messages.textContent).toContain("Review <b>docs</b>");
  expect(messages.textContent).toContain("Assistant");
  expect(messages.textContent).toContain("image (image/png), 3 bytes. It is not shown.");
  expect(await sentBody(fetch, "/get-prompt")).toEqual({
    name: "review",
    arguments: { area: "docs" },
  });
});

test("the History shows each entry, fetches its bodies when opened, and says what was dropped", async () => {
  const detail = at("GET", "/exchanges/3");
  const { fetch, source } = await connected({
    [detail]: () =>
      json(200, {
        ...frame(3),
        request: { method: "tools/list" },
        request_cut: false,
        response: { result: { tools: [] } },
        response_cut: true,
      }),
  });
  send(source, "exchange", frame(2, { method: "initialize" }));
  send(source, "exchange", frame(3, { status: "pending", ms: null }));
  openTab(/History/);
  expect(requested(fetch)).not.toContain(detail);
  send(source, "exchange", frame(3));
  expect(screen.getByRole("tab", { name: "History 2" })).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: /^tools\/list/ }));
  const history = panel(/History/);
  await within(history).findByText("Response");
  expect(history.textContent).toContain("Request");
  expect(history.textContent).toContain("12 ms");
  expect(history.textContent).toContain("Cut: only the first 256 KB");
  expect(within(history).queryByText(/Older entries were dropped/)).toBeNull();

  send(source, "exchange", frame(4, { method: "ping", dropped: 2 }));
  expect(within(history).getByText(/Older entries were dropped/)).toBeTruthy();
  expect(within(history).queryByRole("button", { name: /^initialize/ })).toBeNull();
});

test("Ping says which method it timed and how long it took", async () => {
  await connected({
    [at("POST", "/ping")]: () => json(200, { ok: true, method: "server/discover", ms: 41 }),
  });
  fireEvent.click(screen.getByRole("button", { name: "Ping" }));
  await waitFor(() =>
    expect(screen.getAllByRole("status").map((s) => s.textContent)).toContain(
      "server/discover answered in 41 ms",
    ),
  );
});

test("no notification stream is said on the Notifications tab", async () => {
  const { source } = await connected({
    [OPEN]: () => json(201, info({ notification_stream: false })),
  });
  send(source, "stream", { open: false });
  openTab(/Notifications/);
  expect(screen.getByText(/gives no notification stream/)).toBeTruthy();
  expect(screen.getByText("No notifications yet.")).toBeTruthy();
});

test("a failed list shows its error with a retry, and an empty one says so", async () => {
  await connected({
    [at("GET", "/tools")]: () =>
      json(422, { detail: { code: "timeout", message: "timeout: no answer" } }),
    [at("GET", "/prompts")]: () => json(200, { items: [] }),
  });
  openTab("Tools");
  expect(await screen.findByText("timeout: no answer")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  openTab("Prompts");
  expect(await screen.findByText("The server lists no prompts.")).toBeTruthy();
});

test("an ended session says why, keeps what was seen and only reconnects on a click", async () => {
  const { fetch, source } = await connected();
  openTab("Tools");
  await screen.findByRole("button", { name: /^lookup_owner/ });
  send(source, "closed", { reason: "idle" });

  expect(await screen.findByText(/It was idle too long/)).toBeTruthy();
  expect(source.readyState).toBe(FakeEventSource.CLOSED);
  expect(screen.getByRole("button", { name: "Run" })).toHaveProperty("disabled", true);
  expect(screen.queryByRole("button", { name: "Make a team tool" })).toBeNull();
  openTab("Resources");
  expect(within(panel(/Resources/)).getByText("The session has ended.")).toBeTruthy();
  expect(requested(fetch).filter((r) => r === OPEN)).toHaveLength(1);

  fireEvent.click(screen.getAllByRole("button", { name: "Reconnect" })[0]!);
  await waitFor(() => expect(requested(fetch).filter((r) => r === OPEN)).toHaveLength(2));
});

test("a session the API no longer knows ends the page's session", async () => {
  const { source } = await connected({
    [at("GET", "/tools")]: () =>
      json(404, { detail: { code: "session_gone", message: "the session has ended" } }),
  });
  openTab("Tools");
  expect(await screen.findByText(/The API no longer knows it/)).toBeTruthy();
  expect(source.readyState).toBe(FakeEventSource.CLOSED);
});

test("a refused event stream ends the session", async () => {
  const { source } = await connected();
  act(() => source.fail(FakeEventSource.CLOSED));
  expect(await screen.findByText(/The API no longer knows it/)).toBeTruthy();
});

test("Disconnect closes the session and says so", async () => {
  const { fetch } = await connected();
  fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  expect(await screen.findByText(/You disconnected/)).toBeTruthy();
  expect(requested(fetch)).toContain(at("DELETE", ""));
});

test("connecting and loading a list each say what is loading", async () => {
  let open: (r: Response) => void = () => undefined;
  show({ [OPEN]: () => new Promise<Response>((resolve) => (open = resolve)) });
  expect(await screen.findByText("Connecting to the server…")).toBeTruthy();
  await act(async () => open(json(201, info())));

  await screen.findByRole("tab", { name: "Overview" });
});

test("a list that has not arrived shows a skeleton", async () => {
  await connected({ [at("GET", "/tools")]: () => new Promise<Response>(() => undefined) });
  openTab("Tools");
  expect(screen.getByText("Loading the tools…")).toBeTruthy();
});

test("a server with only resource templates still lists and reads them", async () => {
  await connected({ [at("GET", "/resources")]: () => json(200, { items: [] }) });
  openTab("Resources");
  expect(await screen.findByRole("button", { name: /^notes/ })).toBeTruthy();
  expect(screen.getByLabelText("topic")).toBeTruthy();
  expect(screen.queryByText("The server lists no resources.")).toBeNull();
});

test("Refresh after a resource list change reads the templates again too", async () => {
  let templates = 0;
  const { source } = await connected({
    [at("GET", "/resource-templates")]: () => {
      templates += 1;
      return json(200, TEMPLATES);
    },
  });
  openTab("Resources");
  await screen.findByRole("button", { name: /^notes/ });
  send(source, "notification", {
    ...frame(5, {
      direction: "server",
      kind: "notification",
      method: "notifications/resources/list_changed",
      ms: null,
    }),
    message: {},
    message_cut: false,
  });
  fireEvent.click(await screen.findByRole("button", { name: "Refresh" }));
  await waitFor(() => expect(templates).toBe(2));
});

test.each([
  ["Tools", "/tools", "tools"],
  ["Resources", "/resources", "resources"],
  ["Prompts", "/prompts", "prompts"],
])("the %s tab has loading, error, empty and ended states", async (tab, path, what) => {
  // Held until the session has ended: a real new session has another id, and so another cache.
  let release: (r: Response) => void = () => undefined;
  let answer: () => Response | Promise<Response> = () =>
    new Promise<Response>((resolve) => (release = resolve));
  const { source } = await connected({
    [at("GET", path)]: () => answer(),
    [at("GET", "/resource-templates")]: () => json(200, { items: [] }),
  });
  openTab(tab);
  const own = () => within(panel(new RegExp(`^${tab}`)));
  expect(own().getByText(`Loading the ${what}…`)).toBeTruthy();

  send(source, "closed", { reason: "expired" });
  expect(await own().findByText("The session has ended.")).toBeTruthy();
  await act(async () => release(json(200, { items: [] })));

  answer = () => json(422, { detail: { code: "timeout", message: "timeout: no answer" } });
  // The banner's Reconnect: the held answer may have filled the tab meanwhile.
  fireEvent.click(screen.getAllByRole("button", { name: "Reconnect" })[0]!);
  await screen.findByRole("tab", { name: "Overview" });
  openTab(tab);
  expect(await own().findByText("timeout: no answer")).toBeTruthy();

  answer = () => json(200, { items: [] });
  fireEvent.click(own().getByRole("button", { name: "Retry" }));
  expect(await own().findByText(`The server lists no ${what}.`)).toBeTruthy();
});

test("what was read stays once the session ends, and a pending Refresh goes", async () => {
  const { source } = await connected({
    [at("POST", "/call-tool")]: () => json(200, testResult({ status: null })),
  });
  openTab("Tools");
  fireEvent.change(await screen.findByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run" }));
  await screen.findByTestId("test-result");
  send(source, "notification", {
    ...frame(5, {
      direction: "server",
      kind: "notification",
      method: "notifications/tools/list_changed",
      ms: null,
    }),
    message: {},
    message_cut: false,
  });
  await screen.findByRole("button", { name: "Refresh" });

  send(source, "closed", { reason: "secret_replaced" });
  expect(await screen.findByText(/secret was replaced/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
  expect(screen.getByTestId("test-result")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Run" })).toHaveProperty("disabled", true);
});

test("a tool the API no longer takes for read-only is asked about before it runs", async () => {
  const call = at("POST", "/call-tool");
  let calls = 0;
  await connected({
    [call]: () => {
      calls += 1;
      return calls === 1
        ? json(422, { detail: { code: "write_not_confirmed", message: "confirm it" } })
        : json(200, testResult({ status: null }));
    },
  });
  openTab("Tools");
  fireEvent.change(await screen.findByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run" }));
  fireEvent.click(await screen.findByRole("button", { name: "Run tool" }));
  expect(await screen.findByTestId("test-result")).toBeTruthy();
});

test("a stream that was there and went is said to be lost", async () => {
  const { source } = await connected();
  send(source, "stream", { open: false });
  openTab(/Notifications/);
  expect(screen.getByText(/notification stream was lost/)).toBeTruthy();
});

test("a prompt's language argument starts in English, and can be cleared", async () => {
  const { fetch } = await connected({
    [at("GET", "/prompts")]: () =>
      json(200, {
        items: [
          {
            name: "digest",
            arguments: [
              { name: "lang", required: false },
              { name: "language", description: "The programming language.", required: false },
              { name: "constructor", required: false },
            ],
          },
        ],
      }),
    [at("POST", "/get-prompt")]: () => json(200, { messages: [] }),
  });
  openTab("Prompts");

  const lang = await screen.findByLabelText<HTMLInputElement>("lang (optional)");
  expect(lang.value).toBe("en");
  expect(screen.getByText("Set to English by the console.")).toBeTruthy();
  expect(screen.getByLabelText<HTMLInputElement>("language (optional)").value).toBe("");
  expect(screen.getByLabelText<HTMLInputElement>("constructor (optional)").value).toBe("");

  fireEvent.click(screen.getByRole("button", { name: "Render" }));
  await screen.findByText("The server sent no messages.");
  expect(await sentBody(fetch, "/get-prompt")).toEqual({
    name: "digest",
    arguments: { lang: "en" },
  });

  fireEvent.change(lang, { target: { value: "" } });
  expect(lang.value).toBe("");
});

test("a server's Markdown is drawn, not shown as source, and its front matter is kept apart", async () => {
  await connected({
    [OPEN]: () => json(201, info({ instructions: "## Use it\n\nAsk **first** with `<q>`." })),
    [at("GET", "/tools")]: () =>
      json(200, {
        items: [
          {
            name: "find",
            description: "### Finds\n\n- one\n- **two** <query>",
            input_schema: {
              type: "object",
              properties: { q: { type: "string", description: "A `path`." } },
            },
            annotations: { readOnlyHint: true },
          },
        ],
      }),
    [at("GET", "/resources")]: () =>
      json(200, { items: [{ uri: "skill://a", name: "guide", mime_type: "text/markdown" }] }),
    [at("POST", "/read-resource")]: () =>
      json(200, {
        contents: [
          {
            uri: "skill://a",
            mime_type: "text/markdown",
            text: "---\nname: guide\n---\n\n# Guide",
            binary: false,
            size: 30,
          },
        ],
      }),
  });
  const overview = panel(/Overview/);
  expect(within(overview).getByRole("heading", { name: "Use it" })).toBeTruthy();
  expect(overview.textContent).not.toContain("**");

  openTab(/^Tools/);
  expect(await screen.findByRole("heading", { name: "Finds" })).toBeTruthy();
  const tools = panel(/Tools/);
  expect(tools.textContent).toContain("two <query>");
  expect(within(tools).getByRole("heading", { name: "Finds" })).toBeTruthy();
  expect(within(tools).getByText("path").tagName).toBe("CODE");

  openTab(/^Resources/);
  fireEvent.click(await screen.findByRole("button", { name: "Read" }));
  expect(await screen.findByRole("heading", { name: "Guide" })).toBeTruthy();
  expect(screen.getByText("name: guide").tagName).toBe("PRE");
});

test("a prompt is published as a team prompt from the capture sheet", async () => {
  await connected({
    [`POST /tool-connections/team-mcp/prompt-captures?workspace_id=${WS}`]: () =>
      json(200, {
        prompt: "review",
        description: null,
        arguments: [],
        text: "Review it.",
        omitted: [],
        refusal: null,
        captured_at: "2026-12-24T10:00:00Z",
      }),
  });
  openTab("Prompts");
  fireEvent.click(await screen.findByRole("button", { name: "Publish as team prompt" }));
  const sheet = await screen.findByRole("dialog", { name: "Publish review as a team prompt" });
  expect(await within(sheet).findByRole("textbox", { name: "Instructions" })).toBeTruthy();
});
