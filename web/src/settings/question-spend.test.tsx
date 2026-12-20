import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { API, json, renderWithQueries, requested, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { QuestionSpendCard } from "./question-spend";

const PATH = `/workspaces/${DEFAULT_WORKSPACE_ID}/question-spend?time_zone=UTC`; // the zone vitest.setup.ts pins

afterEach(() => {
  vi.unstubAllGlobals();
});

test("shows a skeleton while loading", () => {
  stubApi({ [`GET ${PATH}`]: () => new Promise<Response>(() => {}) });
  renderWithQueries(<QuestionSpendCard baseUrl={API} />);
  expect(screen.getByText("Loading the question spend…")).toBeTruthy();
});

test("shows the figures, zeros included", async () => {
  stubApi({
    [`GET ${PATH}`]: () =>
      json(200, {
        this_month: { questions: 0, cost_usd: 0, unpriced: 0 },
        all_time: { questions: 12, cost_usd: 1.5, unpriced: 0 },
      }),
  });
  renderWithQueries(<QuestionSpendCard baseUrl={API} />);
  expect(await screen.findByText("This month")).toBeTruthy();
  expect(screen.getByText("All time")).toBeTruthy();
  expect(screen.getByText("0 questions")).toBeTruthy();
  expect(screen.getByText("12 questions")).toBeTruthy();
  expect(screen.queryByText(/lower bounds/)).toBeNull();
});

test("says when some usage has no price", async () => {
  stubApi({
    [`GET ${PATH}`]: () =>
      json(200, {
        this_month: { questions: 1, cost_usd: 0.5, unpriced: 1 },
        all_time: { questions: 1, cost_usd: 0.5, unpriced: 1 },
      }),
  });
  renderWithQueries(<QuestionSpendCard baseUrl={API} />);
  expect(await screen.findByText(/Some usage has no price/)).toBeTruthy();
  expect(screen.getAllByText(/≥/).length).toBeGreaterThan(0);
});

test("an error can be retried", async () => {
  let calls = 0;
  const fetch = stubApi({
    [`GET ${PATH}`]: () => {
      calls += 1;
      return calls === 1
        ? json(500, { detail: "boom" })
        : json(200, {
            this_month: { questions: 2, cost_usd: 0.1, unpriced: 0 },
            all_time: { questions: 2, cost_usd: 0.1, unpriced: 0 },
          });
    },
  });
  renderWithQueries(<QuestionSpendCard baseUrl={API} />);
  fireEvent.click(await screen.findByRole("button", { name: /retry/i }));
  await waitFor(() => expect(screen.getAllByText("2 questions")).toHaveLength(2));
  expect(requested(fetch)).toHaveLength(2);
});
