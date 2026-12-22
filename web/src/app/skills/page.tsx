import type { Metadata } from "next";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { SkillsView } from "@/skills/skills-view";

export const metadata: Metadata = { title: "Skills" };

/** The workspace's skills (15.6): `?import=1` opens the import sheet. */
export default function SkillsPage() {
  return (
    <Suspense fallback={<LoadingState rows={4} label="Loading skills…" />}>
      <SkillsView />
    </Suspense>
  );
}
