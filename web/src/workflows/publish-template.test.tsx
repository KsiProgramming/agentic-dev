import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { definition } from "@/definitions/fixtures";
import { json, renderWithQueries, stubApi, type Routes } from "@/testing/api";
import type { WorkflowSpec } from "@/runs/graph/spec-graph";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { NodeManifest } from "./node-types";
import { keyFromTitle, PublishTemplateSheet } from "./publish-template";

vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiBaseUrl: () => "http://api.test",
}));

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

afterEach(() => {
  vi.unstubAllGlobals();
  Object.values(toast).forEach((f) => f.mockReset());
});

const MANIFESTS = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/node-types.json"), "utf8"),
) as NodeManifest[];

const agent = (id: string, instructions: string) => ({
  type: "agent",
  id,
  role: id,
  instructions,
});

const SPEC = {
  spec_version: "0",
  id: "flow",
  name: "Flow",
  description: "Does the flow.",
  root: {
    type: "sequence",
    id: "main",
    steps: [
      agent("a", "Do a."),
      {
        type: "loop",
        id: "l",
        body: agent("inner", "Do inner."),
        until: "true",
        max_iterations: 2,
      },
      agent("c", "Do c."),
    ],
  },
} as unknown as WorkflowSpec;

const TEMPLATE = `/workflows/flow/template?workspace_id=${DEFAULT_WORKSPACE_ID}`;
const WITH_VERSION = `GET ${TEMPLATE}&version=3`;
const PUBLISH = `POST ${TEMPLATE}`;

const LIVE = {
  workflow_id: "flow",
  version: 2,
  template_version: 4,
  name: "Live name",
  description: "Live description.",
  icon: "rocket",
  parameters: [
    {
      key: "notes",
      title: "Notes",
      description: "Anything to add.",
      required: true,
      targets: [{ node_id: "a", path: "instructions" }],
    },
  ],
  parameters_schema: {},
  requires: ["claude"],
  published_at: "2026-12-01T10:00:00Z",
  replaces: null,
};

function show(routes: Routes = {}, evidence: object | null = { runs: 3, completed: 2 }) {
  const onOpenChange = vi.fn();
  const fetch = stubApi({
    [WITH_VERSION]: () => json(200, { live: null, history: [], evidence }),
    ...routes,
  });
  renderWithQueries(
    <PublishTemplateSheet
      open
      onOpenChange={onOpenChange}
      workspaceId={DEFAULT_WORKSPACE_ID}
      workflowId="flow"
      version={3}
      spec={SPEC}
      manifests={MANIFESTS}
    />,
  );
  return { fetch, onOpenChange };
}

/** The options of a select as text, with whether each is disabled. */
function options(select: HTMLElement) {
  return within(select)
    .getAllByRole("option")
    .map((o) => ({ text: o.textContent ?? "", disabled: (o as HTMLOptionElement).disabled }));
}

async function addParameter(title: string) {
  fireEvent.click(await screen.findByRole("button", { name: "Add parameter" }));
  fireEvent.change(screen.getAllByLabelText("Title").at(-1)!, { target: { value: title } });
}

function target(node: string, field: string, n = 1) {
  fireEvent.change(screen.getByLabelText(`Target ${n} step`), { target: { value: node } });
  fireEvent.change(screen.getByLabelText(`Target ${n} field`), { target: { value: field } });
}

test("a key follows the title as a slug", () => {
  expect(keyFromTitle("Extra notes!")).toBe("extra_notes");
  expect(keyFromTitle("1st try")).toBe("st_try");
  expect(keyFromTitle("  ")).toBe("");
});

test("it starts from the spec, shows what it needs and how often the version ran", async () => {
  show();

  expect(await screen.findByLabelText("Name")).toHaveProperty("value", "Flow");
  expect(screen.getByLabelText("Description")).toHaveProperty("value", "Does the flow.");
  expect(screen.getByTestId("requires").textContent).toContain("Claude");
  expect(screen.getByTestId("evidence").textContent).toBe("Version 3: 3 runs, 2 completed");
  expect(screen.queryByTestId("evidence-warning")).toBeNull();
  expect(screen.queryByTestId("replaces")).toBeNull();

  // The icons are one radio group, each named by its label.
  const radios = screen.getAllByRole("radio");
  expect(radios).toHaveLength(12);
  expect(screen.getByRole("radio", { name: "Workflow" })).toHaveProperty("checked", true);
  fireEvent.click(screen.getByRole("radio", { name: "Rocket" }));
  expect(screen.getByRole("radio", { name: "Rocket" })).toHaveProperty("checked", true);
  expect(screen.getByRole("radio", { name: "Workflow" })).toHaveProperty("checked", false);
});

