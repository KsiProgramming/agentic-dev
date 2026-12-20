import type { Metadata } from "next";

import { QuestionSpendCard } from "@/settings/question-spend";
import { RunLimitsCard } from "@/settings/run-limits";
import { SettingsSection } from "@/settings/settings-nav";

export const metadata: Metadata = { title: "Limits and budgets · Settings" };

export default function LimitsPage() {
  return (
    <>
      <SettingsSection href="/settings/limits" />
      <RunLimitsCard />
      <QuestionSpendCard />
    </>
  );
}
