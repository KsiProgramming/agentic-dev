import { expect, test } from "vitest";

import type { GoldenCase } from "./evaluation-api";
import { judgeFloorText } from "./floor-note";

const open = (min_judge: number | null = null) =>
  ({ sealed: false, definition: { min_judge } }) as unknown as GoldenCase;
const sealed = { sealed: true, definition: null } as unknown as GoldenCase;

test("says when no case sets a judge floor, or how many do", () => {
  expect(judgeFloorText([])).toBeNull();
  expect(judgeFloorText([open(), open()])).toBe(
    "No case sets a judge floor (min_judge). Without one, only the fixed checks are compared, and a thinner answer can pass.",
  );
  expect(judgeFloorText([open(0.6), open(), open()])).toBe(
    "1 of 3 cases sets a judge floor (min_judge). For the others only the fixed checks are compared, and a thinner answer can pass.",
  );
  expect(judgeFloorText([open(0.6), open(0.5)])).toBe(
    "2 of 2 cases set a judge floor (min_judge).",
  );
});

test("a sealed case is never counted, as it does not show its floor", () => {
  expect(judgeFloorText([open(), sealed])).toBe(
    "No open case sets a judge floor (min_judge). Without one, only the fixed checks are compared, and a thinner answer can pass. Sealed cases are not counted.",
  );
  expect(judgeFloorText([sealed])).toBe(
    "Sealed cases do not show whether they set a judge floor (min_judge). Without one, only the fixed checks are compared, and a thinner answer can pass.",
  );
});
