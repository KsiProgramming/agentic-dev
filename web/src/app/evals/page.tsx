import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { EvalsView } from "@/evals/evals-view";

export const metadata: Metadata = { title: "Evals" };

/** Score and cost per passing case of the templates and workflows (roadmap 17.4). The list
 * shows times relative to now, so it renders on the client. */
export default function EvalsPage() {
  return (
    <Suspense fallback={<LoadingState rows={4} label="Loading evals…" />}>
      <EvalsView />
    </Suspense>
  );
}
