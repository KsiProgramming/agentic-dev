import type { Page, Route } from "@playwright/test";

import { apiURL } from "./workspace";

/** Answers of `/evals` for the screens a stack cannot be made to show: nothing to list, a failed
 * load and thirty versions. */

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

const isEvals = (path: (pathname: string) => boolean) => (url: URL) =>
  url.origin === new URL(apiURL).origin && path(url.pathname);

export async function emptyEvals(page: Page): Promise<void> {
  await page.route(
    isEvals((p) => p === "/evals"),
    (route) => json(route, { items: [] }),
  );
}

export async function failingEvals(page: Page): Promise<void> {
  await page.route(
    isEvals((p) => p.startsWith("/evals")),
    (route) => json(route, { detail: "The database is unavailable" }, 500),
  );
}

export const THIRTY_ID = "e2e-thirty-versions";

function version(n: number) {
  const passing = n % 7 === 0 ? 0 : 2;
  return {
    key: String(n),
    version: n,
    evaluated_at: new Date(Date.UTC(2026, 0, n)).toISOString(),
    compared: n === 1 ? "first" : n % 10 === 0 ? "cases_changed" : "same",
    same_workflow: false,
    score_change: n === 1 ? null : 0.05,
    cost_change: n === 1 ? null : -0.0012,
    figures: {
      passing,
      total: 2,
      not_judged: n % 11 === 0 ? 1 : 0,
      score: passing ? 0.95 : 0.25,
      judge: 0.67,
      trajectory: 0.9,
      cost_per_passing_case: passing ? 0.0042 * (1 + (n % 3)) : null,
      cost_partial: n % 5 === 0,
      judge_cost_usd: 0.03,
    },
    cases: [
      {
        case: "a-golden-case-with-a-rather-long-name-for-a-narrow-screen",
        sealed: false,
        status: "failed",
        score: 0.5,
        judge: 0.33,
        trajectory: 0.9,
        cost_usd: 0.0042,
        cost_partial: false,
        runs: [1, 2, 3].map((i) => ({
          status: "failed",
          score: 0.5,
          run_id: `0f8fad5b-d9cb-469f-a165-7086772895${i}e`,
        })),
        unmet: [{ check: "min_judge", floor: 0.9, score: 0.33 }],
      },
      { case: "sealed-one", sealed: true, status: "passed", score: 1, cost_partial: false },
    ],
    publications: [
      {
        target: "composite",
        state: "override",
        cases: 2,
        passed: 1,
        override_reason: "Shipping anyway: the difference is in wording only",
        at: new Date(Date.UTC(2026, 1, n)).toISOString(),
      },
    ],
  };
}

export async function thirtyVersions(page: Page): Promise<void> {
  await page.route(
    isEvals((p) => p === `/evals/workflows/${THIRTY_ID}`),
    (route) =>
      json(route, {
        kind: "workflow",
        id: THIRTY_ID,
        name: "Release notes with a long name that wraps",
        cases: 2,
        providers: ["copilot", "claude"],
        provider: "copilot",
        versions: Array.from({ length: 30 }, (_, i) => version(i + 1)),
      }),
  );
}
