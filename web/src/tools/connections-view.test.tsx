import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { AddConnectionDialog, CONNECTION_ERROR_FIELDS, errorField } from "./add-connection-dialog";
import { ApiError } from "@/api/errors";
import type { ToolConnection } from "./api";
import { ConnectionsView } from "./connections-view";

afterEach(() => vi.unstubAllGlobals());

const LIST = `/tool-connections?workspace_id=${DEFAULT_WORKSPACE_ID}`;
const SECRET = (id: string) =>
  `/tool-connections/${id}/secret?workspace_id=${DEFAULT_WORKSPACE_ID}`;

const connection = (over: Partial<ToolConnection>): ToolConnection => ({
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
  ...over,
});

function show(routes: Routes, adding = false) {
  const fetch = stubApi(routes);
  const onAdd = vi.fn();
  const onOpenChange = vi.fn();
  renderWithQueries(
    <>
      <ConnectionsView workspaceId={DEFAULT_WORKSPACE_ID} baseUrl="http://api.test" onAdd={onAdd} />
      {adding ? (
        <AddConnectionDialog
          open
          onOpenChange={onOpenChange}
          workspaceId={DEFAULT_WORKSPACE_ID}
          baseUrl="http://api.test"
        />
      ) : null}
    </>,
  );
  return { fetch, onAdd, onOpenChange };
}

function bodyOf(fetch: ReturnType<typeof stubApi>, method: string) {
  const request = fetch.mock.calls.map(([r]) => r).find((r) => r.method === method)!;
  return request.clone().json() as Promise<Record<string, unknown>>;
}

function fill(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

test("cards show the secret state: set with its hint, or needed", async () => {
  show({
    [`GET ${LIST}`]: () =>
      json(200, {
        items: [
          connection({}),
          connection({
            connection_id: "docs",
            name: "Docs MCP",
            kind: "mcp",
            auth: "header",
            header_name: "X-Api-Key",
            has_secret: false,
            key_hint: null,
          }),
          connection({
            connection_id: "open",
            name: "Open API",
            auth: "none",
            has_secret: false,
            key_hint: null,
          }),
        ],
      }),
  });

  const team = within(await screen.findByTestId("connection-team-api"));
  expect(team.getByTestId("secret-state").textContent).toBe("Secret set · …wxyz");
  expect(team.getByText("https://api.example.com")).toBeDefined();
  expect(team.getByText(/Bearer token/)).toBeDefined();
  expect(team.getByRole("button", { name: /Replace secret/ })).toBeDefined();

  const docs = within(screen.getByTestId("connection-docs"));
  expect(docs.getByTestId("secret-state").textContent).toBe("Needs a secret");
  expect(docs.getByText("Needs attention")).toBeDefined();
  expect(docs.getByText(/Header X-Api-Key/)).toBeDefined();
  expect(docs.getByText("MCP")).toBeDefined();
  // Only an MCP server can be explored (15.8).
  expect(docs.getByRole("link", { name: /Explore/ }).getAttribute("href")).toBe(
    "/tools/connections/docs",
  );
  expect(team.queryByRole("link", { name: /Explore/ })).toBeNull();

  const open = within(screen.getByTestId("connection-open"));
  expect(open.queryByTestId("secret-state")).toBeNull();
  expect(open.queryByRole("button", { name: /Replace secret/ })).toBeNull();
  expect(open.queryByText("Needs attention")).toBeNull();
});

test("no connections: an empty state with Add connection", async () => {
  const { onAdd } = show({ [`GET ${LIST}`]: () => json(200, { items: [] }) });

  expect(await screen.findByText("No connections yet.")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Add connection" }));
  expect(onAdd).toHaveBeenCalled();
});

test("a failed load shows the error and Retry", async () => {
  let calls = 0;
  show({
    [`GET ${LIST}`]: () => {
      calls += 1;
      return calls === 1 ? json(500, { detail: "down" }) : json(200, { items: [connection({})] });
    },
  });

  expect(await screen.findByText("down")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Team API")).toBeDefined();
});

test("it shows a skeleton while loading", () => {
  show({ [`GET ${LIST}`]: () => new Promise<Response>(() => {}) });
  expect(screen.getByText("Loading connections…")).toBeDefined();
});

test("Add connection sends the body, with the secret in a password field", async () => {
  const { fetch, onOpenChange } = show(
    {
      [`GET ${LIST}`]: () => json(200, { items: [] }),
      [`POST ${LIST}`]: () => json(201, connection({})),
    },
    true,
  );

  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  expect(within(dialog).getByText(/can never change after/)).toBeDefined();
  expect(screen.getByLabelText("Secret").getAttribute("type")).toBe("password");
  expect(screen.getByLabelText("Secret").getAttribute("autocomplete")).toBe("off");
  expect((screen.getByLabelText("Secret") as HTMLInputElement).value).toBe("");

  fill("Id", "team-api");
  fill("Name", "Team API");
  fill("Base URL", "https://api.example.com");
  fill("Secret", "s3cret-token");
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));

  await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  expect(await bodyOf(fetch, "POST")).toEqual({
    connection_id: "team-api",
    name: "Team API",
    kind: "http",
    base_url: "https://api.example.com",
    auth: "bearer",
    header_name: null,
    secret: "s3cret-token",
  });
});

test("auth none sends no secret, and header auth asks for a header name", async () => {
  const { fetch } = show(
    {
      [`GET ${LIST}`]: () => json(200, { items: [] }),
      [`POST ${LIST}`]: () => json(201, connection({})),
    },
    true,
  );
  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  fill("Id", "open");
  fill("Name", "Open");
  fill("Base URL", "https://open.example.com");

  fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "header" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));
  expect(await screen.findByText("Name the header.")).toBeDefined();
  expect(await screen.findByText("Enter the secret to send.")).toBeDefined();
  expect(requested(fetch).filter((r) => r.startsWith("POST"))).toEqual([]);

  fireEvent.change(screen.getByLabelText("Authentication"), { target: { value: "none" } });
  expect(screen.queryByLabelText("Secret")).toBeNull();
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));
  await waitFor(() => expect(requested(fetch)).toContain(`POST ${LIST}`));
  expect(await bodyOf(fetch, "POST")).toMatchObject({
    auth: "none",
    header_name: null,
    secret: null,
  });
});

