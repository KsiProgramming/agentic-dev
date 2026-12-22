import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { ConnectionView } from "@/tools/explorer/connection-view";

export async function generateMetadata({
  params,
}: PageProps<"/tools/connections/[id]">): Promise<Metadata> {
  const { id } = await params;
  return { title: `Explore ${decodeURIComponent(id)}` };
}

async function ViewForParams({ params }: Pick<PageProps<"/tools/connections/[id]">, "params">) {
  const { id } = await params;
  const connectionId = decodeURIComponent(id);
  return <ConnectionView key={connectionId} connectionId={connectionId} />;
}

/** Explore an MCP connection (15.8). */
export default function ConnectionPage({ params }: PageProps<"/tools/connections/[id]">) {
  return (
    <div className="flex w-full flex-col gap-4">
      <Suspense fallback={<LoadingState label="Loading connection…" />}>
        <ViewForParams params={params} />
      </Suspense>
    </div>
  );
}