test("a version no run completed warns, and still can be published", async () => {
  show({}, { runs: 1, completed: 0 });

  const warning = await screen.findByTestId("evidence-warning");
  expect(warning.textContent).toContain(
    "No run of version 3 has completed yet. Run it once before teammates do.",
  );
  expect(screen.getByRole("button", { name: "Publish template" })).toHaveProperty(
    "disabled",
    false,
  );
});

test("a failed load says so and retries", async () => {
  let answer = () => json(500, { detail: "down" });
  show({ [WITH_VERSION]: () => answer() });
  expect(await screen.findByText("down")).toBeDefined();

  answer = () => json(200, { live: null, history: [], evidence: null });
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByLabelText("Name")).toBeDefined();
  expect(screen.getByTestId("evidence-warning")).toBeDefined();
});

test("a parameter's fields show their kind, and what cannot be bound is disabled with why", async () => {
  show();
  await addParameter("Extra notes");

  const group = screen.getByRole("group", { name: "Parameter 1" });
  expect(within(group).getByLabelText("Key")).toHaveProperty("value", "extra_notes");

  fireEvent.change(screen.getByLabelText("Target 1 step"), { target: { value: "a" } });
  const field = options(screen.getByLabelText("Target 1 field"));
  expect(field).toContainEqual({ text: "instructions · Long text", disabled: false });
  expect(field).toContainEqual({ text: "role · Text", disabled: false });
  const refused = field.filter((o) => o.disabled);
  expect(refused.length).toBeGreaterThan(0);
  expect(refused.some((o) => o.text.startsWith("tools · "))).toBe(true);

  // The loop's iterations are a whole number.
  fireEvent.change(screen.getByLabelText("Target 1 step"), { target: { value: "l" } });
  expect(options(screen.getByLabelText("Target 1 field"))).toContainEqual({
    text: "max_iterations · Whole number",
    disabled: false,
  });
});

test("the key follows the title until it is typed by hand", async () => {
  show();
  await addParameter("Extra notes");
  const key = screen.getByLabelText("Key");
  fireEvent.change(key, { target: { value: "mine" } });
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Other title" } });
  expect(key).toHaveProperty("value", "mine");

  fireEvent.change(key, { target: { value: "Not valid" } });
  expect(screen.getByText(/Use lower-case letters, digits and _/)).toBeDefined();
  expect(screen.getByRole("button", { name: "Publish template" })).toHaveProperty("disabled", true);
});

test("another target takes the same kind of value only, and the default is shown as text", async () => {
  show();
  await addParameter("Notes");
  target("a", "instructions");
  expect(screen.getByTestId("default-value").textContent).toContain("Takes: Long text");
  expect(screen.getByTestId("default-value").textContent).toContain("Do a.");

  fireEvent.click(screen.getByRole("button", { name: "Add another target" }));
  fireEvent.change(screen.getByLabelText("Target 2 step"), { target: { value: "c" } });
  const second = options(screen.getByLabelText("Target 2 field"));
  expect(second).toContainEqual({ text: "instructions · Long text", disabled: false });
  expect(second).toContainEqual({
    text: "role · takes a different kind of value",
    disabled: true,
  });
});

test("at most eight targets", async () => {
  show();
  await addParameter("Notes");
  target("a", "instructions");
  for (let i = 0; i < 7; i++) {
    fireEvent.click(screen.getByRole("button", { name: "Add another target" }));
    target("c", "instructions", i + 2);
  }
  expect(screen.getByRole("button", { name: "Add another target" })).toHaveProperty(
    "disabled",
    true,
  );
});

test("a publish sends the form, tells the person and closes", async () => {
  const body = vi.fn();
  const { onOpenChange } = show({
    [PUBLISH]: async (request) => {
      body(await request.clone().json());
      return json(201, { ...LIVE, version: 3, template_version: 1, name: "Flow 2" });
    },
  });
  fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Flow 2" } });
  fireEvent.click(screen.getByRole("radio", { name: "Rocket" }));
  await addParameter("Extra notes");
  fireEvent.click(screen.getByRole("checkbox", { name: "Required" }));
  target("a", "instructions");

  fireEvent.click(screen.getByRole("button", { name: "Publish template" }));

  await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  expect(body).toHaveBeenCalledWith({
    version: 3,
    name: "Flow 2",
    description: "Does the flow.",
    icon: "rocket",
    parameters: [
      {
        key: "extra_notes",
        title: "Extra notes",
        description: null,
        required: true,
        targets: [{ node_id: "a", path: "instructions" }],
      },
    ],
  });
  expect(toast.success).toHaveBeenCalledWith("Published Flow 2 as template version 1");
});

