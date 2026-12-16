import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  CLAUDE,
  CONNECTIONS_PATH,
  json,
  renderWithQueries,
  stubApi,
  type Routes,
} from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import {
  GoalSheet,
  MAX_GOAL_CHARS,
  draftRequest,
  effectiveLaunch,
  fieldOfRefusal,
  goalProblems,
} from "./goal-sheet";

const navigation = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: navigation.push, replace: vi.fn() }),
}));

const WS = DEFAULT_WORKSPACE_ID;
const CREATE = `POST /architect/drafts?workspace_id=${WS}`;
const DRAFT_ID = "0b7a1c9e-4d2f-4a6b-8c3d-5e6f7a8b9c0d";
const FORM = {
  source: "describe" as const,
  file: { source: "upload" as const, name: "", size: 0, content: "", path: "" },
  goal: "Document it",
  repo: "acme/api",
  mode: "new" as const,
  name: "Docs",
  workflowId: "",
  launch: "review" as const,
  budget: "",
};

beforeEach(() => navigation.push.mockReset());
afterEach(() => vi.unstubAllGlobals());

describe("goalProblems", () => {
  test("a complete form has none", () => {
    expect(goalProblems(FORM)).toEqual({});
    expect(goalProblems({ ...FORM, mode: "edit", name: "", workflowId: "docs" })).toEqual({});
  });

  test("an empty or long goal, a bad repo and a missing base are named on their fields", () => {
    expect(goalProblems({ ...FORM, goal: "   " }).goal).toMatch(/Describe/);
    expect(goalProblems({ ...FORM, goal: "x".repeat(MAX_GOAL_CHARS + 1) }).goal).toMatch(/at most/);
    expect(goalProblems({ ...FORM, goal: "x".repeat(MAX_GOAL_CHARS) }).goal).toBeUndefined();
    expect(goalProblems({ ...FORM, repo: "not a repo" }).repo).toMatch(/owner\/name/);
    expect(goalProblems({ ...FORM, name: " " }).name).toMatch(/name/);
    expect(goalProblems({ ...FORM, mode: "edit", workflowId: "" }).workflow).toMatch(/Pick/);
  });
});

describe("draftRequest", () => {
  test("a new workflow is a base name; a change is a workflow id", () => {
    expect(draftRequest({ ...FORM, goal: "  Do it " }, "claude", "")).toEqual({
      goal: "Do it",
      repo: "acme/api",
      base: { name: "Docs" },
      provider: "claude",
      mode: "assisted",
    });
    expect(draftRequest({ ...FORM, mode: "edit", workflowId: "docs" }, "claude", "").base).toEqual({
      workflow_id: "docs",
    });
  });

  test("a Copilot draft names the connection; a Claude one never does", () => {
    expect(draftRequest(FORM, "copilot", "conn-1").copilot_connection_id).toBe("conn-1");
    expect(draftRequest(FORM, "claude", "conn-1").copilot_connection_id).toBeUndefined();
  });
});

describe("Draft and run (9.7)", () => {
  const RUN = { ...FORM, launch: "run" as const, budget: "2" };

  test("it asks for a budget in range and sends it with the mode", () => {
    expect(goalProblems(RUN)).toEqual({});
    expect(goalProblems({ ...RUN, budget: "" }).budget).toBeDefined();
    expect(goalProblems({ ...RUN, budget: "0" }).budget).toBeDefined();
    expect(goalProblems({ ...FORM, budget: "" })).toEqual({});
    const request = draftRequest(RUN, "claude", "");
    expect(request.mode).toBe("autonomous");
    expect(request.budget_usd).toBe(2);
  });

  test("it is offered only when the workspace allows it and the base is new", () => {
    expect(effectiveLaunch(RUN, true)).toBe("run");
    expect(effectiveLaunch(RUN, false)).toBe("review");
    expect(effectiveLaunch({ ...RUN, mode: "edit" }, true)).toBe("review");
    expect(effectiveLaunch({ launch: "manual", mode: "edit" }, false)).toBe("manual");
  });

  test("its refusals land on a field", () => {
    expect(fieldOfRefusal("autonomous_needs_budget")).toBe("budget");
    expect(fieldOfRefusal("autonomous_disabled")).toBe("mode");
    expect(fieldOfRefusal("autonomous_needs_new_base")).toBe("mode");
  });
});

test("a refusal code says which field it belongs on", () => {
  expect(fieldOfRefusal("goal_too_long")).toBe("goal");
  expect(fieldOfRefusal("repo_not_reachable")).toBe("repo");
  expect(fieldOfRefusal("workflow_not_found")).toBe("workflow");
  expect(fieldOfRefusal("copilot_connection_required")).toBe("provider");
  expect(fieldOfRefusal("something_else")).toBeNull();
  expect(fieldOfRefusal(null)).toBeNull();
});

