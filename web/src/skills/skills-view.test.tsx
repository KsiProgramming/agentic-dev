import { screen, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";

import { Q, summary } from "./fixtures";
import { SkillsView } from "./skills-view";

const nav = vi.hoisted(() => ({ replace: vi.fn(), search: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  usePathname: () => "/skills",
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => nav.search,
}));

afterEach(() => vi.unstubAllGlobals());

const show = () => renderWithQueries(<SkillsView baseUrl="http://api.test" />);

test("a row shows latest, published or Draft, files and links to the skill", async () => {
  stubApi({
    [`GET /skills?${Q}`]: () =>
      json(200, {
        items: [
          summary(),
          summary({
            skill_id: "new-idea",
            latest_version: 1,
            files: 0,
            published_version: null,
            published: null,
          }),
        ],
      }),
  });
  show();

  const table = await screen.findByRole("table", { name: "Skills" });
  const brief = within(table).getByText("module-brief").closest("tr")!;
  expect(within(brief).getByRole("link").getAttribute("href")).toBe("/skills/module-brief");
  expect(brief.textContent).toContain("v2");
  expect(brief.textContent).toContain("Published v1");
  expect(within(brief).queryByText("Draft")).toBeNull();
  const idea = within(table).getByText("new-idea").closest("tr")!;
  expect(within(idea).getByText("Draft")).toBeTruthy();
  expect(idea.textContent).not.toContain("Published");
  // Cards below md, with the same figures.
  expect(screen.getByRole("list", { name: "Skills" }).textContent).toContain("1 file");
});

test("with no skill the one action is Import skill", async () => {
  stubApi({ [`GET /skills?${Q}`]: () => json(200, { items: [] }) });
  show();

  await screen.findByText("No skills yet.");
  expect(screen.getAllByRole("button", { name: "Import skill" }).length).toBeGreaterThan(0);
});

test("a failed list offers a retry", async () => {
  stubApi({ [`GET /skills?${Q}`]: () => json(500, { detail: "boom" }) });
  show();
  expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
});