test("the server's parameter issues show on their field", async () => {
  show({
    [PUBLISH]: () =>
      json(422, {
        detail: {
          code: "invalid_parameters",
          message: "parameters invalid",
          parameter_issues: [
            {
              index: 0,
              field: "targets[0]",
              code: "parameter_target_twice",
              message: "taken twice",
            },
            { index: 0, field: "key", code: "parameter_duplicate_key", message: "key in use" },
          ],
        },
      }),
  });
  await addParameter("Notes");
  target("a", "instructions");
  fireEvent.click(screen.getByRole("button", { name: "Publish template" }));

  expect(await screen.findByText("taken twice")).toBeDefined();
  expect(screen.getByText("key in use")).toBeDefined();
  expect(screen.getByLabelText("Key").getAttribute("aria-invalid")).toBe("true");
  // They are on the parameter, not in an alert of their own.
  expect(screen.queryByText("parameters invalid")).toBeNull();

  // A change to the parameters drops them.
  fireEvent.change(screen.getByLabelText("Help (optional)"), { target: { value: "x" } });
  await waitFor(() => expect(screen.queryByText("taken twice")).toBeNull());
});

test("a version that cannot be published says why", async () => {
  show({
    [PUBLISH]: () =>
      json(422, {
        detail: {
          code: "cannot_publish",
          message: "Version 3 cannot be published",
          issues: [{ code: "unknown_tool", path: "root", message: "tool x is not known" }],
        },
      }),
  });
  fireEvent.click(await screen.findByRole("button", { name: "Publish template" }));

  expect(await screen.findByText("Version 3 cannot be published")).toBeDefined();
  expect(screen.getByText("tool x is not known")).toBeDefined();
});

test("a parameter is checked as it is made", async () => {
  show();
  await addParameter("One");
  target("a", "instructions");
  fireEvent.click(screen.getByRole("button", { name: "Add parameter" }));
  fireEvent.change(screen.getAllByLabelText("Title")[1], { target: { value: "Two" } });
  const second = screen.getByRole("group", { name: "Parameter 2" });
  fireEvent.change(within(second).getByLabelText("Target 1 step"), { target: { value: "a" } });
  fireEvent.change(within(second).getByLabelText("Target 1 field"), {
    target: { value: "instructions" },
  });

  expect(within(second).getByText(/set by two parameters/)).toBeDefined();
  expect(screen.getByRole("button", { name: "Publish template" })).toHaveProperty("disabled", true);

  fireEvent.click(screen.getByRole("button", { name: "Remove parameter 2" }));
  expect(screen.getByRole("button", { name: "Publish template" })).toHaveProperty(
    "disabled",
    false,
  );
});

test("publishing again starts from the live template and says what it replaces", async () => {
  show({
    [WITH_VERSION]: () =>
      json(200, { live: LIVE, history: [], evidence: { runs: 1, completed: 1 } }),
  });

  expect(await screen.findByLabelText("Name")).toHaveProperty("value", "Live name");
  expect(screen.getByLabelText("Description")).toHaveProperty("value", "Live description.");
  expect(screen.getByRole("radio", { name: "Rocket" })).toHaveProperty("checked", true);
  expect(screen.getByTestId("replaces").textContent).toBe(
    "Publishing replaces template version 4.",
  );
  const group = screen.getByRole("group", { name: "Parameter 1" });
  expect(within(group).getByLabelText("Title")).toHaveProperty("value", "Notes");
  expect(within(group).getByLabelText("Key")).toHaveProperty("value", "notes");
  expect(within(group).getByLabelText("Help (optional)")).toHaveProperty(
    "value",
    "Anything to add.",
  );
  expect(
    within(group).getByRole("checkbox", { name: "Required" }).getAttribute("aria-checked"),
  ).toBe("true");
  expect(within(group).getByLabelText("Target 1 step")).toHaveProperty("value", "a");
  expect(within(group).getByLabelText("Target 1 field")).toHaveProperty("value", "instructions");
});

const DRAFT_ID = "9a9a9a9a-1111-4222-8333-444444444444";
const Q = `workspace_id=${DEFAULT_WORKSPACE_ID}`;
const DRAFTED = definition({
  kind: "template",
  tools: null,
  template: {
    name: "Drafted name",
    description: "Drafted description.",
    icon: "rocket",
    parameters: [
      {
        key: "notes",
        title: "Notes",
        required: true,
        targets: [{ node_id: "a", path: "instructions" }],
      },
    ],
  },
});

