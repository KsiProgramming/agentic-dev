import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import {
  CLAUDE,
  CONNECTIONS_PATH,
  GITHUB,
  json,
  renderWithQueries,
  REPOS,
  REPOS_PATH,
  stubApi,
} from "@/testing/api";
import type { WorkflowSpec } from "@/runs/graph/spec-graph";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { WorkflowRunSheet } from "./new-run-sheet";
import { workflowRequires } from "./readiness";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const RUN_ID = "00000000-0000-0000-0000-0000000000b2";

const spec = (steps: unknown[]) =>
  ({ id: "docs", name: "Docs", root: { type: "sequence", id: "main", steps } }) as WorkflowSpec;

test("a stored workflow needs Claude for its agents and GitHub for repo tools", () => {
  const writer = { type: "agent", id: "w", role: "w", instructions: "Write." };
  expect(workflowRequires(spec([writer]))).toEqual(["claude"]);
  expect(workflowRequires(spec([{ ...writer, tools: ["repo.read"] }]))).toEqual([
    "claude",
    "github",
  ]);
  expect(workflowRequires(spec([{ type: "tool", id: "t", tool: "scan.secrets" }]))).toEqual([
    "github",
  ]);
  const hub = { role: "Lead", instructions: "Plan.", tools: ["repo.read_file"] };
  const tool = { type: "tool", id: "t", tool: "scan.secrets" };
  const lead = {
    type: "orchestrator",
    id: "o",
    hub,
    body: tool,
    max_workers: 1,
    max_concurrency: 1,
  };
  expect(workflowRequires(spec([lead]))).toEqual(["claude", "github"]);
});

test("starting runs the stored version with its input, then opens the run", async () => {
  const fetch = stubApi({
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
    [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
    "POST /runs": () => json(202, { run_id: RUN_ID }),
  });
  const navigate = vi.fn();
  renderWithQueries(
    <WorkflowRunSheet
      open
      onOpenChange={() => {}}
      workflow={{ id: "docs", version: 2, name: "Docs", requires: ["claude", "github"] }}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
      navigate={navigate}
    />,
  );
  const sheet = within(screen.getByTestId("workflow-run-sheet"));

  expect(sheet.getByRole("heading", { name: "New run: Docs" })).toBeDefined();
  expect(sheet.getByText(/Runs version 2 of/).textContent).toBe("Runs version 2 of docs.");
  fireEvent.click(await sheet.findByRole("combobox", { name: "Repository" }));
  fireEvent.click(await screen.findByRole("option", { name: /acme\/web/ }));
  fireEvent.change(sheet.getByLabelText("Input"), { target: { value: "Cover the API." } });
  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));

  await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(await post?.json()).toEqual({
    stored_workflow: { id: "docs", version: 2 },
    input: "Cover the API.",
    repo: { url: "https://github.com/acme/web" },
    workspace_id: DEFAULT_WORKSPACE_ID,
    trigger: "manual",
    budget_usd: null,
    provider: "claude",
  });
});

test("a workflow that needs an input names it, shows its example and will not start without it", async () => {
  const fetch = stubApi({
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
    [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
    "POST /runs": () => json(202, { run_id: RUN_ID }),
  });
  const navigate = vi.fn();
  renderWithQueries(
    <WorkflowRunSheet
      open
      onOpenChange={() => {}}
      workflow={{
        id: "team-review-pr",
        version: 2,
        name: "Team change",
        requires: ["claude", "github"],
        input: {
          required: true,
          label: "What should the team change?",
          description: "The change to make, in a few sentences.",
          example: "Add rate limiting to the login endpoint.",
        },
      }}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
      navigate={navigate}
    />,
  );
  const sheet = within(screen.getByTestId("workflow-run-sheet"));
  fireEvent.click(await sheet.findByRole("combobox", { name: "Repository" }));
  fireEvent.click(await screen.findByRole("option", { name: /acme\/web/ }));

  const field = sheet.getByLabelText("What should the team change?");
  expect(field.getAttribute("placeholder")).toBe("e.g. Add rate limiting to the login endpoint.");
  expect(field.getAttribute("aria-required")).toBe("true");
  expect(sheet.getByText("The change to make, in a few sentences.")).toBeDefined();

  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));
  expect(await sheet.findByText("This workflow needs it to know what to do.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);

  fireEvent.change(field, { target: { value: "Add rate limiting." } });
  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));
  await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
});

test("a workflow started from a Jira issue asks for its key on one line", async () => {
  const fetch = stubApi({
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
    [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
    "POST /runs": () => json(202, { run_id: RUN_ID }),
  });
  const navigate = vi.fn();
  renderWithQueries(
    <WorkflowRunSheet
      open
      onOpenChange={() => {}}
      workflow={{
        id: "sdd",
        version: 1,
        name: "Build from a Jira issue",
        requires: ["claude", "github"],
        input: {
          required: true,
          label: "Which Jira issue?",
          example: "PROJ-12",
          kind: "jira_issue",
        },
      }}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
      navigate={navigate}
    />,
  );
  const sheet = within(screen.getByTestId("workflow-run-sheet"));
  fireEvent.click(await sheet.findByRole("combobox", { name: "Repository" }));
  fireEvent.click(await screen.findByRole("option", { name: /acme\/web/ }));

  const field = sheet.getByLabelText("Which Jira issue?");
  expect(field.tagName).toBe("INPUT");
  expect(field.className).toContain("font-mono");
  fireEvent.change(field, { target: { value: "fix the login page" } });
  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));
  expect(await sheet.findByText("Give one Jira issue's key, such as PROJ-12.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);

  fireEvent.change(field, { target: { value: "PROJ-12" } });
  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));
  await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
});

