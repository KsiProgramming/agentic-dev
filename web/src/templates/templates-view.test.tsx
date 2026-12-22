import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import {
  CLAUDE,
  CONNECTIONS_PATH,
  DOCS_TEMPLATE,
  GITHUB,
  json,
  noGithub,
  renderWithQueries,
  REPOS,
  REPOS_PATH,
  requested,
  stubApi,
  type Routes,
} from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { TemplatesView } from "./templates-view";

const navigation = vi.hoisted(() => ({
  search: new URLSearchParams(),
  replace: vi.fn(),
  push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => navigation.search,
  usePathname: () => "/templates",
  useRouter: () => ({ replace: navigation.replace, push: navigation.push }),
}));

/** The gallery asks for the workspace's templates as well (9.9): the same answer, scoped. */
const SCOPED_TEMPLATES = `GET /templates?workspace_id=${DEFAULT_WORKSPACE_ID}`;

function stub(routes: Routes) {
  const own = routes["GET /templates"];
  return stubApi(own ? { ...routes, [SCOPED_TEMPLATES]: own } : routes);
}

const RUN_ID = "00000000-0000-0000-0000-0000000000a1";

beforeEach(() => {
  navigation.search = new URLSearchParams();
  navigation.replace.mockReset();
  navigation.push.mockReset();
  window.localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function connected(extra: Routes = {}): Routes {
  return {
    "GET /templates": () => json(200, [DOCS_TEMPLATE]),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
    [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
    ...extra,
  };
}

function show(template?: string) {
  if (template) navigation.search = new URLSearchParams({ template });
  return renderWithQueries(<TemplatesView baseUrl="http://api.test" />);
}

function sheet() {
  return within(screen.getByTestId("new-run-sheet"));
}

async function pickRepo(name: string) {
  fireEvent.click(await sheet().findByRole("combobox", { name: "Repository" }));
  fireEvent.click(await screen.findByRole("option", { name: new RegExp(name) }));
}

test("the gallery shows each template with the connections it requires", async () => {
  stub({ ...connected(), [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE]) });
  show();

  const card = within(await screen.findByTestId("template-card"));
  expect(card.getByRole("heading", { name: "Generate docs" })).toBeDefined();
  expect(card.getByText("Claude").parentElement?.textContent).toContain("connected");
  expect(card.getByText("GitHub").parentElement?.textContent).toContain("not connected");

  fireEvent.click(card.getByRole("button", { name: /Start/ }));
  expect(navigation.replace).toHaveBeenCalledWith("/templates?template=generate-docs", {
    scroll: false,
  });
});

test("a missing connection is listed before you start, and Start run stays disabled", async () => {
  stub({
    ...connected(),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, []),
    [`GET ${REPOS_PATH}`]: noGithub,
  });
  show("generate-docs");

  const checklist = within(await sheet().findByTestId("connection-checklist"));
  await waitFor(() =>
    expect(checklist.getAllByText("Not connected", { exact: false })).toHaveLength(2),
  );
  expect(checklist.getByRole("button", { name: "Add key" })).toBeDefined();
  expect(checklist.getByRole("button", { name: "Connect GitHub" })).toBeDefined();
  expect(sheet().queryByRole("combobox", { name: "Repository" })).toBeNull();
  expect(sheet().getByRole("button", { name: "Start run" })).toHaveProperty("disabled", true);
});

test("connecting GitHub from the sheet comes back to it", async () => {
  const fetch = stub({
    ...connected(),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE]),
    [`POST ${CONNECTIONS_PATH}/github/install`]: () => json(200, { install_url: "https://gh" }),
  });
  const assign = vi.fn();
  vi.stubGlobal("location", { ...window.location, assign });
  show("generate-docs");

  fireEvent.click(await sheet().findByRole("button", { name: "Connect GitHub" }));

  await waitFor(() => expect(assign).toHaveBeenCalledWith("https://gh"));
  const install = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(await install?.json()).toEqual({ return_to: "/templates?template=generate-docs" });
});

test("a Claude key entered in the sheet unlocks Start run", async () => {
  let stored = [GITHUB];
  stub({
    ...connected(),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, stored),
    [`PUT ${CONNECTIONS_PATH}/claude`]: () => {
      stored = [CLAUDE, GITHUB];
      return json(200, CLAUDE);
    },
  });
  show("generate-docs");

  fireEvent.click(await sheet().findByRole("button", { name: "Add key" }));
  fireEvent.change(sheet().getByLabelText("Claude API key"), {
    target: { value: "sk-ant-test-1234" },
  });
  fireEvent.click(sheet().getByRole("button", { name: "Save key" }));

  await pickRepo("acme/web");
  await waitFor(() =>
    expect(sheet().getByRole("button", { name: "Start run" })).toHaveProperty("disabled", false),
  );
});

