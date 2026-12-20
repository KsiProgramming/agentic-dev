import type { Page, Route } from "@playwright/test";

import { apiURL } from "./runs";

type Question = Record<string, unknown>;

/** The run's questions as the screens show them, served by the page's own routes: what is checked
 * is the panel (the job and the tools have their own tests). Asking queues a question that is
 * answered by the next read, citing the turn `cite` of `step`. */
export async function mockQuestions(
  page: Page,
  runId: string,
  cite: { seq: number; step: string },
) {
  const items: Question[] = [];
  const origin = new URL(apiURL).origin;
  const answer = (route: Route, status: number, json: unknown) =>
    route.fulfill({
      status,
      json,
      headers: {
        "access-control-allow-origin": route.request().headers()["origin"] ?? "*",
        "access-control-allow-credentials": "true",
      },
    });
  await page.route(
    (url) => url.origin === origin && url.pathname === `/runs/${runId}/questions`,
    async (route) => {
      const request = route.request();
      if (request.method() === "OPTIONS") {
        return route.fulfill({
          status: 204,
          headers: {
            "access-control-allow-origin": request.headers()["origin"] ?? "*",
            "access-control-allow-methods": "GET, POST",
            "access-control-allow-headers": "content-type",
          },
        });
      }
      if (request.method() === "POST") {
        const body = request.postDataJSON() as { question: string; anchor?: unknown };
        items.push({
          id: "00000000-0000-0000-0000-0000000000b1",
          run_id: runId,
          position: items.length + 1,
          question: body.question,
          anchor: body.anchor ?? null,
          provider: "claude",
          model: null,
          status: "answered",
          failure: null,
          answer: `The writer answered in one turn [turn ${cite.seq}], and nothing else [turn 99999].`,
          citations: [cite],
          turns_read: [],
          dropped_citations: 1,
          usage: {
            input_tokens: 900,
            output_tokens: 120,
            cache_read_tokens: 0,
            cache_write_tokens: 0,
            estimated_usd: 0.004,
            cost_complete: true,
            tool_calls: 3,
            seconds: 7,
            models: ["claude-sonnet-5-5"],
          },
          as_of_seq: cite.seq,
          created_at: new Date().toISOString(),
          started_at: new Date().toISOString(),
          finished_at: new Date().toISOString(),
          cancel_requested: false,
        });
        return answer(route, 202, items.at(-1));
      }
      return answer(route, 200, { items });
    },
  );
}