/** Clicks Start run once the connections are known and it is enabled. */
async function start(sheet: ReturnType<typeof within>) {
  await waitFor(() =>
    expect((sheet.getByRole("button", { name: "Start run" }) as HTMLButtonElement).disabled).toBe(
      false,
    ),
  );
  fireEvent.click(sheet.getByRole("button", { name: "Start run" }));
}

const PARAMETERS = {
  type: "object",
  properties: {
    focus: { type: "string", title: "Focus", default: "security", description: "What to audit." },
    depth: { type: "integer", title: "Depth", minimum: 1, maximum: 5 },
  },
  required: ["depth"],
};

function parameterSheet(navigate = vi.fn()) {
  renderWithQueries(
    <WorkflowRunSheet
      open
      onOpenChange={() => {}}
      workflow={{ id: "audit-1", version: 4, name: "Audit", requires: ["claude"] }}
      parameters={PARAMETERS}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
      navigate={navigate}
    />,
  );
  return within(screen.getByTestId("workflow-run-sheet"));
}

const RUN_ROUTES = (post: () => Response) => ({
  [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
  [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
  "POST /runs": post,
});

test("a published template's parameters are drawn above the input, prefilled, and sent with the run", async () => {
  const fetch = stubApi(RUN_ROUTES(() => json(202, { run_id: RUN_ID })));
  const navigate = vi.fn();
  const sheet = parameterSheet(navigate);

  const group = within(sheet.getByRole("group", { name: "Parameters" }));
  const focus = group.getByLabelText("Focus (optional)") as HTMLInputElement;
  expect(focus.value).toBe("security");
  expect(group.getByText("What to audit.")).toBeDefined();
  expect(
    sheet.getByLabelText("Input").compareDocumentPosition(focus) & Node.DOCUMENT_POSITION_PRECEDING,
  ).toBeTruthy();

  // A required parameter is checked before anything is sent.
  await start(sheet);
  await waitFor(() => expect(group.getByRole("alert")).toBeDefined());
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);

  fireEvent.change(focus, { target: { value: "" } });
  fireEvent.change(group.getByLabelText("Depth"), { target: { value: "3" } });
  await start(sheet);
  await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  const body = (await post?.json()) as { stored_workflow: unknown };
  // The empty optional one is left out, so the server applies its default.
  expect(body.stored_workflow).toEqual({ id: "audit-1", version: 4, parameters: { depth: 3 } });
});

test("a refused value is shown on its own parameter", async () => {
  stubApi(
    RUN_ROUTES(() =>
      json(422, {
        detail: [
          {
            loc: ["body", "stored_workflow", "parameters", "depth"],
            msg: "Must be at most 5.",
            type: "value_error",
          },
        ],
      }),
    ),
  );
  const sheet = parameterSheet();
  fireEvent.change(sheet.getByLabelText("Depth"), { target: { value: "3" } });
  await start(sheet);

  const alert = await sheet.findByText("Must be at most 5.");
  expect(alert.closest("[role=alert]")).not.toBeNull();
  expect(sheet.getByLabelText("Depth").getAttribute("aria-invalid")).toBe("true");
});

test("a template that is no longer offered says to reopen it", async () => {
  stubApi(
    RUN_ROUTES(() =>
      json(409, { detail: "template_not_offered: version 4 is not the live template." }),
    ),
  );
  const sheet = parameterSheet();
  fireEvent.change(sheet.getByLabelText("Depth"), { target: { value: "3" } });
  await start(sheet);

  expect(
    await sheet.findByText("This template changed; reopen it from the gallery."),
  ).toBeDefined();
});

test("parameters that cannot be drawn show an error, not a partial form", () => {
  renderWithQueries(
    <WorkflowRunSheet
      open
      onOpenChange={() => {}}
      workflow={{ id: "audit-1", version: 4, name: "Audit", requires: ["claude"] }}
      parameters={{ type: "array" }}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
    />,
  );
  const sheet = within(screen.getByTestId("workflow-run-sheet"));
  expect(sheet.getByText(/parameters cannot be shown here/)).toBeDefined();
  expect(sheet.queryByLabelText("Input")).toBeNull();
  expect((sheet.getByRole("button", { name: "Start run" }) as HTMLButtonElement).disabled).toBe(
    true,
  );
});

test("without parameters the body has no parameters key and no group", async () => {
  const fetch = stubApi(RUN_ROUTES(() => json(202, { run_id: RUN_ID })));
  const navigate = vi.fn();
  renderWithQueries(
    <WorkflowRunSheet
      open
      onOpenChange={() => {}}
      workflow={{ id: "docs", version: 2, name: "Docs", requires: ["claude"] }}
      workspaceId={DEFAULT_WORKSPACE_ID}
      baseUrl="http://api.test"
      navigate={navigate}
    />,
  );
  const sheet = within(screen.getByTestId("workflow-run-sheet"));
  expect(sheet.queryByRole("group", { name: "Parameters" })).toBeNull();
  await start(sheet);
  await waitFor(() => expect(navigate).toHaveBeenCalled());
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(((await post?.json()) as { stored_workflow: unknown }).stored_workflow).toEqual({
    id: "docs",
    version: 2,
  });
});