test("starting sends the template, its options and the repo, then opens the run", async () => {
  const fetch = stub(connected({ "POST /runs": () => json(201, { run_id: RUN_ID }) }));
  show("generate-docs");

  await pickRepo("acme/web");
  fireEvent.change(sheet().getByLabelText("Include (optional)"), {
    target: { value: "packages/*\nweb" },
  });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(await post?.json()).toEqual({
    template: {
      id: "generate-docs",
      parameters: { output_dir: "docs", include: ["packages/*", "web"] },
    },
    input: "",
    repo: { url: "https://github.com/acme/web" },
    workspace_id: DEFAULT_WORKSPACE_ID,
    trigger: "manual",
    provider: "claude",
    budget_usd: null,
  });
  expect(window.localStorage.getItem(`agentic:last-repo:${DEFAULT_WORKSPACE_ID}`)).toBe(
    "https://github.com/acme/web",
  );
});

test("a template that asks for an input shows the field, needs it and sends it", async () => {
  const team = {
    id: "plan-build-review",
    name: "Plan, build and review",
    description: "Two analysts, a lead, two engineers and a reviewer.",
    parameters: { type: "object", properties: {} },
    requires: ["claude", "github"],
    input: {
      required: true,
      label: "What should the team change?",
      description: "The change to make in the repository.",
      example: "Add input validation to the signup form, with tests.",
    },
  };
  const fetch = stub({
    ...connected({ "POST /runs": () => json(201, { run_id: RUN_ID }) }),
    "GET /templates": () => json(200, [DOCS_TEMPLATE, team]),
  });
  show("plan-build-review");

  await pickRepo("acme/web");
  const field = sheet().getByLabelText("What should the team change?");
  expect(field.getAttribute("aria-required")).toBe("true");
  expect(field.getAttribute("placeholder")).toBe(
    "e.g. Add input validation to the signup form, with tests.",
  );
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));
  expect(await sheet().findByText("This workflow needs it to know what to do.")).toBeDefined();
  expect(fetch.mock.calls.some(([r]) => r.method === "POST")).toBe(false);

  fireEvent.change(field, { target: { value: "Validate the signup form." } });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(await post?.json()).toMatchObject({
    template: { id: "plan-build-review", parameters: {} },
    input: "Validate the signup form.",
  });
});

test("a template with no input asks for none", async () => {
  stub(connected());
  show("generate-docs");

  await pickRepo("acme/web");
  expect(sheet().queryByLabelText("Input")).toBeNull();
});

test("the last used repo is preselected while it is still listed", async () => {
  window.localStorage.setItem(
    `agentic:last-repo:${DEFAULT_WORKSPACE_ID}`,
    "https://github.com/acme/api",
  );
  stub(connected());
  show("generate-docs");

  expect((await sheet().findByRole("combobox", { name: "Repository" })).textContent).toContain(
    "acme/api",
  );
});

test("a repo is required, and option limits are checked before calling the API", async () => {
  const fetch = stub(connected());
  show("generate-docs");
  await sheet().findByRole("combobox", { name: "Repository" });

  fireEvent.change(sheet().getByLabelText("Output dir (optional)"), {
    target: { value: "my docs" },
  });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  const alerts = await sheet().findAllByRole("alert");
  expect(alerts.map((a) => a.textContent)).toEqual([
    "Pick a repository.",
    "This is not in the expected format.",
  ]);
  expect(requested(fetch)).not.toContain("POST /runs");
});

test("an option the server refuses is shown on its field", async () => {
  stub(
    connected({
      "POST /runs": () =>
        json(422, {
          detail: [
            {
              loc: ["body"],
              msg: "Value error, parameters.output_dir: must not contain `.` or `..` segments",
            },
          ],
        }),
    }),
  );
  show("generate-docs");

  await pickRepo("acme/web");
  fireEvent.change(sheet().getByLabelText("Output dir (optional)"), {
    target: { value: "../up" },
  });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  expect((await sheet().findByRole("alert")).textContent).toBe(
    "must not contain `.` or `..` segments",
  );
  expect(sheet().getByLabelText("Output dir (optional)").getAttribute("aria-invalid")).toBe("true");
});

const NEW_REPO_OPTIONS_PATH = `${REPOS_PATH}/new-repo-options`;
const NEW_REPO_OPTIONS = {
  owner: "acme",
  can_create: true,
  reason: null,
  message: null,
  gitignore_templates: ["Python", "Node"],
  licenses: ["mit", "apache-2.0"],
};

async function chooseNewRepo() {
  const tab = await sheet().findByRole("tab", { name: "New repo" });
  fireEvent.mouseDown(tab);
  fireEvent.click(tab);
}

