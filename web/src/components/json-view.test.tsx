import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { JsonView } from "./json-view";

// jsdom applies no CSS, so this holds the rule itself: `group-open` follows any open ancestor,
// which made a collapsed node inside an open one look open and empty.
test("a collapsed node inside an open one is styled from its own open state", () => {
  const { container } = render(<JsonView value={{ a: { b: { c: 1 } } }} openDepth={2} />);

  expect(screen.getAllByText(/1 entry/).length).toBeGreaterThan(0);
  expect(container.innerHTML).not.toContain("group-open:");
});
