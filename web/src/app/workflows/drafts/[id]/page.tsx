import type { Metadata } from "next";
import { Suspense } from "react";

import { DraftView } from "@/architect/draft-view";
import { LoadingState } from "@/components/states";

export const metadata: Metadata = { title: "Workflow draft" };

async function DraftForParams({ params }: Pick<PageProps<"/workflows/drafts/[id]">, "params">) {
  const { id } = await params;
  return <DraftView key={id} draftId={decodeURIComponent(id)} />;
}

/** A draft of the Architect (9.4): read while it runs, accepted as a workflow once valid. */
export default function DraftPage({ params }: PageProps<"/workflows/drafts/[id]">) {
  return (
    <Suspense fallback={<LoadingState rows={6} label="Loading the draft…" />}>
      <DraftForParams params={params} />
    </Suspense>
  );
}