test("a new repo is asked for only once chosen, and sent instead of a repo", async () => {
  const fetch = stub(
    connected({
      [`GET ${NEW_REPO_OPTIONS_PATH}`]: () => json(200, NEW_REPO_OPTIONS),
      "POST /runs": () => json(201, { run_id: RUN_ID }),
    }),
  );
  show("generate-docs");
  await sheet().findByRole("combobox", { name: "Repository" });
  expect(requested(fetch)).not.toContain(`GET ${NEW_REPO_OPTIONS_PATH}`);

  await chooseNewRepo();
  fireEvent.change(await sheet().findByLabelText("Repository name"), {
    target: { value: "docs-new" },
  });
  fireEvent.change(sheet().getByLabelText(".gitignore"), { target: { value: "Python" } });
  fireEvent.change(sheet().getByLabelText("License"), { target: { value: "mit" } });
  expect(sheet().getByText("acme/")).toBeDefined();
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith(`/runs/${RUN_ID}`));
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(await post?.json()).toMatchObject({
    repo: null,
    new_repo: {
      name: "docs-new",
      private: true,
      description: null,
      gitignore: "Python",
      license: "mit",
    },
  });
  // A new repo is not remembered as the last one used.
  expect(window.localStorage.getItem(`agentic:last-repo:${DEFAULT_WORKSPACE_ID}`)).toBeNull();
});

test("a new repo's name is checked before calling the API", async () => {
  const fetch = stub(
    connected({ [`GET ${NEW_REPO_OPTIONS_PATH}`]: () => json(200, NEW_REPO_OPTIONS) }),
  );
  show("generate-docs");

  await chooseNewRepo();
  fireEvent.change(await sheet().findByLabelText("Repository name"), {
    target: { value: "my repo" },
  });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  expect((await sheet().findByRole("alert")).textContent).toBe(
    "Use letters, digits, ., - and _ only, up to 100 characters.",
  );
  expect(requested(fetch)).not.toContain("POST /runs");
});

test("a name that is taken is shown on the name field", async () => {
  stub(
    connected({
      [`GET ${NEW_REPO_OPTIONS_PATH}`]: () => json(200, NEW_REPO_OPTIONS),
      "POST /runs": () =>
        json(409, {
          detail: { code: "repo_exists", message: "repo acme/web already exists; pick another" },
        }),
    }),
  );
  show("generate-docs");

  await chooseNewRepo();
  fireEvent.change(await sheet().findByLabelText("Repository name"), {
    target: { value: "web" },
  });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  expect((await sheet().findByRole("alert")).textContent).toBe(
    "repo acme/web already exists; pick another",
  );
  expect(sheet().getByLabelText("Repository name").getAttribute("aria-invalid")).toBe("true");
});

test("a workspace that cannot create repos says why, and Start run stays disabled", async () => {
  stub(
    connected({
      [`GET ${NEW_REPO_OPTIONS_PATH}`]: () =>
        json(200, {
          ...NEW_REPO_OPTIONS,
          owner: null,
          can_create: false,
          reason: "personal_account",
          message: "new repos can only be created in an organisation",
        }),
    }),
  );
  show("generate-docs");

  await chooseNewRepo();

  expect((await sheet().findByTestId("new-repo-refused")).textContent).toContain(
    "only be created in an organisation",
  );
  expect(sheet().queryByLabelText("Repository name")).toBeNull();
  expect(sheet().getByRole("button", { name: "Start run" })).toHaveProperty("disabled", true);
});

test("a template whose options are not an object says so instead of a partial form", async () => {
  stub(
    connected({
      "GET /templates": () =>
        json(200, [
          {
            ...DOCS_TEMPLATE,
            parameters: { type: "array" },
          },
        ]),
    }),
  );
  show("generate-docs");

  expect((await sheet().findByRole("alert")).textContent).toContain("cannot be shown here");
  expect(sheet().getByRole("button", { name: "Start run" })).toHaveProperty("disabled", true);
});

test("a run's options are never given the console's English", async () => {
  const parameters = {
    type: "object",
    properties: { language: { type: "string", description: "An ISO 639 language code." } },
  };
  stub(connected({ "GET /templates": () => json(200, [{ ...DOCS_TEMPLATE, parameters }]) }));
  show("generate-docs");

  const field = await sheet().findByLabelText<HTMLTextAreaElement>("Language (optional)");
  expect(field.value).toBe("");
});

test("an install result from GitHub is shown above the gallery", async () => {
  stub(connected());
  navigation.search = new URLSearchParams({ github: "connected" });
  renderWithQueries(<TemplatesView baseUrl="http://api.test" />);

  expect(screen.getByTestId("github-result").textContent).toBe("GitHub App installed.");
});

test("a Jira connect result is shown above the gallery (7.2)", async () => {
  stub(connected());
  navigation.search = new URLSearchParams({ jira: "connected" });
  renderWithQueries(<TemplatesView baseUrl="http://api.test" />);

  expect(screen.getByTestId("jira-result").textContent).toBe("Jira connected.");
});

