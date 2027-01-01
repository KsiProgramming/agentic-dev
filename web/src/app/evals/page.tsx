import type { Metadata } from "next";

import { EvalsView } from "@/evals/evals-view";

export const metadata: Metadata = { title: "Evals" };

/** Score and cost per passing case of the templates and workflows (roadmap 17.4). */
export default function EvalsPage() {
  return <EvalsView />;
}
