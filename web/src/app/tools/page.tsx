import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { ToolsView } from "@/tools/tools-view";

export const metadata: Metadata = { title: "Tools" };

/** The workspace's own tools, the connections they call (15.7) and its team prompts (15.9):
 * `?tab=connections`, `?tab=prompts`, and `?new=1` opens the "New tool" sheet,
 * `?explore=1` the MCP connection dialog. */
export default function ToolsPage() {
  return (
    <Suspense fallback={<LoadingState rows={4} label="Loading tools…" />}>
      <ToolsView />
    </Suspense>
  );
}