test("a run's own budget is sent, and a budget the API refuses is shown on its field", async () => {
  const policy = {
    defaults: {},
    overrides: {},
    effective: { budget_usd: 2 },
  };
  const fetch = stub(
    connected({
      [`GET /workspaces/${DEFAULT_WORKSPACE_ID}/policy`]: () => json(200, policy),
      "POST /runs": () =>
        json(422, {
          detail: {
            code: "policy_limits",
            message: "The workflow is above the workspace's run limits: …",
            errors: [
              "agent 'writer' at root.steps[0]: model 'x' has no price, so the budget cannot be enforced",
            ],
          },
        }),
    }),
  );
  show("generate-docs");

  await pickRepo("acme/web");
  const budget = sheet().getByLabelText("Budget (USD)");
  await waitFor(() => expect(budget.getAttribute("placeholder")).toBe("$2.00"));
  fireEvent.change(budget, { target: { value: "0.5" } });
  fireEvent.click(sheet().getByRole("button", { name: "Start run" }));

  expect(await sheet().findByText(/model 'x' has no price/)).toBeDefined();
  const post = fetch.mock.calls.find(([r]) => r.method === "POST")?.[0];
  expect(((await post?.json()) as { budget_usd: number }).budget_usd).toBe(0.5);
  expect(navigation.push).not.toHaveBeenCalled();
});

test("Edit in builder stores the template as a workflow, or opens the one already stored", async () => {
  const create = `POST /workflows?workspace_id=${DEFAULT_WORKSPACE_ID}`;
  const fetch = stub(
    connected({ [create]: () => json(201, { workflow_id: "generate-docs", version: 1 }) }),
  );
  show();

  const card = within(await screen.findByTestId("template-card"));
  fireEvent.click(card.getByRole("button", { name: /Edit in builder/ }));

  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/workflows/generate-docs"));
  const body = (await fetch.mock.calls.find(([r]) => r.method === "POST")![0].json()) as unknown;
  expect(body).toEqual({ template: { id: "generate-docs" } });

  stub(
    connected({
      [create]: () =>
        json(409, {
          detail: { code: "workflow_exists", message: "exists", workflow_id: "generate-docs" },
        }),
    }),
  );
  navigation.push.mockReset();
  fireEvent.click(card.getByRole("button", { name: /Edit in builder/ }));
  await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/workflows/generate-docs"));
});

test("a blank canvas comes first and opens the new workflow sheet", async () => {
  stub({ ...connected(), "GET /node-types": () => json(200, []) });
  show();

  const cards = await screen.findAllByRole("article");
  expect(cards[0]?.getAttribute("data-testid")).toBe("blank-canvas-card");
  fireEvent.click(within(cards[0]!).getByRole("button", { name: /blank workflow/ }));
  expect(navigation.replace).toHaveBeenCalledWith("/templates?blank=1", { scroll: false });
});

test("?blank=1 opens the new workflow sheet, and the blank canvas shows with no templates", async () => {
  stub({
    ...connected(),
    "GET /templates": () => json(200, []),
    "GET /node-types": () => json(200, []),
  });
  navigation.search = new URLSearchParams({ blank: "1" });
  renderWithQueries(<TemplatesView baseUrl="http://api.test" />);

  expect(await screen.findByTestId("new-workflow-sheet")).toBeDefined();
  expect(await screen.findByTestId("blank-canvas-card")).toBeDefined();
  expect(screen.queryByText("No templates are available yet.")).toBeNull();
});

test("Describe a goal sits beside the blank canvas and opens the goal sheet", async () => {
  stub({ ...connected(), "GET /node-types": () => json(200, []) });
  show();

  const cards = await screen.findAllByRole("article");
  expect(cards[1]?.getAttribute("data-testid")).toBe("describe-goal-card");
  fireEvent.click(within(cards[1]!).getByRole("button", { name: /goal for the Architect/ }));
  expect(navigation.replace).toHaveBeenCalledWith("/templates?describe=1", { scroll: false });
});

test("?describe=1 opens the goal sheet", async () => {
  stub({
    ...connected(),
    "GET /templates": () => json(200, []),
    "GET /node-types": () => json(200, []),
    [`GET /workflows?workspace_id=${DEFAULT_WORKSPACE_ID}`]: () => json(200, { items: [] }),
    [`GET /workspaces/${DEFAULT_WORKSPACE_ID}/provider-settings`]: () =>
      json(200, { default_provider: "claude", copilot_model: null }),
  });
  navigation.search = new URLSearchParams({ describe: "1" });
  renderWithQueries(<TemplatesView baseUrl="http://api.test" />);

  expect(await screen.findByTestId("goal-sheet")).toBeDefined();
});
