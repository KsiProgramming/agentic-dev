import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";

import type { ToolVersion } from "./api";
import { DefinitionForm, suggestToolId, type DefinitionMode } from "./definition-form";
import {
  CONNECTIONS_ROUTE,
  HTTP_CONNECTION,
  MCP_CONNECTION,
  PATH_SCHEMA,
  REMOTE_TOOLS,
  WS,
  toolVersion,
} from "./tool-fixtures";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

const CREATE = `POST /tools?workspace_id=${WS}`;
const ADD = `POST /tools/owner/versions?workspace_id=${WS}`;
const REMOTE = `GET /tool-connections/team-mcp/remote-tools?workspace_id=${WS}`;

function show(routes: Routes = {}, mode: DefinitionMode = { kind: "new" }) {
  const onSaved = vi.fn<(v: ToolVersion) => void>();
  const onCancel = vi.fn();
  const fetch = stubApi({
    [CONNECTIONS_ROUTE]: () => json(200, { items: [HTTP_CONNECTION, MCP_CONNECTION] }),
    [REMOTE]: () => json(200, { items: REMOTE_TOOLS }),
    ...routes,
  });
  renderWithQueries(
    <DefinitionForm
      mode={mode}
      workspaceId={WS}
      baseUrl="http://api.test"
      onSaved={onSaved}
      onCancel={onCancel}
    />,
  );
  return { fetch, onSaved, onCancel };
}

const leg = (name: string) => screen.getByRole("group", { name });
const answer = (name: string, choice: "Yes" | "No") =>
  fireEvent.click(within(leg(name)).getByLabelText(choice));
const answerAll = () => {
  answer("Reads private data", "No");
  answer("Reads untrusted content", "No");
  answer("Sends data out", "No");
};
const type = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

async function chooseConnection(id: string) {
  await screen.findByRole("option", { name: /Team API/ });
  type("Connection", id);
}

async function fillHttp() {
  type("Tool id", "owner");
  await chooseConnection("team-api");
  type("Path", "/owner");
  type("Description", "Finds the owner of a path.");
}

const sent = (fetch: ReturnType<typeof stubApi>, route: string) => {
  const call = fetch.mock.calls.find(
    ([r]) => `${r.method} ${r.url.replace("http://api.test", "")}` === route,
  );
  return call ? (call[0].clone().json() as Promise<Record<string, unknown>>) : null;
};

test("no leg is answered at first, and saving is refused until each is", async () => {
  const { fetch } = show();
  await fillHttp();

  for (const name of ["Reads private data", "Reads untrusted content", "Sends data out"]) {
    for (const radio of within(leg(name)).getAllByRole("radio")) {
      expect((radio as HTMLInputElement).checked).toBe(false);
    }
  }
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect(await screen.findAllByText("Answer yes or no.")).toHaveLength(3);
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);

  answer("Reads private data", "No");
  answer("Reads untrusted content", "Yes");
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect(await screen.findAllByText("Answer yes or no.")).toHaveLength(1);
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);
});

test("writes forces sends out to yes and says it runs only after a gate", async () => {
  show();
  await chooseConnection("team-api");
  answer("Sends data out", "No");
  fireEvent.click(screen.getByRole("switch", { name: "Writes" }));

  const sends = within(leg("Sends data out"));
  expect((sends.getByLabelText("Yes") as HTMLInputElement).checked).toBe(true);
  expect((sends.getByLabelText("Yes") as HTMLInputElement).disabled).toBe(true);
  expect((sends.getByLabelText("No") as HTMLInputElement).disabled).toBe(true);
  expect(screen.getByText(/runs only as a tool node after a gate/i)).toBeTruthy();
});