test("an invalid id is refused before any request", async () => {
  const { fetch } = show({ [`GET ${LIST}`]: () => json(200, { items: [] }) }, true);
  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  fill("Id", "Team_API");
  fill("Name", "x");
  fill("Base URL", "https://a.example.com");
  fill("Secret", "s");
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));

  expect(await screen.findByText(/Use lowercase letters, digits and hyphens/)).toBeDefined();
  expect(requested(fetch)).not.toContain(`POST ${LIST}`);
});

test("server codes land on the field they name", async () => {
  show(
    {
      [`GET ${LIST}`]: () => json(200, { items: [] }),
      [`POST ${LIST}`]: () =>
        json(409, { detail: { code: "connection_exists", message: "Already there." } }),
    },
    true,
  );
  const dialog = await screen.findByRole("dialog", { name: "Add connection" });
  fill("Id", "team-api");
  fill("Name", "Team");
  fill("Base URL", "https://a.example.com");
  fill("Secret", "s");
  fireEvent.click(within(dialog).getByRole("button", { name: "Add connection" }));

  const message = await screen.findByText("Already there.");
  const field = screen.getByLabelText("Id");
  expect(field.getAttribute("aria-invalid")).toBe("true");
  const describedBy = field.getAttribute("aria-describedby") ?? "";
  expect(describedBy.split(" ").some((id) => document.getElementById(id)?.contains(message))).toBe(
    true,
  );
});

test("every store code maps to a field, and unknown ones to none", () => {
  const err = (code: string) => new ApiError(422, { detail: { code, message: "m" } }, "x");
  expect(errorField(err("base_url_invalid"))).toBe("base_url");
  expect(errorField(err("secret_required"))).toBe("secret");
  expect(errorField(err("secret_not_allowed"))).toBe("secret");
  expect(errorField(err("header_name_invalid"))).toBe("header_name");
  expect(errorField(err("connection_id_invalid"))).toBe("connection_id");
  expect(errorField(err("something_else"))).toBeNull();
  expect(
    errorField(new ApiError(422, { detail: [{ loc: ["body", "name"], msg: "bad" }] }, "x")),
  ).toBe("name");
  for (const code of [
    "connection_id_invalid",
    "name_invalid",
    "kind_invalid",
    "auth_invalid",
    "base_url_invalid",
    "header_name_invalid",
    "secret_required",
    "secret_not_allowed",
    "connection_exists",
  ]) {
    expect(CONNECTION_ERROR_FIELDS).toHaveProperty(code);
  }
});

test("Replace secret sends only {secret} and never shows the stored value", async () => {
  const { fetch } = show({
    [`GET ${LIST}`]: () => json(200, { items: [connection({})] }),
    [`PUT ${SECRET("team-api")}`]: () => json(200, connection({ key_hint: "9999" })),
  });

  fireEvent.click(await screen.findByRole("button", { name: /Replace secret/ }));
  const dialog = await screen.findByRole("dialog", { name: "Replace secret" });
  const input = within(dialog).getByLabelText("New secret") as HTMLInputElement;
  expect(input.type).toBe("password");
  expect(input.value).toBe("");
  expect(dialog.textContent).not.toContain("wxyz");

  fireEvent.click(within(dialog).getByRole("button", { name: "Replace secret" }));
  expect(await within(dialog).findByText("Enter the new secret.")).toBeDefined();

  fireEvent.change(input, { target: { value: "n3w-secret" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Replace secret" }));

  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const body = await bodyOf(fetch, "PUT");
  expect(Object.keys(body)).toEqual(["secret"]);
  expect(body.secret).toBe("n3w-secret");

  // Reopened, the field is empty again.
  fireEvent.click(await screen.findByRole("button", { name: /Replace secret/ }));
  const again = await screen.findByRole("dialog", { name: "Replace secret" });
  expect((within(again).getByLabelText("New secret") as HTMLInputElement).value).toBe("");
});
