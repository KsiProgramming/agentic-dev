import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";

import type { ToolVersion } from "./api";
import { TestPanel } from "./test-panel";
import { WS, testResult, toolVersion } from "./tool-fixtures";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

afterEach(() => vi.unstubAllGlobals());

const TEST = `POST /tools/owner/versions/1/test?workspace_id=${WS}`;

function show(version: ToolVersion, answer: () => Response) {
  const onTested = vi.fn();
  const fetch = stubApi({ [TEST]: answer });
  renderWithQueries(
    <TestPanel workspaceId={WS} baseUrl="http://api.test" version={version} onTested={onTested} />,
  );
  return { fetch, onTested };
}

const posts = (fetch: ReturnType<typeof stubApi>) =>
  fetch.mock.calls.filter(([r]) => r.method === "POST");

async function body(fetch: ReturnType<typeof stubApi>) {
  return posts(fetch)[0]![0].clone().json();
}

test("it draws the arguments from the input schema and shows a success", async () => {
  const { fetch, onTested } = show(toolVersion({}), () => json(200, testResult()));
  fireEvent.change(screen.getByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));

  expect(await screen.findByText("The call succeeded")).toBeTruthy();
  expect(await body(fetch)).toEqual({ arguments: { path: "docs" }, write: false });
  expect(onTested).toHaveBeenCalledWith(1);
  expect(screen.getByText("HTTP 200")).toBeTruthy();
  expect(screen.getByText("2m 05s")).toBeTruthy();
  expect(screen.getByText("17 B")).toBeTruthy();
  expect(screen.getByText("21 B")).toBeTruthy();
  expect(screen.getByText(/"team-docs"/)).toBeTruthy();
  expect(screen.getByText("The arguments match the input schema.")).toBeTruthy();
  expect(screen.getByText(/No output schema/)).toBeTruthy();
});

test("a required argument is asked for before anything is sent", async () => {
  const { fetch } = show(toolVersion({}), () => json(200, testResult()));
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  expect(await screen.findByText("Path is required.")).toBeTruthy();
  expect(posts(fetch)).toHaveLength(0);
});

test("a failed call shows its code and the text as text", async () => {
  show(toolVersion({}), () =>
    json(
      200,
      testResult({
        ok: false,
        status: null,
        code: "connect_failed",
        text: "<b>not html</b>",
        data: null,
        bytes_in: 0,
      }),
    ),
  );
  fireEvent.change(screen.getByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  expect(await screen.findByText("The call failed")).toBeTruthy();
  expect(screen.getByText("connect_failed")).toBeTruthy();
  const text = screen.getByText("<b>not html</b>");
  expect(text.querySelector("b")).toBeNull();
});

test("the schema checks show their problems", async () => {
  show(toolVersion({ output_schema: { type: "object" } }), () =>
    json(
      200,
      testResult({
        input_valid: false,
        input_problem: "path is required",
        output_checked: true,
        output_valid: false,
        output_problem: "owner must be a number",
      }),
    ),
  );
  fireEvent.change(screen.getByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  expect(await screen.findByText(/path is required/)).toBeTruthy();
  expect(screen.getByText(/owner must be a number/)).toBeTruthy();
});

test("a schema the form cannot draw is tested with JSON arguments", async () => {
  const schema = { type: "object", properties: { depth: { type: "object" } } };
  const { fetch } = show(toolVersion({ input_schema: schema }), () => json(200, testResult()));
  expect(screen.getByText(/typed as JSON/)).toBeTruthy();

  fireEvent.change(screen.getByLabelText("Arguments (JSON)"), { target: { value: "[" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  expect(await screen.findByText("This is not valid JSON.")).toBeTruthy();
  expect(posts(fetch)).toHaveLength(0);

  fireEvent.change(screen.getByLabelText("Arguments (JSON)"), {
    target: { value: '{"depth": 1.5}' },
  });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  await waitFor(() => expect(posts(fetch)).toHaveLength(1));
  expect(await body(fetch)).toEqual({ arguments: { depth: 1.5 }, write: false });
});

test("a writing tool asks first, and sends write true only once confirmed", async () => {
  const { fetch, onTested } = show(toolVersion({ writes: true, sends_out: true }), () =>
    json(200, testResult()),
  );
  fireEvent.change(screen.getByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));

  expect(
    await screen.findByRole("alertdialog", { name: "This calls the endpoint for real" }),
  ).toBeTruthy();
  expect(posts(fetch)).toHaveLength(0);

  fireEvent.click(screen.getAllByRole("button", { name: "Run test" }).at(-1)!);
  await waitFor(() => expect(posts(fetch)).toHaveLength(1));
  expect(await body(fetch)).toEqual({ arguments: { path: "docs" }, write: true });
  await waitFor(() => expect(onTested).toHaveBeenCalledWith(1));
});

test("cancelling the confirmation sends nothing", async () => {
  const { fetch, onTested } = show(toolVersion({ writes: true, sends_out: true }), () =>
    json(200, testResult()),
  );
  fireEvent.change(screen.getByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(posts(fetch)).toHaveLength(0);
  expect(onTested).not.toHaveBeenCalled();
});

test("a refused test shows the server's words", async () => {
  show(toolVersion({}), () =>
    json(422, { detail: { code: "write_not_confirmed", message: "Confirm the write." } }),
  );
  fireEvent.change(screen.getByLabelText("Path"), { target: { value: "docs" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  expect(await screen.findByText("Confirm the write.")).toBeTruthy();
});

test("a number argument is a field, sent as a number", async () => {
  const schema = { type: "object", properties: { depth: { type: "number" } } };
  const { fetch } = show(toolVersion({ input_schema: schema }), () => json(200, testResult()));
  expect(screen.queryByText(/typed as JSON/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Depth (optional)"), { target: { value: "1.5" } });
  fireEvent.click(screen.getByRole("button", { name: "Run test" }));
  await waitFor(() => expect(posts(fetch)).toHaveLength(1));
  expect(await body(fetch)).toEqual({ arguments: { depth: 1.5 }, write: false });
});
