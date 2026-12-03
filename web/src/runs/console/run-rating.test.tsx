import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import type { components } from "@/api/schema";
import { json, renderWithQueries, requested, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";

import { RunRating } from "./run-rating";

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

afterEach(() => {
  vi.unstubAllGlobals();
  toast.success.mockReset();
  toast.error.mockReset();
});

const RUN_ID = "00000000-0000-0000-0000-0000000000d1";
const PATH = `/runs/${RUN_ID}/rating?workspace_id=${DEFAULT_WORKSPACE_ID}`;
const GIVEN: components["schemas"]["RunRatingOut"] = {
  value: "up",
  note: "Did what we wanted.",
  rated_at: "2026-12-03T10:00:00Z",
};

function show(rating?: components["schemas"]["RunRatingOut"] | null) {
  return renderWithQueries(
    <RunRating
      runId={RUN_ID}
      workspaceId={DEFAULT_WORKSPACE_ID}
      rating={rating}
      baseUrl="http://api.test"
    />,
  );
}

const up = () => screen.getByRole("button", { name: "Rate this run useful" });
const down = () => screen.getByRole("button", { name: "Rate this run not useful" });

test("an unrated run has two unpressed buttons under one question", () => {
  show(null);

  const group = screen.getByRole("group", { name: "Was this run useful?" });
  expect(within(group).getAllByRole("button")).toHaveLength(2);
  expect(up().getAttribute("aria-pressed")).toBe("false");
  expect(down().getAttribute("aria-pressed")).toBe("false");
  expect(screen.queryByTestId("run-rating-given")).toBeNull();
});

test("a rated run shows the rating as given", () => {
  show(GIVEN);

  expect(up().getAttribute("aria-pressed")).toBe("true");
  expect(down().getAttribute("aria-pressed")).toBe("false");
  expect(screen.getByTestId("run-rating-given").textContent).toBe("Rated useful");
});

test("a rating is saved with its note, and the person is thanked", async () => {
  const fetch = stubApi({ [`PUT ${PATH}`]: () => json(200, GIVEN) });
  show(null);

  fireEvent.click(down());
  const dialog = within(await screen.findByRole("dialog", { name: "Rate this run not useful" }));
  fireEvent.change(dialog.getByLabelText("Note (optional)"), {
    target: { value: "  It missed the tests.  " },
  });
  fireEvent.click(dialog.getByRole("button", { name: "Save rating" }));

  await waitFor(() =>
    expect(toast.success).toHaveBeenCalledWith("Thanks, you rated the run not useful"),
  );
  const put = fetch.mock.calls.find(([r]) => r.method === "PUT")?.[0];
  expect(await put?.json()).toEqual({ value: "down", note: "It missed the tests." });
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

test("a blank note is sent as no note", async () => {
  const fetch = stubApi({ [`PUT ${PATH}`]: () => json(200, { ...GIVEN, note: null }) });
  show(null);

  fireEvent.click(up());
  fireEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", { name: "Save rating" }),
  );

  await waitFor(() => expect(toast.success).toHaveBeenCalled());
  const put = fetch.mock.calls.find(([r]) => r.method === "PUT")?.[0];
  expect(await put?.json()).toEqual({ value: "up", note: null });
});

test("the pressed button opens its note to edit, the other starts empty", async () => {
  show(GIVEN);

  fireEvent.click(up());
  const first = within(await screen.findByRole("dialog"));
  expect((first.getByLabelText("Note (optional)") as HTMLTextAreaElement).value).toBe(
    "Did what we wanted.",
  );
  fireEvent.click(first.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  fireEvent.click(down());
  const second = within(await screen.findByRole("dialog"));
  expect((second.getByLabelText("Note (optional)") as HTMLTextAreaElement).value).toBe("");
});

test("a rating can be removed from its dialog", async () => {
  const fetch = stubApi({ [`DELETE ${PATH}`]: () => new Response(null, { status: 204 }) });
  show(GIVEN);

  fireEvent.click(up());
  fireEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", { name: "Remove rating" }),
  );

  await waitFor(() => expect(toast.success).toHaveBeenCalledWith("Rating removed"));
  expect(requested(fetch)).toEqual([`DELETE ${PATH}`]);
});

test("an unrated run's dialog offers no Remove", async () => {
  show(null);

  fireEvent.click(up());
  const dialog = within(await screen.findByRole("dialog"));
  expect(dialog.queryByRole("button", { name: "Remove rating" })).toBeNull();
});

test("a refusal is shown in the dialog, which stays open", async () => {
  stubApi({ [`PUT ${PATH}`]: () => json(409, { detail: "run_not_ended: it is running" }) });
  show(null);

  fireEvent.click(up());
  fireEvent.click(
    within(await screen.findByRole("dialog")).getByRole("button", { name: "Save rating" }),
  );

  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toBe("The run has not ended, so it cannot be rated yet.");
  expect(screen.getByRole("dialog")).toBeDefined();
  expect(toast.success).not.toHaveBeenCalled();
});

test("the note is capped at 500 characters", async () => {
  show(null);

  fireEvent.click(up());
  const note = within(await screen.findByRole("dialog")).getByLabelText("Note (optional)");
  expect(note.getAttribute("maxlength")).toBe("500");
});

test("the buttons are reachable by keyboard", () => {
  show(null);

  up().focus();
  expect(document.activeElement).toBe(up());
  expect(up().tagName).toBe("BUTTON");
  expect(down().tagName).toBe("BUTTON");
});
