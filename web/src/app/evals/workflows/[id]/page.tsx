import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { EvalView } from "@/evals/eval-view";

export async function generateMetadata({
  params,
}: PageProps<"/evals/workflows/[id]">): Promise<Metadata> {
  const { id } = await params;
  return { title: `Evals: ${decodeURIComponent(id)}` };
}

async function ViewForParams({ params }: Pick<PageProps<"/evals/workflows/[id]">, "params">) {
  const { id } = await params;
  const subject = decodeURIComponent(id);
  return <EvalView key={subject} kind="workflow" id={subject} />;
}

export default function WorkflowEvalsPage({ params }: PageProps<"/evals/workflows/[id]">) {
  return (
    <Suspense fallback={<LoadingState rows={4} label="Loading evals…" />}>
      <ViewForParams params={params} />
    </Suspense>
  );
}
