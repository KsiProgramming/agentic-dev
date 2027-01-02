import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import type { EvalCase, EvalDetail, EvalFigures, EvalSubject, EvalVersion } from "./api";
import { EvalView } from "./eval-view";
import { EvalsView } from "./evals-view";

vi.mock("next/navigation", () => ({
  usePathname: () => "/evals",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

afterEach(() => vi.unstubAllGlobals());

const LIST = `GET /evals?workspace_id=${DEFAULT_WORKSPACE_ID}`;
const DETAIL = `GET /evals/workflows/flow?workspace_id=${DEFAULT_WORKSPACE_ID}`;

function figures(overrides: Partial<EvalFigures> = {}): EvalFigures {
  return {
    passing: 2,
    total: 2,
    not_judged: 0,
    score: 1,
    judge: null,
    trajectory: null,
    cost_per_passing_case: 0.002,
    cost_partial: false,
    judge_cost_usd: null,
    ...overrides,
  };
}

const CASE: EvalCase = {
  case: "docs",
  sealed: false,
  status: "passed",
  score: 1,
  cost_usd: 0.002,
  cost_partial: false,
  runs: [{ status: "passed", score: 1, run_id: "1a2b3c4d-0000-4000-8000-000000000000" }],
};

function version(n: number, overrides: Partial<EvalVersion> = {}): EvalVersion {
  return {
    key: String(n),
    version: n,
    evaluated_at: "2026-12-01T10:00:00Z",
    compared: n === 1 ? "first" : "same",
    same_workflow: false,
    score_change: null,
    cost_change: null,
    figures: figures(),
    cases: [CASE],
    publications: [],
    ...overrides,
  };
}

function detail(versions: EvalVersion[], overrides: Partial<EvalDetail> = {}): EvalDetail {
  return {
    kind: "workflow",
    id: "flow",
    name: "Release notes",
    cases: 1,
    providers: ["copilot"],
    provider: "copilot",
    versions,
    ...overrides,
  };
}

function show(body: EvalDetail) {
  stubApi({ [DETAIL]: () => json(200, body) });
  return renderWithQueries(<EvalView kind="workflow" id="flow" baseUrl="http://api.test" />);
}

const table = async () => within(await screen.findByRole("table", { name: "Versions" }));

function row(number: number): HTMLElement {
  return document.querySelector(`table [data-version="${number}"]`)!;
}

test("the list shows each subject's latest figures and says which is not evaluated", async () => {
  const subjects: EvalSubject[] = [
    {
      kind: "template",
      id: "generate-docs",
      name: "Generate docs",
      cases: 2,
      latest: version(1, {
        version: null,
        score_change: -0.5,
        figures: figures({ passing: 1, score: 0.5 }),
      }),
    },
    { kind: "workflow", id: "flow", name: "Release notes", cases: 1, latest: null },
  ];
  stubApi({ [LIST]: () => json(200, { items: subjects }) });
  renderWithQueries(<EvalsView baseUrl="http://api.test" />);

  const list = within(await screen.findByRole("table", { name: "Evals" }));
  expect(list.getByRole("link", { name: "Generate docs" }).getAttribute("href")).toBe(
    "/evals/templates/generate-docs",
  );
  expect(list.getByRole("link", { name: "Release notes" }).getAttribute("href")).toBe(
    "/evals/workflows/flow",
  );
  expect(list.getByText("1 of 2")).toBeDefined();
  expect(list.getByText("50%")).toBeDefined();
  expect(list.getByText("-50 pts")).toBeDefined();
  expect(list.getByText("Not evaluated")).toBeDefined();
});

test("nothing to list says what a golden case is and links to Workflows", async () => {
  stubApi({ [LIST]: () => json(200, { items: [] }) });
  renderWithQueries(<EvalsView baseUrl="http://api.test" />);

  expect(await screen.findByText("No golden cases yet.")).toBeDefined();
  expect(screen.getByText(/A golden case is a repo at a fixed commit/)).toBeDefined();
  expect(screen.getByRole("link", { name: "Open Workflows" }).getAttribute("href")).toBe(
    "/workflows",
  );
});

test("a failed load says so and retries", async () => {
  let answer = () => json(500, { detail: "Boom" });
  stubApi({ [DETAIL]: () => answer() });
  renderWithQueries(<EvalView kind="workflow" id="flow" baseUrl="http://api.test" />);

  expect(await screen.findByText("Boom")).toBeDefined();
  answer = () => json(200, detail([version(1)]));
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("table", { name: "Versions" })).toBeDefined();
});

test("no version evaluated: one sentence and the builder", async () => {
  show(detail([], { providers: [], provider: null }));

  expect(await screen.findByText("Not evaluated yet.")).toBeDefined();
  expect(screen.getAllByRole("link", { name: "Open in builder" })[0]!.getAttribute("href")).toBe(
    "/workflows/flow",
  );
  expect(screen.queryByRole("img")).toBeNull();
});

test("a figure that could not be made is empty, never 0", async () => {
  show(
    detail([
      version(1, {
        figures: figures({ passing: 0, score: 0, cost_per_passing_case: null }),
      }),
      version(2, {
        figures: figures({ score: null, not_judged: 2, cost_per_passing_case: null }),
      }),
      version(3, { figures: figures({ cost_partial: true }) }),
    ]),
  );

  await table();
  expect(within(row(1)).getByText(/No case passed/)).toBeDefined();
  expect(within(row(1)).getByText("0%")).toBeDefined();
  expect(within(row(2)).getByText(/No run has a price/)).toBeDefined();
  expect(within(row(2)).getByText("2 not judged")).toBeDefined();
  expect(within(row(2)).queryByText("$0.00")).toBeNull();
  expect(within(row(3)).getByText(/^≥ \$0\.002/)).toBeDefined();
});

test("a change of cost is signed, and no line crosses a case that was not judged", async () => {
  show(
    detail([
      version(1),
      version(2, { cost_change: 0.0012 }),
      version(3, { cost_change: -0.0012 }),
      version(4, { figures: figures({ not_judged: 1 }) }),
      version(5),
    ]),
  );

  await table();
  expect(within(row(2)).getByText("+$0.0012")).toBeDefined();
  expect(within(row(3)).getByText("\u2212$0.0012")).toBeDefined();
  const score = screen.getByRole("img", { name: /^Score over 5 versions/ });
  // 1-2 and 2-3 are joined; neither line to or from version 4 is.
  expect(score.querySelectorAll("[data-slot=trend-line]")).toHaveLength(2);
});

test("a lower bound of a cost is read as one and joined to nothing", async () => {
  show(detail([version(1), version(2, { figures: figures({ cost_partial: true }) }), version(3)]));

  await table();
  const cost = screen.getByRole("img", { name: /^Cost per passing case over 3 versions/ });
  expect(cost.querySelectorAll("[data-slot=trend-line]")).toHaveLength(0);
  // The partial version's dot is hollow, and no other is.
  const dots = [...cost.querySelectorAll("[data-slot=trend-dot]")];
  expect(dots.map((dot) => dot.hasAttribute("data-at-least"))).toEqual([false, true, false]);
});

test("a lower bound is read as one wherever the chart's summary names it", async () => {
  show(detail([version(1), version(2, { figures: figures({ cost_partial: true }) })]));

  await table();
  const cost = screen.getByRole("img", { name: /^Cost per passing case over 2 versions/ });
  expect(cost.getAttribute("aria-label")).toMatch(/latest ≥ .*Version 2/);
  // Both cost the same, so the extremes are only known from below.
  expect(cost.getAttribute("aria-label")).toMatch(/lowest ≥ .*highest ≥ /);
});

test("a latest cost with no price says why", async () => {
  show(
    detail([version(1, { figures: figures({ cost_per_passing_case: null, cost_partial: true }) })]),
  );

  const latest = await screen.findByRole("region", { name: "Latest: Version 1" });
  expect(within(latest).getByText("No run has a price")).toBeDefined();
  const cost = screen.getByRole("img", { name: /^Cost per passing case/ });
  expect(cost.getAttribute("aria-label")).toContain("nothing measured");
});

test("versions that are not comparable say so and the chart breaks its line", async () => {
  show(
    detail([
      version(1),
      version(2, { score_change: 0 }),
      version(3, { compared: "cases_changed" }),
      version(4, { compared: "rubric_changed" }),
    ]),
  );

  await table();
  expect(within(row(3)).getByText("Cases changed")).toBeDefined();
  expect(within(row(4)).getByText("Rubric changed")).toBeDefined();
  expect(within(row(2)).getByText("No change")).toBeDefined();
  const score = screen.getByRole("img", { name: /^Score over 4 versions/ });
  expect(score.querySelectorAll("[data-slot=trend-dot]")).toHaveLength(4);
  // Only versions 1 and 2 are joined.
  expect(score.querySelectorAll("[data-slot=trend-line]")).toHaveLength(1);
});

test("one version draws a dot; 30 versions are all listed, the newest first", async () => {
  const { unmount } = show(detail([version(1)]));
  await table();
  const chart = screen.getByRole("img", { name: /^Cost per passing case over 1 versions/ });
  expect(chart.querySelectorAll("[data-slot=trend-dot]")).toHaveLength(1);
  expect(chart.querySelectorAll("[data-slot=trend-line]")).toHaveLength(0);
  unmount();

  show(detail(Array.from({ length: 30 }, (_, i) => version(i + 1))));
  await table();
  const rows = document.querySelectorAll("table [data-version]");
  expect(rows).toHaveLength(30);
  expect(rows[0]!.getAttribute("data-version")).toBe("30");
  expect(
    screen
      .getByRole("img", { name: /^Score over 30 versions/ })
      .querySelectorAll("[data-slot=trend-line]"),
  ).toHaveLength(29);
});

test("a version opens to its cases, runs, floors and how it was published", async () => {
  show(
    detail([
      version(1, {
        cases: [
          {
            ...CASE,
            status: "failed",
            judge: 0.33,
            unmet: [{ check: "min_judge", floor: 0.9, score: 0.33 }],
          },
        ],
        publications: [
          {
            target: "composite",
            state: "override",
            override_reason: "<b>urgent</b>",
            cases: 1,
            passed: 0,
            at: "2026-12-02T10:00:00Z",
          },
        ],
      }),
    ]),
  );

  const toggle = (await table()).getByRole("button", { name: "Version 1" });
  expect(toggle.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(toggle);

  expect(toggle.getAttribute("aria-expanded")).toBe("true");
  const grid = await table();
  expect(grid.getByRole("link", { name: "Run 1a2b3c4d" }).getAttribute("href")).toBe(
    "/runs/1a2b3c4d-0000-4000-8000-000000000000",
  );
  const floors = grid.getByRole("list", { name: "Floors not reached" });
  expect(floors.textContent).toBe("Judge 33%, under its floor of 90%");
  // A person's reason is text, never markup.
  expect(grid.getByText(/Published with an override: <b>urgent<\/b>/)).toBeDefined();
});

test("a sealed case shows its name, result and runs", async () => {
  show(
    detail([
      version(1, {
        cases: [
          {
            case: "secret",
            sealed: true,
            status: "passed",
            score: 1,
            cost_partial: false,
            runs: CASE.runs,
          },
        ],
      }),
    ]),
  );

  fireEvent.click((await table()).getByRole("button", { name: "Version 1" }));
  const item = within(document.querySelector<HTMLElement>("table [data-case=secret]")!);
  expect(item.getByText("Sealed")).toBeDefined();
  expect(item.getByText("Passed")).toBeDefined();
  expect(item.getByRole("link", { name: "Run 1a2b3c4d" })).toBeDefined();
});

test("choosing another provider asks for its versions", async () => {
  const claude = detail([version(7)], {
    providers: ["copilot", "claude"],
    provider: "claude",
  });
  const fetch = stubApi({
    [DETAIL]: () => json(200, detail([version(1)], { providers: ["copilot", "claude"] })),
    [`GET /evals/workflows/flow?provider=claude&workspace_id=${DEFAULT_WORKSPACE_ID}`]: () =>
      json(200, claude),
  });
  renderWithQueries(<EvalView kind="workflow" id="flow" baseUrl="http://api.test" />);

  fireEvent.change(await screen.findByLabelText("Provider"), { target: { value: "claude" } });

  // The table is remounted for the new provider, so it is looked up again.
  expect(await screen.findByRole("region", { name: "Latest: Version 7" })).toBeDefined();
  expect((await table()).getByRole("button", { name: "Version 7" })).toBeDefined();
  expect(fetch).toHaveBeenCalledTimes(2);
});