/** Asks for a draft from an uploaded file in the sheet. */
async function fillFromFile() {
  fireEvent.click(await screen.findByRole("button", { name: "Fill from a file" }));
  const file = new File(["# Flow"], "flow.md", { type: "text/markdown" });
  Object.defineProperty(file, "text", { value: async () => "# Flow" });
  fireEvent.change(screen.getByLabelText("Markdown file: Markdown file"), {
    target: { files: [file] },
  });
  await screen.findByText(/flow\.md/);
  fireEvent.click(screen.getByRole("button", { name: "Draft from this file" }));
}

function showDrafting() {
  const none = () => json(404, { detail: "none" });
  const routes: Routes = {
    [WITH_VERSION]: () => json(200, { live: null, history: [], evidence: null }),
    [`POST /definition-drafts?${Q}`]: () => json(202, DRAFTED),
    [`GET /definition-drafts/${DRAFT_ID}?${Q}`]: () => json(200, DRAFTED),
    [PUBLISH]: () => json(201, { ...LIVE, name: "Drafted name" }),
  };
  return show(new Proxy<Routes>(routes, { get: (found, key: string) => found[key] ?? none }));
}

test("a draft from a file fills an untouched sheet, and publishing marks it saved", async () => {
  const { fetch } = showDrafting();
  await fillFromFile();

  await waitFor(() =>
    expect(screen.getByLabelText("Name")).toHaveProperty("value", "Drafted name"),
  );
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(screen.getByRole("group", { name: "Parameter 1" })).toBeDefined();
  expect(screen.getByRole("radio", { name: "Rocket" })).toHaveProperty("checked", true);

  fireEvent.click(screen.getByRole("button", { name: "Publish template" }));
  await waitFor(() => expect(toast.success).toHaveBeenCalled());
  const call = fetch.mock.calls.find(([r]) => r.method === "POST" && r.url.includes("/template"))!;
  const body = (await call[0].clone().json()) as Record<string, unknown>;
  expect(body.from_draft).toEqual({ draft_id: DRAFT_ID, item: "template" });
  expect(body.name).toBe("Drafted name");
});

test("a draft asks before it replaces what the person typed", async () => {
  showDrafting();
  fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "My name" } });
  await fillFromFile();

  const dialog = await screen.findByRole("alertdialog");
  expect(screen.getByLabelText("Name", { selector: "input" })).toHaveProperty("value", "My name");
  fireEvent.click(within(dialog).getByRole("button", { name: "Keep mine" }));
  expect(screen.getByLabelText("Name")).toHaveProperty("value", "My name");

  fireEvent.click(screen.getByRole("button", { name: "Fill the fields again" }));
  fireEvent.click(
    within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Replace" }),
  );
  expect(screen.getByLabelText("Name")).toHaveProperty("value", "Drafted name");
});

test("a team prompt's arguments are offered, set or not, and its instructions are not", async () => {
  const spec = {
    ...SPEC,
    root: {
      type: "sequence",
      id: "main",
      steps: [
        {
          type: "agent",
          id: "a",
          role: "a",
          instructions_from: { prompt: "review-change", version: 1, arguments: { area: "x" } },
        },
      ],
    },
  } as unknown as WorkflowSpec;
  stubApi({
    [WITH_VERSION]: () => json(200, { live: null, history: [], evidence: null }),
    [`GET /prompts/review-change/versions?workspace_id=${DEFAULT_WORKSPACE_ID}`]: () =>
      json(200, { items: [{ version: 1, arguments: [{ name: "area" }, { name: "tone" }] }] }),
  });
  renderWithQueries(
    <PublishTemplateSheet
      open
      onOpenChange={vi.fn()}
      workspaceId={DEFAULT_WORKSPACE_ID}
      workflowId="flow"
      version={3}
      spec={spec}
      manifests={MANIFESTS}
    />,
  );
  await addParameter("Area");
  fireEvent.change(screen.getByLabelText("Target 1 step"), { target: { value: "a" } });

  await waitFor(() =>
    expect(options(screen.getByLabelText("Target 1 field"))).toContainEqual({
      text: "instructions_from.arguments.tone · Long text",
      disabled: false,
    }),
  );
  const fields = options(screen.getByLabelText("Target 1 field"));
  expect(fields).toContainEqual({
    text: "instructions_from.arguments.area · Long text",
    disabled: false,
  });
  expect(fields.find((f) => f.text.startsWith("instructions · "))?.disabled).toBe(true);
});
