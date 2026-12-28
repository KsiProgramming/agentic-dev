import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, requested, stubApi, type Routes } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { GoldenCasesSheet } from "./golden-cases-sheet";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

const WS = `workspace_id=${DEFAULT_WORKSPACE_ID}`;
const CASES = `GET /workflows/flow/cases?${WS}`;
const ADD = `POST /workflows/flow/cases?${WS}`;

const SEALED = {
  id: "secret",
  sealed: true,
  definition: null,
  last_result: { case: "secret", version: 2, side: "new", attempt: 1, status: "failed" },
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

function show(routes: Routes = {}, items: object[] = [SEALED]) {
  const fetch = stubApi({
    [CASES]: () => json(200, { items, max_cases: 20 }),
    [`GET /workflows/flow/rubric?${WS}`]: () => json(200, { rubric: null }),
    ...routes,
  });
  renderWithQueries(
    <GoldenCasesSheet
      open
      onOpenChange={() => {}}
      workspaceId={DEFAULT_WORKSPACE_ID}
      workflowId="flow"
    />,
  );
  return { fetch };
}

test("a sealed case shows its name and result only, and deleting it asks first", async () => {
  const { fetch } = show({
    [`DELETE /workflows/flow/cases/secret?${WS}`]: () => new Response(null, { status: 204 }),
  });
  const row = within(await screen.findByTestId("case-secret"));
  expect(row.getByText("Sealed")).toBeTruthy();
  expect(row.getByText("Failed")).toBeTruthy();
  expect(row.queryByRole("list", { name: "Checks that failed" })).toBeNull();

  fireEvent.click(row.getByRole("button", { name: "Delete case secret" }));
  expect(requested(fetch).some((r) => r.startsWith("DELETE"))).toBe(false);
  const dialog = within(screen.getByRole("alertdialog"));
  fireEvent.click(dialog.getByRole("button", { name: "Delete" }));
  await waitFor(() =>
    expect(requested(fetch)).toContain(`DELETE /workflows/flow/cases/secret?${WS}`),
  );
});

test("a case is added from JSON, and the server's problems are listed", async () => {
  const { fetch } = show(
    {
      [ADD]: () =>
        json(422, {
          detail: {
            code: "case_does_not_fit",
            message: "the case cannot be run on the workflow's latest version",
            problems: ["`min_judge` needs a rubric on the workflow"],
          },
        }),
    },
    [],
  );
  await screen.findByText("No golden cases yet.");
  const box = screen.getByLabelText("Case JSON");
  fireEvent.change(box, { target: { value: "nonsense" } });
  fireEvent.click(screen.getByRole("button", { name: "Add case" }));
  expect(await screen.findByText("This is not a JSON object.")).toBeTruthy();

  fireEvent.change(box, { target: { value: '{"id":"a"}' } });
  fireEvent.click(screen.getByRole("checkbox", { name: "Sealed" }));
  fireEvent.click(screen.getByRole("button", { name: "Add case" }));
  const problems = await screen.findByRole("list", { name: "Problems" });
  expect(problems.textContent).toBe("`min_judge` needs a rubric on the workflow");
  const sent = fetch.mock.calls.find(([r]) => r.method === "POST")![0];
  expect(await sent.json()).toEqual({ case: { id: "a" }, sealed: true });
});

test("replacing a case asks before it overwrites", async () => {
  const PUT = `PUT /workflows/flow/cases/secret?${WS}`;
  const { fetch } = show({ [PUT]: () => json(200, SEALED) });
  fireEvent.click(await screen.findByRole("button", { name: "Replace case secret" }));
  fireEvent.change(screen.getByLabelText("Case JSON"), { target: { value: '{"id":"secret"}' } });
  fireEvent.click(screen.getByRole("button", { name: "Replace case" }));

  const dialog = within(await screen.findByRole("alertdialog"));
  expect(requested(fetch)).not.toContain(PUT);
  fireEvent.click(dialog.getByRole("button", { name: "Replace" }));
  await waitFor(() => expect(requested(fetch)).toContain(PUT));
});

test("says that without a judge floor a thinner answer can pass", async () => {
  show({}, [{ ...SEALED, id: "open", sealed: false, definition: {}, last_result: null }]);
  expect((await screen.findByTestId("judge-floor-note")).textContent).toContain(
    "No case sets a judge floor (min_judge). Without one, only the fixed checks are compared",
  );
  expect(screen.getByText(/and needs a rubric/)).toBeTruthy();
});