function routes(extra: Routes = {}): Routes {
  return {
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE]),
    [`GET /workspaces/${WS}/provider-settings`]: () =>
      json(200, {
        default_provider: "claude",
        copilot_model: null,
        copilot_credit_usd: 0.01,
        default_copilot_credit_usd: 0.01,
      }),
    [`GET /workflows?workspace_id=${WS}`]: () =>
      json(200, {
        items: [
          {
            workflow_id: "docs",
            name: "Docs",
            description: null,
            latest_version: 1,
            created_at: "2026-11-01T10:00:00Z",
            updated_at: "2026-11-01T10:00:00Z",
          },
        ],
      }),
    ...extra,
  };
}

function show() {
  const navigate = vi.fn();
  renderWithQueries(
    <GoalSheet
      open
      onOpenChange={() => {}}
      workspaceId={WS}
      baseUrl="http://api.test"
      navigate={navigate}
    />,
  );
  return { sheet: within(screen.getByTestId("goal-sheet")), navigate };
}

function fill(sheet: ReturnType<typeof within>, goal = "Document the repo") {
  fireEvent.change(sheet.getByLabelText("Goal"), { target: { value: goal } });
  fireEvent.change(sheet.getByLabelText("Repository"), { target: { value: "acme/api" } });
  fireEvent.change(sheet.getByLabelText("Name"), { target: { value: "Docs flow" } });
}

test("an empty form shows what is missing on each field and sends nothing", async () => {
  const fetch = stubApi(routes());
  const { sheet } = show();

  fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

  expect(await sheet.findByText("Describe what the workflow should do.")).toBeDefined();
  expect(sheet.getByText("Pick a repository, as owner/name.")).toBeDefined();
  expect(sheet.getByText("Give the new workflow a name.")).toBeDefined();
  expect(sheet.getByLabelText("Goal").getAttribute("aria-invalid")).toBe("true");
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);
});

