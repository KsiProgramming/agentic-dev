import { screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { displayLocale } from "@/lib/locale";
import {
  CLAUDE,
  CONNECTIONS_PATH,
  DOCS_TEMPLATE,
  GITHUB,
  json,
  renderWithQueries,
  REPOS,
  REPOS_PATH,
  stubApi,
} from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { TemplatesView } from "./templates-view";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/templates",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const SHARE = `GET /edit-share?workspace_id=${DEFAULT_WORKSPACE_ID}&time_zone=${encodeURIComponent(displayLocale().timeZone)}&template_id=generate-docs`;

const ZERO = { runs: 0, gates: 0, gates_unedited: 0, agent: 0, kept: 0, edited: 0, added: 0 };

function routes(share: () => Response) {
  return {
    "GET /templates": () => json(200, [DOCS_TEMPLATE]),
    [`GET /templates?workspace_id=${DEFAULT_WORKSPACE_ID}`]: () => json(200, [DOCS_TEMPLATE]),
    [`GET ${CONNECTIONS_PATH}`]: () => json(200, [CLAUDE, GITHUB]),
    [`GET ${REPOS_PATH}`]: () => json(200, REPOS),
    [SHARE]: share,
  };
}

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

test("a template with counted runs says how much was edited over 30 days", async () => {
  stubApi(
    routes(() =>
      json(200, {
        window: {
          last_30_days: { ...ZERO, runs: 3, agent: 50, kept: 43, edited: 7, share: 0.14 },
          all_time: { ...ZERO, runs: 3, share: 0.14 },
        },
        by_week: [],
        by_version: [],
      }),
    ),
  );
  renderWithQueries(<TemplatesView baseUrl="http://api.test" />);
  await waitFor(() =>
    expect(screen.getByTestId("template-edit-share").textContent).toBe("Edited 14% over 30 days"),
  );
});

test("a template without counted runs shows nothing", async () => {
  stubApi(
    routes(() =>
      json(200, {
        window: { last_30_days: { ...ZERO, share: null }, all_time: { ...ZERO, share: null } },
        by_week: [],
        by_version: [],
      }),
    ),
  );
  renderWithQueries(<TemplatesView baseUrl="http://api.test" />);
  await screen.findByTestId("template-card");
  expect(screen.queryByTestId("template-edit-share")).toBeNull();
});
