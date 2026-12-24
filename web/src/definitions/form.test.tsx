import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";
import { DefinitionForm, pathUnder } from "@/tools/definition-form";
import { CONNECTIONS_ROUTE, HTTP_CONNECTION, toolVersion } from "@/tools/tool-fixtures";

import { prefillOf } from "./draft-view";
import { DRAFT_ID, Q, WS, draftedTool } from "./fixtures";
import type { DraftedTool } from "./api";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

const CREATE = `POST /tools?${Q}`;
const MATCHED = draftedTool({
  connection: {
    id: "team-api",
    name: "Team API",
    base_url: "https://api.team.test",
    path: "/v1/owner",
  },
});

function show(tool: DraftedTool, routes: Routes = {}) {
  const onSaved = vi.fn();
  const fetch = stubApi({
    [CONNECTIONS_ROUTE]: () => json(200, { items: [HTTP_CONNECTION] }),
    ...routes,
  });
  renderWithQueries(
    <DefinitionForm
      mode={{ kind: "new", prefill: prefillOf(DRAFT_ID, tool, { "§1.1": "Owner" }) }}
      workspaceId={WS}
      baseUrl="http://api.test"
      onSaved={onSaved}
      onCancel={vi.fn()}
    />,
  );
  return { fetch, onSaved };
}

const group = (name: string) => screen.getByRole("group", { name });
const radio = (name: string, choice: "Yes" | "No") =>
  within(group(name)).getByLabelText(choice) as HTMLInputElement;
const QUESTIONS = [
  "Does it write?",
  "Reads private data",
  "Reads untrusted content",
  "Sends data out",
];
const save = () => fireEvent.click(screen.getByRole("button", { name: "Save draft" }));

test("a drafted tool starts filled, with every safety question unanswered and Save refused", async () => {
  const { fetch } = show(MATCHED);
  await screen.findByRole("option", { name: /Team API/ });

  expect(screen.getByLabelText("Tool id")).toHaveProperty("value", "owner");
  expect(screen.getByLabelText("Path")).toHaveProperty("value", "/v1/owner");
  expect(screen.getByLabelText("Timeout (seconds)")).toHaveProperty("value", "12");
  expect(screen.queryByRole("switch")).toBeNull();
  for (const question of QUESTIONS) {
    expect(radio(question, "Yes").checked).toBe(false);
    expect(radio(question, "No").checked).toBe(false);
  }

  save();
  expect(await screen.findAllByText("Answer yes or no.")).toHaveLength(4);
  expect(fetch.mock.calls.filter(([r]) => r.method === "POST")).toHaveLength(0);
});

test("a saved drafted tool sends from_draft and the answers given", async () => {
  const { fetch, onSaved } = show(MATCHED, {
    [CREATE]: () => json(201, toolVersion()),
  });
  await screen.findByRole("option", { name: /Team API/ });
  for (const question of QUESTIONS) fireEvent.click(radio(question, "No"));
  save();

  await waitFor(() => expect(onSaved).toHaveBeenCalled());
  const call = fetch.mock.calls.find(([r]) => r.method === "POST")!;
  const body = (await call[0].clone().json()) as Record<string, unknown>;
  expect(body.from_draft).toEqual({ draft_id: DRAFT_ID, item: "owner" });
  expect(body).toMatchObject({
    tool_id: "owner",
    connection_id: "team-api",
    path: "/v1/owner",
    writes: false,
    reads_private: false,
    sends_out: false,
  });
});

test("fields the file never names are marked, and what it says is beside its question", async () => {
  show(MATCHED);
  const list = await screen.findByRole("list", { name: "Fields not found in the file" });
  expect(list.textContent).toContain("team_hint");
  expect(list.textContent).toContain("Not found in the file");

  expect(screen.getByTestId("said-writes").textContent).toBe(
    "The file says (§1.1 Owner): “reads only”",
  );
  expect(screen.getByTestId("said-sends_out").textContent).toBe(
    "The agent's paraphrase, not the file's words (§1): Nothing leaves",
  );
  expect(radio("Does it write?", "No").checked).toBe(false);
});

test("the file's and the agent's words are text, never HTML", async () => {
  const hostile = '<img src=x onerror="alert(1)">';
  show(
    draftedTool({
      description: hostile,
      said_about: [{ question: "writes", says: hostile, section: "§1", verbatim: true }],
      fields_not_in_file: [hostile],
    }),
  );
  expect((await screen.findByTestId("said-writes")).textContent).toContain(hostile);
  expect(screen.getByLabelText("Description")).toHaveProperty("value", hostile);
  expect(document.querySelector("img")).toBeNull();
});

test("with no matching connection, one is added with the file's URL and the path left is shown", async () => {
  let added = false;
  const connection = {
    ...HTTP_CONNECTION,
    connection_id: "svc",
    base_url: "https://api.team.test",
  };
  const { fetch } = show(draftedTool(), {
    [CONNECTIONS_ROUTE]: () => json(200, { items: added ? [connection] : [] }),
    [`POST /tool-connections?${Q}`]: () => {
      added = true;
      return json(201, connection);
    },
  });
  expect(screen.getByLabelText("Path")).toHaveProperty("value", "/owner");

  fireEvent.click(await screen.findByRole("button", { name: "Add connection" }));
  const dialog = screen.getByRole("dialog", { name: "Add connection" });
  const url = within(dialog).getByLabelText("Base URL") as HTMLInputElement;
  expect(url.value).toBe("https://api.team.test/v1");
  expect((within(dialog).getByLabelText("Secret") as HTMLInputElement).value).toBe("");
  // The person shortens the URL: the path keeps what is left of the file's address.
  fireEvent.change(url, { target: { value: "https://api.team.test" } });
  fireEvent.change(within(dialog).getByLabelText("Id"), { target: { value: "svc" } });
  fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Service" } });
  fireEvent.change(within(dialog).getByLabelText("Secret"), { target: { value: "s3cret" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));

  await waitFor(() => expect(screen.getByLabelText("Path")).toHaveProperty("value", "/v1/owner"));
  await screen.findByRole("option", { name: /svc/ });
  expect(screen.getByLabelText("Connection")).toHaveProperty("value", "svc");
  // Adding the connection did not submit the tool's form.
  expect(screen.queryByText("Answer yes or no.")).toBeNull();
  expect(fetch.mock.calls.filter(([r]) => r.url.includes("/tools?"))).toHaveLength(0);
});

test("the path left after a base URL stops at a path boundary and a look-alike host", () => {
  expect(pathUnder("https://api.test/v1", "https://api.test/v1", "/owner")).toBe("/owner");
  expect(pathUnder("https://API.test:443/", "https://api.test/v1", "/owner")).toBe("/v1/owner");
  expect(pathUnder("https://api.test/v", "https://api.test/v1", "/owner")).toBeNull();
  expect(pathUnder("https://api.test", "https://api.test.evil.test", "/owner")).toBeNull();
  expect(pathUnder("not a url", "https://api.test", "/owner")).toBeNull();
});
