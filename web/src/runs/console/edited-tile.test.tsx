import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { EditedTile, type EditCounts } from "./run-tiles";

function counts(over: Partial<EditCounts> = {}): EditCounts {
  return {
    gates: 1,
    gates_unedited: 0,
    files: 1,
    files_skipped: 0,
    diff_fallback: false,
    agent: 10,
    kept: 8,
    edited: 2,
    added: 1,
    share: 3 / 11,
    by_file: [],
    ...over,
  };
}

describe("EditedTile", () => {
  it("shows the share with the lines and files under it, linking to the history", () => {
    render(<EditedTile counts={counts()} href="/workflows/wf?history=1" />);
    expect(screen.getByText("Edited")).toBeTruthy();
    expect(screen.getByTestId("run-edited").textContent).toBe("27%");
    expect(screen.getByText("3 of 11 lines · 1 file")).toBeTruthy();
    expect(screen.getByRole("link").getAttribute("href")).toBe("/workflows/wf?history=1");
  });

  it("shows 0% for a gate approved untouched", () => {
    render(
      <EditedTile
        counts={counts({ kept: 10, edited: 0, added: 0, share: 0, gates_unedited: 1, files: 2 })}
        href={null}
      />,
    );
    expect(screen.getByTestId("run-edited").textContent).toBe("0%");
    expect(screen.getByText("0 of 10 lines · 2 files")).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("is absent when there is no share, never an empty tile", () => {
    const { container } = render(
      <EditedTile
        counts={counts({ agent: 0, kept: 0, edited: 0, added: 0, share: null })}
        href={null}
      />,
    );
    expect(container.innerHTML).toBe("");
  });
});