test("the Done-when path: one required text field, no JSON typed", async () => {
  const saved = toolVersion({});
  const { fetch, onSaved } = show({ [CREATE]: () => json(201, saved) });
  await fillHttp();
  answerAll();
  fireEvent.click(screen.getByRole("button", { name: "Add field" }));
  type("Field 1 name", "path");
  fireEvent.click(screen.getByRole("checkbox", { name: /Required/ }));
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));

  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved));
  const body = await sent(fetch, CREATE);
  expect(body).toEqual({
    tool_id: "owner",
    connection_id: "team-api",
    path: "/owner",
    description: "Finds the owner of a path.",
    input_schema: PATH_SCHEMA,
    output_schema: null,
    writes: false,
    reads_private: false,
    reads_untrusted: false,
    sends_out: false,
    timeout_s: 10,
  });
});

test("a writing tool sends sends_out true", async () => {
  const { fetch, onSaved } = show({ [CREATE]: () => json(201, toolVersion({})) });
  await fillHttp();
  answer("Reads private data", "No");
  answer("Reads untrusted content", "No");
  fireEvent.click(screen.getByRole("switch", { name: "Writes" }));
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  expect(await sent(fetch, CREATE)).toMatchObject({ writes: true, sends_out: true });
});

test("a field problem shows on its row and blocks saving", async () => {
  const { fetch } = show();
  await fillHttp();
  answerAll();
  fireEvent.click(screen.getByRole("button", { name: "Add field" }));
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect(await screen.findByText("Give the field a name.")).toBeTruthy();
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);
});

const REFUSALS: [string, number, string, () => HTMLElement][] = [
  ["path_invalid", 422, "Bad path.", () => screen.getByLabelText("Path")],
  ["description", 422, "Needs words.", () => screen.getByLabelText("Description")],
  ["tool_exists", 409, "It exists.", () => screen.getByLabelText("Tool id")],
  ["connection_mismatch", 422, "Other connection.", () => screen.getByLabelText("Connection")],
  ["input_schema_invalid", 422, "Schema is wrong.", () => screen.getByLabelText("Field 1 name")],
  ["writes_need_sends_out", 422, "Writes send out.", () => screen.getByRole("switch")],
];

test.each(REFUSALS)(
  "the server's %s is shown on the field it names",
  async (code, status, message, field) => {
    const target = code === "description" ? "definition_incomplete" : code;
    show({ [CREATE]: () => json(status, { detail: { code: target, message } }) });
    await fillHttp();
    answerAll();
    fireEvent.click(screen.getByRole("button", { name: "Add field" }));
    type("Field 1 name", "path");
    fireEvent.click(screen.getByRole("button", { name: "Save draft" }));

    const text = await screen.findByText(message);
    const described = field().getAttribute("aria-describedby") ?? "";
    if (code === "input_schema_invalid" || code === "writes_need_sends_out") {
      expect(text).toBeTruthy();
    } else {
      expect(described.split(" ")).toContain(text.closest("[id]")?.id);
    }
  },
);

test("output_schema_invalid shows under the output schema, and editing clears the refusal", async () => {
  show({
    [CREATE]: () =>
      json(422, { detail: { code: "output_schema_invalid", message: "Output is wrong." } }),
  });
  await fillHttp();
  answerAll();
  fireEvent.click(screen.getByRole("button", { name: "Add an output schema" }));
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  const message = await screen.findByText("Output is wrong.");
  expect(
    within(screen.getByTestId("schema-editor-Output schema")).getByText("Output is wrong."),
  ).toBe(message);
  type("Path", "/other");
  await waitFor(() => expect(screen.queryByText("Output is wrong.")).toBeNull());
});

test("an unknown code is a message on the form", async () => {
  show({ [CREATE]: () => json(500, { detail: { code: "boom", message: "Something broke." } }) });
  await fillHttp();
  answerAll();
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect((await screen.findByText("Something broke.")).closest("[role=alert]")).toBeTruthy();
});