test("asking queues the draft and opens its page", async () => {
  let body: unknown;
  stubApi(
    routes({
      [CREATE]: async (request) => {
        body = await request.json();
        return json(202, { id: DRAFT_ID });
      },
    }),
  );
  const { sheet, navigate } = show();

  fill(sheet);
  fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

  await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/workflows/drafts/${DRAFT_ID}`));
  expect(body).toEqual({
    goal: "Document the repo",
    repo: "acme/api",
    base: { name: "Docs flow" },
    provider: "claude",
    mode: "assisted",
  });
});

test("changing a workflow sends its id as the base", async () => {
  let body: { base?: unknown } = {};
  stubApi(
    routes({
      [CREATE]: async (request) => {
        body = (await request.json()) as typeof body;
        return json(202, { id: DRAFT_ID });
      },
    }),
  );
  const { sheet, navigate } = show();

  fireEvent.change(sheet.getByLabelText("Goal"), { target: { value: "Add a review step" } });
  fireEvent.change(sheet.getByLabelText("Repository"), { target: { value: "acme/api" } });
  fireEvent.mouseDown(sheet.getByRole("tab", { name: "Change a workflow" }));
  fireEvent.click(sheet.getByRole("tab", { name: "Change a workflow" }));
  await sheet.findByRole("option", { name: "Docs" });
  fireEvent.change(sheet.getByLabelText("Workflow"), { target: { value: "docs" } });
  fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

  await waitFor(() => expect(navigate).toHaveBeenCalled());
  expect(body.base).toEqual({ workflow_id: "docs" });
});

test("the refusal shows on the field its code names, and the sheet stays open", async () => {
  stubApi(
    routes({
      [CREATE]: () =>
        json(422, {
          detail: { code: "repo_not_reachable", message: "The installation cannot reach acme/api" },
        }),
    }),
  );
  const { sheet, navigate } = show();

  fill(sheet);
  fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

  expect(await sheet.findByText("The installation cannot reach acme/api")).toBeDefined();
  expect(sheet.getByLabelText("Repository").getAttribute("aria-invalid")).toBe("true");
  expect(navigate).not.toHaveBeenCalled();
});

test("an unexpected failure is an alert above the footer", async () => {
  stubApi(routes({ [CREATE]: () => json(500, { detail: "Boom" }) }));
  const { sheet } = show();

  fill(sheet);
  fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

  expect(await sheet.findByText("Boom")).toBeDefined();
});

describe("a goal from a file (9.11)", () => {
  const UPLOADED = {
    source: "upload" as const,
    name: "spec.md",
    size: 12,
    content: "# Spec\n",
    path: "",
  };
  const FILE_FORM = { ...FORM, source: "file" as const, goal: "", file: UPLOADED };

  test("the file stands for the goal: a line is optional, the file is not", () => {
    expect(goalProblems(FILE_FORM)).toEqual({});
    expect(goalProblems({ ...FILE_FORM, file: { ...UPLOADED, name: "" } }).file).toMatch(/Pick/);
    expect(goalProblems({ ...FILE_FORM, file: { ...UPLOADED, size: 64 * 1024 + 1 } }).file).toMatch(
      /over 64 KB/,
    );
    expect(goalProblems({ ...FILE_FORM, goal: "x".repeat(MAX_GOAL_CHARS + 1) }).goal).toMatch(
      /at most/,
    );
    // Describing still needs the goal, whatever file was picked and left.
    expect(goalProblems({ ...FORM, goal: "", file: UPLOADED }).goal).toMatch(/Describe/);
  });

  test("the request carries the file as an upload or a repo path", () => {
    expect(draftRequest(FILE_FORM, "claude", "").goal_file).toEqual({
      source: "upload",
      name: "spec.md",
      content: "# Spec\n",
    });
    const repo = {
      ...FILE_FORM,
      file: { ...UPLOADED, source: "repo" as const, path: " docs/a.md " },
    };
    expect(draftRequest(repo, "claude", "").goal_file).toEqual({
      source: "repo",
      path: "docs/a.md",
    });
    expect(draftRequest(FORM, "claude", "").goal_file).toBeUndefined();
  });

  test("its refusals belong on the file field, and a file cannot be built by hand", () => {
    for (const code of [
      "spec_file_invalid",
      "goal_file_too_large",
      "path_invalid",
      "path_not_found",
      "not_a_file",
      "github_not_connected",
    ]) {
      expect(fieldOfRefusal(code)).toBe("file");
    }
    expect(effectiveLaunch({ launch: "manual", mode: "new", source: "file" }, false)).toBe(
      "review",
    );
    expect(effectiveLaunch({ launch: "manual", mode: "new", source: "describe" }, false)).toBe(
      "manual",
    );
  });

  test("From a file asks for the file and sends a path from the repo with no goal line", async () => {
    let body: Record<string, unknown> = {};
    stubApi(
      routes({
        [CREATE]: async (request) => {
          body = (await request.json()) as typeof body;
          return json(202, { id: DRAFT_ID });
        },
      }),
    );
    const { sheet, navigate } = show();

    fireEvent.mouseDown(sheet.getByRole("tab", { name: "From a file" }));
    fireEvent.click(sheet.getByRole("tab", { name: "From a file" }));
    fireEvent.change(sheet.getByLabelText("Repository"), { target: { value: "acme/api" } });
    fireEvent.change(sheet.getByLabelText("Name"), { target: { value: "Docs flow" } });
    expect(sheet.queryByRole("tab", { name: "Build it yourself" })).toBeNull();
    fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));
    expect(await sheet.findByText("Pick a Markdown file.")).toBeDefined();

    fireEvent.mouseDown(sheet.getByRole("tab", { name: "From the repo" }));
    fireEvent.click(sheet.getByRole("tab", { name: "From the repo" }));
    fireEvent.change(sheet.getByLabelText("Goal file: path in the repository"), {
      target: { value: "docs/spec.md" },
    });
    fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

    await waitFor(() => expect(navigate).toHaveBeenCalledWith(`/workflows/drafts/${DRAFT_ID}`));
    expect(body.goal).toBe("");
    expect(body.goal_file).toEqual({ source: "repo", path: "docs/spec.md" });
  });

  test("a path the API cannot find is shown on the file field", async () => {
    stubApi(
      routes({
        [CREATE]: () =>
          json(422, {
            detail: { code: "path_not_found", message: "docs/spec.md is not in acme/api" },
          }),
      }),
    );
    const { sheet, navigate } = show();

    fireEvent.mouseDown(sheet.getByRole("tab", { name: "From a file" }));
    fireEvent.click(sheet.getByRole("tab", { name: "From a file" }));
    fireEvent.change(sheet.getByLabelText("Repository"), { target: { value: "acme/api" } });
    fireEvent.change(sheet.getByLabelText("Name"), { target: { value: "Docs flow" } });
    fireEvent.mouseDown(sheet.getByRole("tab", { name: "From the repo" }));
    fireEvent.click(sheet.getByRole("tab", { name: "From the repo" }));
    fireEvent.change(sheet.getByLabelText("Goal file: path in the repository"), {
      target: { value: "docs/spec.md" },
    });
    fireEvent.click(sheet.getByRole("button", { name: "Draft workflow" }));

    expect(await sheet.findByText("docs/spec.md is not in acme/api")).toBeDefined();
    expect(
      sheet.getByLabelText("Goal file: path in the repository").getAttribute("aria-invalid"),
    ).toBe("true");
    expect(navigate).not.toHaveBeenCalled();
  });
});
