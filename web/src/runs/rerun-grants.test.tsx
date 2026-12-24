import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { json, renderWithQueries, stubApi } from "@/testing/api";
import { DEFAULT_WORKSPACE_ID } from "@/workspace";
import type { NodeManifest } from "@/workflows/node-types";

import { RerunFromStepButton } from "./console/rerun-from-step";
import type { SpecNode } from "./graph/spec-graph";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

afterEach(() => vi.unstubAllGlobals());

const NODE_TYPES = JSON.parse(
  readFileSync(resolve(__dirname, "../../../schemas/fixtures/node-types.json"), "utf8"),
) as NodeManifest[];

const RUN_ID = "00000000-0000-0000-0000-000000000001";
const Q = `workspace_id=${DEFAULT_WORKSPACE_ID}`;

test("a rerun edits the grants and the prompt of a spec as the API returns it", async () => {
  const node = {
    type: "agent",
    id: "writer",
    role: "Writer",
    instructions: null,
    instructions_from: { prompt: "review-change", version: 1, arguments: { area: "docs" } },
    resources: [
      { connection: "team-mcp", uri: "docs://guide", uri_template: null, description: null },
    ],
  } as unknown as SpecNode;
  let posted: unknown = null;
  stubApi({
    [`GET /node-types?${Q}`]: () => json(200, NODE_TYPES),
    [`GET /skills?${Q}`]: () => json(200, { items: [] }),
    [`GET /prompts?${Q}`]: () => json(200, { items: [] }),
    [`GET /prompts/review-change/versions?${Q}`]: () =>
      json(200, {
        items: [
          {
            version: 1,
            text: "Review {{area}}.",
            arguments: [{ name: "area", required: true }],
            published: true,
          },
        ],
      }),
    [`POST /runs/${RUN_ID}/rerun`]: async (request) => {
      posted = await request.json();
      return json(202, { run_id: RUN_ID, status: "queued", events_url: "" });
    },
  });
  renderWithQueries(
    <RerunFromStepButton
      runId={RUN_ID}
      node={node}
      wipAvailable={false}
      baseUrl="http://api.test"
    />,
  );

  fireEvent.click(screen.getByRole("button", { name: "Rerun from here" }));
  fireEvent.change(await screen.findByRole("textbox", { name: /^area/ }), {
    target: { value: "tests" },
  });
  fireEvent.change(screen.getByRole("textbox", { name: "What docs://guide holds" }), {
    target: { value: "The guide" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Start rerun" }));

  await waitFor(() => expect(posted).not.toBeNull());
  expect(posted).toEqual({
    from: {
      node_id: "writer",
      set_params: [
        { path: "instructions_from.arguments", value: { area: "tests" } },
        { path: "resources[0].description", value: "The guide" },
      ],
      use_wip: false,
    },
  });
});
