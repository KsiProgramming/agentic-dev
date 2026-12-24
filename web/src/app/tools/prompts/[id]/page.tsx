import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { PromptView } from "@/prompts/prompt-view";

export async function generateMetadata({
  params,
}: PageProps<"/tools/prompts/[id]">): Promise<Metadata> {
  const { id } = await params;
  return { title: `Prompt ${decodeURIComponent(id)}` };
}

async function ViewForParams({ params }: Pick<PageProps<"/tools/prompts/[id]">, "params">) {
  const { id } = await params;
  const promptId = decodeURIComponent(id);
  return <PromptView key={promptId} promptId={promptId} />;
}

export default function PromptPage({ params }: PageProps<"/tools/prompts/[id]">) {
  return (
    <div className="flex w-full flex-col gap-4">
      <Suspense fallback={<LoadingState label="Loading prompt…" />}>
        <ViewForParams params={params} />
      </Suspense>
    </div>
  );
}
