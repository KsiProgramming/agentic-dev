import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { expect, test } from "vitest";

import { EVENT_TYPES } from "./types";

/** `EventSource` drops an event whose name has no listener, so a type the engine writes and this
 * list lacks never reaches the console (`write_checked` and five more did not, until now). */
test("EVENT_TYPES lists every event type the engine writes", () => {
  const source = readFileSync(
    resolve(__dirname, "../../../packages/engine/src/agentic_engine/events.py"),
    "utf8",
  );
  const written = [...source.matchAll(/^[A-Z_]+: Final = "([a-z_]+)"/gm)].map((m) => m[1]!);

  expect(written.length).toBeGreaterThan(40);
  expect(written.filter((type) => !(EVENT_TYPES as readonly string[]).includes(type))).toEqual([]);
});
