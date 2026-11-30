import { expect, test } from "vitest";

import { badgeOfDraft, failureText, outcomeText } from "./status";

test("each draft status has a StatusBadge variant and its own wording", () => {
  expect(badgeOfDraft({ status: "queued", failure: null })).toEqual({
    status: "queued",
    label: "Queued",
  });
  expect(badgeOfDraft({ status: "running", failure: null })).toEqual({
    status: "running",
    label: "Drafting",
  });
  expect(badgeOfDraft({ status: "valid", failure: null })).toEqual({
    status: "succeeded",
    label: "Valid",
  });
  expect(badgeOfDraft({ status: "invalid", failure: null })).toEqual({
    status: "failed",
    label: "Not valid",
  });
  expect(badgeOfDraft({ status: "no_proposal", failure: null })).toEqual({
    status: "failed",
    label: "No draft",
  });
  expect(badgeOfDraft({ status: "failed", failure: "timed_out" })).toEqual({
    status: "failed",
    label: "Failed",
  });
});

test("a cancelled draft is grey, not red", () => {
  expect(badgeOfDraft({ status: "failed", failure: "cancelled" })).toEqual({
    status: "cancelled",
    label: "Cancelled",
  });
});

test("failure codes are sentences, never the code", () => {
  for (const code of [
    "provider_failed",
    "timed_out",
    "cancelled",
    "base_not_found",
    "internal_error",
    "worker_lost",
  ]) {
    expect(failureText(code)).toMatch(/\.$/);
    expect(failureText(code)).not.toContain("_");
  }
  expect(failureText(null)).toBeNull();
  expect(failureText("something_new")).toBe("The draft failed.");
});

test("only a draft that did not end valid has an outcome sentence", () => {
  expect(outcomeText({ status: "valid", failure: null })).toBeNull();
  expect(outcomeText({ status: "running", failure: null })).toBeNull();
  expect(outcomeText({ status: "invalid", failure: null })).toMatch(/rounds/);
  expect(outcomeText({ status: "no_proposal", failure: null })).toMatch(/without handing in/);
  expect(outcomeText({ status: "failed", failure: "worker_lost" })).toMatch(/worker stopped/);
});

test("a chat turn that only answered is a success, and its failures speak to a conversation", () => {
  expect(badgeOfDraft({ status: "answered", failure: null })).toEqual({
    status: "succeeded",
    label: "Answered",
  });
  expect(failureText("base_not_found", "message")).toBe(
    "The workflow changed since you asked; ask again.",
  );
  expect(failureText("base_not_found")).toBe("The workflow the draft started from was deleted.");
  expect(outcomeText({ status: "failed", failure: "cancelled", kind: "message" })).toBe(
    "The turn was stopped.",
  );
});
