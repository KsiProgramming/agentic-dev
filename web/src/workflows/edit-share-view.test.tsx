import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import { EditShareSection, VersionShareLine } from "./edit-share-view";
import type { EditShare, ShareBucket } from "./edit-share";

function bucket(over: Partial<ShareBucket> = {}): ShareBucket {
  return {
    runs: 5,
    gates: 5,
    gates_unedited: 3,
    agent: 100,
    kept: 88,
    edited: 12,
    added: 0,
    share: 0.12,
    ...over,
  };
}

const EMPTY = bucket({
  runs: 0,
  gates: 0,
  gates_unedited: 0,
  agent: 0,
  kept: 0,
  edited: 0,
  share: null,
});

function data(over: Partial<EditShare> = {}): EditShare {
  return {
    window: { last_30_days: bucket({ runs: 2, share: 0.25 }), all_time: bucket() },
    by_week: [
      { ...EMPTY, week_start: "2026-12-07" },
      { ...bucket({ runs: 2, share: 0.25 }), week_start: "2026-12-14" },
    ],
    by_version: [],
    ...over,
  };
}

test("the strip gives the last 30 days and all time, each with its runs", () => {
  render(<EditShareSection state={{ data: data(), error: null, retry: vi.fn() }} />);
  const strip = document.querySelector<HTMLElement>("[data-slot=stat-strip]")!;
  expect(within(strip).getByText("Last 30 days")).toBeTruthy();
  expect(within(strip).getByText("25%")).toBeTruthy();
  expect(within(strip).getByText("12%")).toBeTruthy();
  expect(within(strip).getByText("2 runs")).toBeTruthy();
  expect(within(strip).getByText("5 runs")).toBeTruthy();
});

test("weeks are listed newest first, and a week with no runs shows a placeholder", () => {
  render(<EditShareSection state={{ data: data(), error: null, retry: vi.fn() }} />);
  const weeks = within(screen.getByTestId("share-weeks")).getAllByRole("listitem");
  expect(weeks).toHaveLength(2);
  expect(weeks[0].textContent).toContain("25%");
  expect(weeks[0].textContent).toContain("2 runs");
  expect(weeks[1].textContent).toContain("—");
  expect(weeks[1].textContent).not.toContain("run");
});

test("a workflow with no counted run says so", () => {
  const empty = data({ window: { last_30_days: EMPTY, all_time: EMPTY } });
  render(<EditShareSection state={{ data: empty, error: null, retry: vi.fn() }} />);
  expect(screen.getByText("No approved changes yet.")).toBeTruthy();
  expect(screen.queryByTestId("share-weeks")).toBeNull();
});

test("loading and error states, with Retry", () => {
  const retry = vi.fn();
  const { rerender } = render(<EditShareSection state={{ data: undefined, error: null, retry }} />);
  expect(screen.getByText("Loading the share edited…")).toBeTruthy();
  rerender(<EditShareSection state={{ data: undefined, error: "Boom", retry }} />);
  expect(screen.getByRole("alert").textContent).toBe("Boom");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalled();
});

test("a version row says how much was edited, and nothing without counted runs", () => {
  const { container, rerender } = render(<VersionShareLine bucket={bucket()} />);
  expect(screen.getByTestId("version-share").textContent).toBe("Edited 12% · 5 runs");
  rerender(<VersionShareLine bucket={EMPTY} />);
  expect(container.innerHTML).toBe("");
  rerender(<VersionShareLine bucket={undefined} />);
  expect(container.innerHTML).toBe("");
});
