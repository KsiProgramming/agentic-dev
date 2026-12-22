import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { SkillView } from "@/skills/skill-view";

export async function generateMetadata({ params }: PageProps<"/skills/[id]">): Promise<Metadata> {
  const { id } = await params;
  return { title: `Skill ${decodeURIComponent(id)}` };
}

async function ViewForParams({ params }: Pick<PageProps<"/skills/[id]">, "params">) {
  const { id } = await params;
  const skillId = decodeURIComponent(id);
  return <SkillView key={skillId} skillId={skillId} />;
}

export default function SkillPage({ params }: PageProps<"/skills/[id]">) {
  return (
    <div className="flex w-full flex-col gap-4">
      <Suspense fallback={<LoadingState label="Loading skill…" />}>
        <ViewForParams params={params} />
      </Suspense>
    </div>
  );
}
