import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";

import type { TemplateHistoryItem, WorkflowVersionItem } from "./api";
import { HistorySheet, templateOutcome, type TemplateState } from "./history";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const VERSIONS: WorkflowVersionItem[] = [3, 2, 1].map((n) => ({
  version: n,
  base_version: n > 1 ? n - 1 : null,
  created_at: "2026-11-02T10:00:00Z",
  op_count: 1,
  restored_from: null,
}));

const row = (extra: Partial<TemplateHistoryItem>): TemplateHistoryItem => ({
  template_version: 1,
  version: 1,
  name: "Flow",
  published_at: "2026-12-01T10:00:00Z",
  withdrawn_at: null,
  withdrawn_reason: null,
  replaced_by: null,
  ...extra,
});

function show(template: TemplateState | undefined) {
  render(
    <HistorySheet
      open
      onOpenChange={() => {}}
      workflowId="flow"
      shown={3}
      versions={{ data: VERSIONS, error: null, retry: () => {} }}
      template={template}
      onOpen={() => {}}
    />,
  );
}

test("without a template state the sheet has no Template section", () => {
  show(undefined);
  expect(screen.queryByText("Template")).toBeNull();
});

test("the Template section loads, then says it is empty", () => {
  show({ data: undefined, error: null, retry: () => {} });
  expect(screen.getByText("Loading template history…")).toBeDefined();
});

test("a workflow never published says so", () => {
  show({ data: [], error: null, retry: () => {} });
  expect(screen.getByText("Not published as a template.")).toBeDefined();
  expect(screen.queryByTestId("template-badge")).toBeNull();
});

test("a failed load shows the error with Retry", () => {
  const retry = vi.fn();
  show({ data: undefined, error: "Could not load the template", retry });
  expect(screen.getByText("Could not load the template")).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(retry).toHaveBeenCalled();
});

test("each template version says what became of it, and its workflow version is marked", () => {
  show({
    error: null,
    retry: () => {},
    data: [
      row({ template_version: 3, version: 3 }),
      row({
        template_version: 2,
        version: 2,
        withdrawn_at: "2026-12-02T10:00:00Z",
        withdrawn_reason: "replaced",
        replaced_by: 3,
      }),
      row({
        template_version: 1,
        version: 1,
        withdrawn_at: "2026-12-01T12:00:00Z",
        withdrawn_reason: "unpublished",
      }),
    ],
  });

  const items = within(screen.getByTestId("template-list")).getAllByRole("listitem");
  expect(items).toHaveLength(3);
  expect(items[0].textContent).toContain("Template version 3");
  expect(items[0].textContent).toContain("Version 3");
  expect(items[0].textContent).toContain("Live");
  expect(items[1].textContent).toContain("Replaced by template version 3");
  expect(items[2].textContent).toContain("Unpublished");
  expect(items[0].querySelector("time")).not.toBeNull();

  const links = within(screen.getByTestId("version-list")).getAllByRole("link");
  expect(links.every((l) => within(l).queryByTestId("template-badge") !== null)).toBe(true);
});

test("a withdrawal for another reason is just withdrawn", () => {
  expect(
    templateOutcome(row({ withdrawn_at: "2026-12-02T10:00:00Z", withdrawn_reason: "low_rating" })),
  ).toBe("Withdrawn");
});

test("a held version says why, and each template version what the gate said", () => {
  show({
    error: null,
    retry: () => {},
    held: { version: 4, code: "scored_worse" },
    data: [
      row({
        template_version: 3,
        version: 3,
        gate: { state: "override", cases: 2, passed: 1, override_reason: "Wrong case" },
      }),
    ],
  });
  expect(screen.getByTestId("template-held").textContent).toContain(
    "Version 4 is held back: it does worse on the golden cases.",
  );
  expect(screen.getByText("Published with an override: Wrong case")).toBeDefined();
});