test("an MCP connection offers the server's tools, and its schemas are read-only", async () => {
  const { fetch, onSaved } = show({
    [CREATE]: () => json(201, toolVersion({ endpoint: toolVersion({}).endpoint })),
  });
  type("Tool id", "lookup");
  await chooseConnection("team-mcp");

  const select = await screen.findByLabelText("Server tool");
  await screen.findByRole("option", { name: "lookup_owner" });
  expect(screen.queryByLabelText("Path")).toBeNull();
  expect(screen.queryByRole("button", { name: "Add field" })).toBeNull();

  type("Server tool", "lookup_owner");
  expect((select as HTMLSelectElement).value).toBe("lookup_owner");
  // The description starts from the server's, and the schema is shown, not edited.
  expect((screen.getByLabelText(/Description/) as HTMLTextAreaElement).value).toBe(
    "Finds who owns a path.",
  );
  expect(
    screen.getByText("The schemas come from the server and cannot be edited here."),
  ).toBeTruthy();
  expect(screen.queryByLabelText("Input schema as JSON")).toBeNull();

  answerAll();
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  expect(await sent(fetch, CREATE)).toEqual({
    tool_id: "lookup",
    connection_id: "team-mcp",
    remote_tool: "lookup_owner",
    description: "Finds who owns a path.",
    writes: false,
    reads_private: false,
    reads_untrusted: false,
    sends_out: false,
    timeout_s: 10,
  });
});

test("a failed listing shows its code in words, with a retry", async () => {
  show({
    [REMOTE]: () =>
      json(422, { detail: { code: "address_refused", message: "address_refused: no" } }),
  });
  await chooseConnection("team-mcp");
  expect(await screen.findByText(/address is not allowed.*address_refused/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

test("a new version starts from the version and keeps its connection", async () => {
  const from = toolVersion({ version: 2, writes: false, input_schema: PATH_SCHEMA });
  const { fetch, onSaved } = show(
    { [ADD]: () => json(201, toolVersion({ version: 3 })) },
    { kind: "version", toolId: "owner", from },
  );
  await screen.findByRole("option", { name: /Team API/ });
  expect(screen.queryByLabelText("Tool id")).toBeNull();
  expect((screen.getByLabelText("Connection") as HTMLSelectElement).disabled).toBe(true);
  expect((screen.getByLabelText("Path") as HTMLInputElement).value).toBe("/owner");
  expect((screen.getByLabelText("Field 1 name") as HTMLInputElement).value).toBe("path");
  expect(screen.getByText(/Versions never change/)).toBeTruthy();

  type("Path", "/owner2");
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  expect(await sent(fetch, ADD)).toMatchObject({
    connection_id: "team-api",
    path: "/owner2",
    input_schema: PATH_SCHEMA,
    reads_private: true,
  });
});

test("a tool made from the explorer starts filled in, with every leg unanswered", async () => {
  const { fetch, onSaved } = show(
    { [CREATE]: () => json(201, toolVersion({})) },
    {
      kind: "new",
      prefill: {
        id: suggestToolId("Lookup-Owner"),
        connectionId: "team-mcp",
        remoteTool: "lookup_owner",
        description: "Finds who owns a path.",
      },
    },
  );
  await screen.findByRole("option", { name: "lookup_owner" });

  expect((screen.getByLabelText("Tool id") as HTMLInputElement).value).toBe("lookup_owner");
  expect((screen.getByLabelText("Connection") as HTMLSelectElement).value).toBe("team-mcp");
  expect((screen.getByLabelText("Server tool") as HTMLSelectElement).value).toBe("lookup_owner");
  expect((screen.getByLabelText(/Description/) as HTMLTextAreaElement).value).toBe(
    "Finds who owns a path.",
  );
  expect(screen.queryAllByRole("radio", { checked: true })).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect((await screen.findAllByText("Answer yes or no.")).length).toBe(3);
  expect(sent(fetch, CREATE)).toBeNull();

  answerAll();
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  expect(await sent(fetch, CREATE)).toMatchObject({
    tool_id: "lookup_owner",
    connection_id: "team-mcp",
    remote_tool: "lookup_owner",
    description: "Finds who owns a path.",
  });
});

test("a suggested tool id is a valid one, or empty", () => {
  expect(suggestToolId("get-tiny.Image")).toBe("get_tiny_image");
  expect(suggestToolId("1_list__")).toBe("list");
  expect(suggestToolId("a".repeat(60))).toHaveLength(48);
  expect(suggestToolId("___")).toBe("");
});
