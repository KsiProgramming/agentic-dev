import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { ToolView } from "@/tools/tool-view";

export async function generateMetadata({ params }: PageProps<"/tools/[id]">): Promise<Metadata> {
  const { id } = await params;
  return { title: `Tool custom.${decodeURIComponent(id)}` };
}

async function ViewForParams({ params }: Pick<PageProps<"/tools/[id]">, "params">) {
  const { id } = await params;
  const toolId = decodeURIComponent(id);
  return <ToolView key={toolId} toolId={toolId} />;
}

export default function ToolPage({ params }: PageProps<"/tools/[id]">) {
  return (
    <div className="flex w-full flex-col gap-4">
      <Suspense fallback={<LoadingState label="Loading tool…" />}>
        <ViewForParams params={params} />
      </Suspense>
    </div>
  );
}
