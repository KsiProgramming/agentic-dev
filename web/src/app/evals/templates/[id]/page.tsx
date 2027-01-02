import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { EvalView } from "@/evals/eval-view";

export async function generateMetadata({
  params,
}: PageProps<"/evals/templates/[id]">): Promise<Metadata> {
  const { id } = await params;
  return { title: `Evals: ${decodeURIComponent(id)}` };
}

async function ViewForParams({ params }: Pick<PageProps<"/evals/templates/[id]">, "params">) {
  const { id } = await params;
  const subject = decodeURIComponent(id);
  return <EvalView key={subject} kind="template" id={subject} />;
}

export default function TemplateEvalsPage({ params }: PageProps<"/evals/templates/[id]">) {
  return (
    <Suspense fallback={<LoadingState rows={4} label="Loading evals…" />}>
      <ViewForParams params={params} />
    </Suspense>
  );
}
