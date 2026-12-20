import type { Page } from "@playwright/test";

import { apiURL } from "./runs";

/** The share edited (14.3) as the screens show it, served by the page's own routes: the run's
 * counts and the workflow's history. What is checked is the screens, not a worker (the counting
 * rule has its own tests). */
const ZERO = { gates: 0, gates_unedited: 0, agent: 0, kept: 0, edited: 0, added: 0 };
const COUNTS = {
  gates: 1,
  gates_unedited: 0,
  files: 1,
  files_skipped: 0,
  diff_fallback: true,
  agent: 10,
  kept: 8,
  edited: 2,
  added: 1,
  share: 3 / 11,
  by_file: [],
};

export async function mockEditShare(page: Page, runId: string, workflowId: string) {
  await page.route(
    (url) => url.origin === new URL(apiURL).origin && url.pathname === `/runs/${runId}`,
    async (route) => {
      const response = await route.fetch();
      const run = (await response.json()) as Record<string, unknown>;
      await route.fulfill({
        response,
        json: {
          ...run,
          workflow: { id: workflowId, name: "Generate docs", version: 1 },
          edit_counts: COUNTS,
        },
      });
    },
  );
  await page.route(
    (url) => url.origin === new URL(apiURL).origin && url.pathname === "/edit-share",
    (route) =>
      route.fulfill({
        json: {
          window: {
            last_30_days: { ...ZERO, runs: 2, share: 0.27 },
            all_time: { ...ZERO, runs: 3, share: 0.2 },
          },
          by_week: [
            { ...ZERO, runs: 0, share: null, week_start: "2026-12-07" },
            { ...ZERO, runs: 2, share: 0.27, week_start: "2026-12-14" },
          ],
          by_version: [{ ...ZERO, runs: 3, share: 0.2, version: 1 }],
        },
      }),
  );
}
