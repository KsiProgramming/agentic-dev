import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { API, json, renderWithQueries, stubApi } from "@/testing/api";

import { runProfile, type RepoProfileFacts, type RunProfile } from "../use-repo-profile";
import { RepoProfileSheet } from "./repo-profile-sheet";

const WORKSPACE = "00000000-0000-0000-0000-000000000001";
const SHA = "a".repeat(40);
const FIRST_RUN = "1b2c3d4e-0000-0000-0000-000000000000";
const PATH = `GET /workspaces/${WORKSPACE}/repo-profiles?repo=acme%2Fapi&sha=${SHA}`;

afterEach(() => {
  vi.unstubAllGlobals();
});

const FACTS: RepoProfileFacts = {
  profiler_version: 1,
  sha: SHA,
  modules: [
    {
      path: "packages/api",
      kind: "python",
      languages: [{ language: "python", files: 40 }],
      package_manager: "uv",
      lockfile: "uv.lock",
      frameworks: ["FastAPI"],
      test_runner: "pytest",
      checks: { lint: ["ruff"], lint_skipped: [], restore: true, test: true, coverage: true },
    },
    {
      path: "web",
      kind: "node",
      languages: [{ language: "typescript", files: 200 }],
      package_manager: "pnpm",
      lockfile: "pnpm-lock.yaml",
      frameworks: ["Next.js"],
      test_runner: "vitest",
      checks: { lint: ["biome"], lint_skipped: [], restore: true, test: true, coverage: false },
    },
  ],
  languages: [
    { language: "typescript", files: 200 },
    { language: "python", files: 40 },
  ],
  files: 1234,
  ci_files: [".github/workflows/ci.yml"],
  rule_files: ["AGENTS.md"],
  readme_path: "README.md",
  readme_excerpt: "# Acme",
  top_level_folders: ["packages", "web"],
  truncated: {},
};

function stored(more: Record<string, unknown> = {}) {
  return {
    repo: "acme/api",
    sha: SHA,
    profiler_version: 1,
    facts: FACTS,
    summary: "A FastAPI service with a Next.js console.",
    summary_provider: "copilot",
    summary_model: "gpt-5-mini",
    summary_error: null,
    built_by_run_id: FIRST_RUN,
    created_at: "2026-11-29T10:00:00Z",
    ...more,
  };
}

const BUILT: RunProfile = {
  repo: "acme/api",
  sha: SHA,
  status: "built",
  builtByRunId: FIRST_RUN,
  summary: "ok",
};

function show(profile: RunProfile | null) {
  return renderWithQueries(
    <RepoProfileSheet
      workspaceId={WORKSPACE}
      profile={profile}
      open
      onOpenChange={() => {}}
      baseUrl={API}
    />,
  );
}

describe("the run's repository profile (9.1)", () => {
  it("shows the commit, the counts, the summary and its model, and the modules with their checks", async () => {
    stubApi({ [PATH]: () => json(200, stored()) });
    show(BUILT);

    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Built by this run")).toBeTruthy();
    expect(within(dialog).getByText("A FastAPI service with a Next.js console.")).toBeTruthy();
    expect(within(dialog).getByText("gpt-5-mini")).toBeTruthy();
    const modules = within(dialog).getByText("Modules", { selector: "dt" }).closest("dl");
    expect(modules?.textContent).toContain("2");
    expect(within(dialog).getByText("1,234")).toBeTruthy();
    expect(within(dialog).getAllByText("packages/api").length).toBeGreaterThan(0);
    expect(within(dialog).getAllByText("lint (ruff) · build · tests, coverage")).not.toHaveLength(
      0,
    );
    expect(within(dialog).getAllByText("lint (biome) · build · tests")).not.toHaveLength(0);
  });

  it("links the run that built a profile this run reused", async () => {
    stubApi({ [PATH]: () => json(200, stored()) });
    show({ ...BUILT, status: "reused" });

    const link = await screen.findByRole("link", { name: "Run 1b2c3d4e" });
    expect(link.getAttribute("href")).toBe(`/runs/${FIRST_RUN}`);
    expect(screen.getByText(/Reused from run/)).toBeTruthy();
  });

  it("shows a summary that holds HTML and Markdown as text", async () => {
    const hostile = "<img src=x onerror=alert(1)> **bold** <script>x</script>";
    stubApi({ [PATH]: () => json(200, stored({ summary: hostile })) });
    show(BUILT);

    expect(await screen.findByText(hostile)).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("script")).toBeNull();
    expect(document.querySelector("strong")).toBeNull();
  });

  it("says so when no summary could be written", async () => {
    stubApi({
      [PATH]: () => json(200, stored({ summary: null, summary_error: "summary_failed" })),
    });
    show({ ...BUILT, summary: "failed" });

    expect(await screen.findByText(/No summary: it could not be written/)).toBeTruthy();
  });

  it("is empty for a run with no profile, and for one that failed to make it", () => {
    stubApi({});
    const { unmount } = show(null);
    expect(screen.getByText("No profile for this run")).toBeTruthy();
    unmount();

    show({ ...BUILT, status: "failed" });
    expect(screen.getByText(/could not be profiled/)).toBeTruthy();
  });

  it("is empty when the API has no profile for it", async () => {
    stubApi({ [PATH]: () => json(404, { detail: { code: "profile_not_found" } }) });
    show(BUILT);

    expect(await screen.findByText("No profile for this run")).toBeTruthy();
  });

  it("offers Retry when the profile cannot be loaded", async () => {
    let calls = 0;
    stubApi({
      [PATH]: () => {
        calls += 1;
        return calls === 1 ? json(500, {}) : json(200, stored());
      },
    });
    show(BUILT);

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Built by this run")).toBeTruthy();
  });
});

describe("runProfile", () => {
  const event = (payload: Record<string, unknown>) =>
    ({ seq: 1, type: "repo_profile", node_id: null, payload, created_at: "" }) as never;

  it("reads the run's repo_profile event", () => {
    expect(
      runProfile([
        event({
          repo: "acme/api",
          sha: SHA,
          status: "reused",
          built_by_run_id: FIRST_RUN,
          summary: "ok",
        }),
      ]),
    ).toEqual({
      repo: "acme/api",
      sha: SHA,
      status: "reused",
      builtByRunId: FIRST_RUN,
      summary: "ok",
    });
  });

  it("is null without one", () => {
    expect(runProfile([])).toBeNull();
    expect(runProfile([event({ status: "failed" })])).toBeNull();
  });
});
