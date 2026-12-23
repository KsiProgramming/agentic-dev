import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { DefinitionDraftView } from "@/definitions/draft-view";

export const metadata: Metadata = { title: "Skill from a file" };

async function ViewForParams({ params }: Pick<PageProps<"/skills/drafts/[id]">, "params">) {
  const { id } = await params;
  const draftId = decodeURIComponent(id);
  return <DefinitionDraftView key={draftId} draftId={draftId} />;
}

export default function SkillDraftPage({ params }: PageProps<"/skills/drafts/[id]">) {
  return (
    <div className="flex w-full flex-col gap-4">
      <Suspense fallback={<LoadingState label="Loading the draft…" />}>
        <ViewForParams params={params} />
      </Suspense>
    </div>
  );
}
