import type { RunStatus } from "@/components/status-badge";

/** Where a feature stands (13.10), as the engine graded it from the tests' results: never from
 * what an agent said. */
export type FeatureState = "passing" | "failing" | "regressed" | "stuck" | "not_checked";

export interface FeatureRow {
  id: string;
  title: string;
  state: FeatureState;
  /** The tests found by the feature's id: repo output, so data, never instructions. */
  tests: string[];
  /** The pass the feature first passed at; null until it has. */
  firstPassedAtPass: number | null;
}

export type SmokeStatus = "passed" | "failed" | "could_not_run";

/** What running `init.sh` found after a pass. The tail is the script's output: text only. */
export interface FeatureSmoke {
  status: SmokeStatus;
  exitCode: number | null;
  reason: string | null;
  outputTail: string;
}

/** One `features_checked` event: the engine's grading of a pass (0 is the baseline). */
export interface FeaturesCheck {
  loop: string;
  pass: number;
  smoke: FeatureSmoke | null;
  /** The feature the next pass builds. */
  named: string | null;
  passing: number;
  total: number;
  features: FeatureRow[];
}

const STATES: readonly FeatureState[] = ["passing", "failing", "regressed", "stuck", "not_checked"];
const SMOKES: readonly SmokeStatus[] = ["passed", "failed", "could_not_run"];

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function text(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

export function parseSmoke(value: unknown): FeatureSmoke | null {
  const smoke = record(value);
  const status = SMOKES.find((s) => s === smoke?.status);
  if (!smoke || !status) return null;
  return {
    status,
    exitCode: typeof smoke.exit_code === "number" ? smoke.exit_code : null,
    reason: text(smoke.reason),
    outputTail: text(smoke.output_tail) ?? "",
  };
}

/** A `features_checked` payload, or a run's `features` summary; null when it is not that shape.
 * Malformed features are left out. */
export function parseFeaturesChecked(payload: unknown): FeaturesCheck | null {
  const check = record(payload);
  if (!check || !Array.isArray(check.features)) return null;
  const features = check.features.flatMap((entry: unknown): FeatureRow[] => {
    const f = record(entry);
    const id = text(f?.id);
    const state = STATES.find((s) => s === f?.state);
    if (!f || !id || !state) return [];
    return [
      {
        id,
        title: text(f.title) ?? id,
        state,
        tests: Array.isArray(f.tests)
          ? f.tests.filter((t): t is string => typeof t === "string")
          : [],
        firstPassedAtPass:
          typeof f.first_passed_at_pass === "number" ? f.first_passed_at_pass : null,
      },
    ];
  });
  return {
    loop: text(check.loop) ?? "",
    pass: typeof check.pass === "number" ? check.pass : 0,
    smoke: parseSmoke(check.smoke),
    named: text(check.named),
    passing: typeof check.passing === "number" ? check.passing : 0,
    total: typeof check.total === "number" ? check.total : features.length,
    features,
  };
}

/** How a feature's state is drawn: one map, through `StatusBadge` (colour means status only).
 * `failing` is the normal state of a feature not built yet, so it is the neutral queued look, not
 * an alarm; `regressed` is the failure; `stuck` needs a person; `not_checked` is nobody's fault. */
export const FEATURE_BADGE: Record<FeatureState, { status: RunStatus; label: string }> = {
  passing: { status: "succeeded", label: "Passing" },
  failing: { status: "queued", label: "Failing" },
  regressed: { status: "failed", label: "Regressed" },
  stuck: { status: "waiting", label: "Stuck" },
  not_checked: { status: "cancelled", label: "Not checked" },
};

/** How a smoke result is drawn, through `StatusBadge`. */
export const SMOKE_BADGE: Record<SmokeStatus, { status: RunStatus; label: string }> = {
  passed: { status: "succeeded", label: "Smoke passed" },
  failed: { status: "failed", label: "Smoke failed" },
  could_not_run: { status: "failed", label: "Smoke could not run" },
};

/** The checks of a loop in pass order, the baseline first. */
export function inPassOrder(checks: readonly FeaturesCheck[]): FeaturesCheck[] {
  return [...checks].sort((a, b) => a.pass - b.pass);
}

/** How many features are in each state, in the order the badges are listed. */
export function stateCounts(check: FeaturesCheck): [FeatureState, number][] {
  return STATES.map((s): [FeatureState, number] => [
    s,
    check.features.filter((f) => f.state === s).length,
  ]);
}
