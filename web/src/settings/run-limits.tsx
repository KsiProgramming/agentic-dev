"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { GaugeIcon, LoaderCircleIcon } from "lucide-react";
import { useId, type ReactNode } from "react";
import { Controller, useForm, type UseFormRegisterReturn } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { ApiError, validationIssues } from "@/api/errors";
import {
  usePolicy,
  useSavePolicy,
  type RunLimitOverrides,
  type RunLimits,
  type WorkspacePolicy,
} from "@/api/queries";
import { ErrorState, LoadingState } from "@/components/states";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupInput,
  InputGroupText,
} from "@/components/ui/input-group";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { budgetSchema, parseBudget } from "@/runs/budget";
import { useWorkspaceId } from "@/workspace";

import { ConfirmButton } from "./confirm-dialog";
import { ConnectionCard } from "./connection-card";

const PURPOSE =
  "What one run may use, and how long what it leaves is kept. A run that goes over a limit stops with the reason. Lower a limit to tighten it; a run keeps the limits it started with.";

type BreakerKey = keyof NonNullable<RunLimitOverrides["breakers"]>;

/** The circuit-breaker thresholds (13.7), in the order the card shows them. */
const BREAKER_FIELDS = [
  {
    key: "repeat_calls",
    label: "Same call repeated",
    unit: "calls",
    help: "Calls of one tool with the same arguments in one step before the run pauses.",
    whole: true,
  },
  {
    key: "repeat_errors",
    label: "Same error repeated",
    unit: "errors",
    help: "Errors with the same text from one tool in one step before the run pauses.",
    whole: true,
  },
  {
    key: "cost_multiple",
    label: "Step cost",
    unit: "× average",
    help: "A step pauses when it costs this many times its node's average.",
    whole: false,
  },
  {
    key: "cost_floor_usd",
    label: "Step cost floor",
    unit: "$",
    help: "The step must also cost this much above the average, so cents never trip it.",
    whole: false,
  },
  {
    key: "flip_flops",
    label: "File rewritten back",
    unit: "times",
    help: "Times one step rewrites a file back to an earlier content before the run pauses.",
    whole: true,
  },
] as const satisfies readonly {
  key: BreakerKey;
  label: string;
  unit: string;
  help: string;
  whole: boolean;
}[];

/** "" keeps the platform's threshold; otherwise a number from `min` to `max`. */
function threshold(min: number, max: number, whole: boolean) {
  return z
    .string()
    .trim()
    .refine(
      (v) => v === "" || (whole ? /^\d+$/.test(v) : /^\d+(\.\d+)?$/.test(v)),
      whole ? "A whole number, like 5." : "A number, like 3.5.",
    )
    .refine((v) => v === "" || (Number(v) >= min && Number(v) <= max), `From ${min} to ${max}.`);
}

type CountKey = Exclude<
  keyof RunLimits,
  | "wall_time_s"
  | "approval_ttl_s"
  | "budget_usd"
  | "sandbox_ttl_s"
  | "branch_retention_days"
  | "review_rounds"
>;

const COUNT_FIELDS = [
  {
    key: "agents_alive",
    label: "Agents at once",
    unit: "agents",
    help: "Agents running at the same time.",
  },
  {
    key: "agents_spawned",
    label: "Agents per run",
    unit: "agents",
    help: "Agents a run may start in all.",
  },
  {
    key: "loop_iterations",
    label: "Loop iterations",
    unit: "rounds",
    help: "The most rounds a loop may run.",
  },
  {
    key: "feature_passes",
    label: "Feature passes",
    unit: "passes",
    help: "The most passes a long-running build's feature loop may run.",
  },
  {
    key: "max_depth",
    label: "Nesting depth",
    unit: "levels",
    help: "How deep loops and maps may nest.",
  },
] as const satisfies readonly { key: CountKey; label: string; unit: string; help: string }[];

/** The most adaptations of one run a workspace may allow (9.8), and the default. */
const MAX_ADAPTATIONS = 5;
const DEFAULT_ADAPTATIONS = 2;

/** "" keeps the platform's limit; otherwise a whole number from 1 to `max`. */
function count(max: number) {
  return z
    .string()
    .trim()
    .refine((v) => v === "" || /^\d+$/.test(v), "A whole number, like 3.")
    .refine((v) => v === "" || (Number(v) >= 1 && Number(v) <= max), `From 1 to ${max}.`);
}

/** Hours, like 24 or 0.5, from 1 minute to `max` seconds; "" keeps the platform's. */
function hours(max: number) {
  return z
    .string()
    .trim()
    .refine((v) => v === "" || /^\d+(\.\d{1,2})?$/.test(v), "Hours, like 24 or 0.5.")
    .refine(
      (v) => v === "" || (ttlSeconds(v)! >= 60 && ttlSeconds(v)! <= max),
      `From 1 minute to ${duration(max)}.`,
    );
}

function schemaFor(
  defaults: RunLimits,
  ceilings: RunLimits,
  ranges: WorkspacePolicy["breakers"]["ranges"],
) {
  const minutes = z
    .string()
    .trim()
    .refine((v) => v === "" || /^\d+$/.test(v), "Whole minutes, like 30.");
  return z
    .object({
      agents_alive: count(defaults.agents_alive),
      agents_spawned: count(defaults.agents_spawned),
      loop_iterations: count(defaults.loop_iterations),
      feature_passes: count(defaults.feature_passes),
      max_depth: count(defaults.max_depth),
      wall_time_hours: minutes,
      wall_time_minutes: minutes,
      approval_ttl_hours: hours(defaults.approval_ttl_s),
      sandbox_ttl_hours: hours(ceilings.sandbox_ttl_s),
      branch_retention_days: count(ceilings.branch_retention_days),
      review_rounds: count(ceilings.review_rounds),
      budget_usd: budgetSchema(),
      repeat_calls: threshold(ranges.repeat_calls!.min, ranges.repeat_calls!.max, true),
      repeat_errors: threshold(ranges.repeat_errors!.min, ranges.repeat_errors!.max, true),
      cost_multiple: threshold(ranges.cost_multiple!.min, ranges.cost_multiple!.max, false),
      cost_floor_usd: threshold(ranges.cost_floor_usd!.min, ranges.cost_floor_usd!.max, false),
      flip_flops: threshold(ranges.flip_flops!.min, ranges.flip_flops!.max, true),
      allow_autonomous: z.boolean(),
      adapt_runs: z.boolean(),
      max_adaptations: z
        .string()
        .trim()
        .refine((v) => v === "" || /^\d+$/.test(v), "A whole number, like 2.")
        .refine((v) => v === "" || Number(v) <= MAX_ADAPTATIONS, `From 0 to ${MAX_ADAPTATIONS}.`),
    })
    .superRefine((v, ctx) => {
      const seconds = wallTimeSeconds(v.wall_time_hours, v.wall_time_minutes);
      if (seconds === null) return;
      if (seconds < 60 || seconds > defaults.wall_time_s) {
        ctx.addIssue({
          code: "custom",
          path: ["wall_time_hours"],
          message: `From 1 minute to ${duration(defaults.wall_time_s)}.`,
        });
      }
    });
}

type Values = z.infer<ReturnType<typeof schemaFor>>;

/** Seconds from the hours and minutes fields; null when both are empty (the platform's). */
function wallTimeSeconds(hours: string, minutes: string): number | null {
  if (hours.trim() === "" && minutes.trim() === "") return null;
  return (Number(hours || 0) * 60 + Number(minutes || 0)) * 60;
}

/** Seconds from a time to live in hours; null when empty (the platform's). */
function ttlSeconds(hours: string): number | null {
  return hours.trim() === "" ? null : Math.round(Number(hours) * 3600);
}

/** `7200` → "2 h", `5400` → "1 h 30 min", `90` → "1 min 30 s". */
export function duration(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const parts = [h ? `${h} h` : "", m ? `${m} min` : "", s ? `${s} s` : ""].filter(Boolean);
  return parts.length ? parts.join(" ") : "0 s";
}

function valuesOf(overrides: RunLimitOverrides): Values {
  const wall = overrides.wall_time_s;
  return {
    agents_alive: overrides.agents_alive?.toString() ?? "",
    agents_spawned: overrides.agents_spawned?.toString() ?? "",
    loop_iterations: overrides.loop_iterations?.toString() ?? "",
    feature_passes: overrides.feature_passes?.toString() ?? "",
    max_depth: overrides.max_depth?.toString() ?? "",
    wall_time_hours: wall == null ? "" : String(Math.floor(wall / 3600)),
    wall_time_minutes: wall == null ? "" : String(Math.floor((wall % 3600) / 60)),
    approval_ttl_hours:
      overrides.approval_ttl_s == null
        ? ""
        : String(Math.round((overrides.approval_ttl_s / 3600) * 100) / 100),
    sandbox_ttl_hours:
      overrides.sandbox_ttl_s == null
        ? ""
        : String(Math.round((overrides.sandbox_ttl_s / 3600) * 100) / 100),
    branch_retention_days: overrides.branch_retention_days?.toString() ?? "",
    review_rounds: overrides.review_rounds?.toString() ?? "",
    budget_usd: overrides.budget_usd?.toString() ?? "",
    repeat_calls: overrides.breakers?.repeat_calls?.toString() ?? "",
    repeat_errors: overrides.breakers?.repeat_errors?.toString() ?? "",
    cost_multiple: overrides.breakers?.cost_multiple?.toString() ?? "",
    cost_floor_usd: overrides.breakers?.cost_floor_usd?.toString() ?? "",
    flip_flops: overrides.breakers?.flip_flops?.toString() ?? "",
    allow_autonomous: overrides.allow_autonomous === true,
    adapt_runs: overrides.adapt_runs === true,
    max_adaptations: overrides.max_adaptations?.toString() ?? "",
  };
}

function overridesOf(values: Values): RunLimitOverrides {
  const number = (v: string) => (v.trim() === "" ? null : Number(v));
  return {
    agents_alive: number(values.agents_alive),
    agents_spawned: number(values.agents_spawned),
    loop_iterations: number(values.loop_iterations),
    feature_passes: number(values.feature_passes),
    max_depth: number(values.max_depth),
    wall_time_s: wallTimeSeconds(values.wall_time_hours, values.wall_time_minutes),
    approval_ttl_s: ttlSeconds(values.approval_ttl_hours),
    budget_usd: parseBudget(values.budget_usd),
    sandbox_ttl_s: ttlSeconds(values.sandbox_ttl_hours),
    branch_retention_days: number(values.branch_retention_days),
    review_rounds: number(values.review_rounds),
    allow_autonomous: values.allow_autonomous,
    adapt_runs: values.adapt_runs,
    max_adaptations: number(values.max_adaptations),
    breakers: BREAKER_FIELDS.every((f) => values[f.key].trim() === "")
      ? null
      : {
          repeat_calls: number(values.repeat_calls),
          repeat_errors: number(values.repeat_errors),
          cost_multiple: number(values.cost_multiple),
          cost_floor_usd: number(values.cost_floor_usd),
          flip_flops: number(values.flip_flops),
        },
  };
}

/** The "Run limits" card: the platform's limits, and the workspace's lower ones. */
export function RunLimitsCard({
  baseUrl,
  workspaceId: givenWorkspaceId,
}: {
  baseUrl?: string;
  workspaceId?: string;
}) {
  const workspaceId = useWorkspaceId(givenWorkspaceId);
  const policy = usePolicy({ workspaceId, baseUrl });

  const card = (children: ReactNode) => (
    <ConnectionCard icon={GaugeIcon} title="Run limits" purpose={PURPOSE} testId="limits-card">
      {children}
    </ConnectionCard>
  );

  if (policy.isPending) return card(<LoadingState rows={3} label="Loading the run limits…" />);
  if (policy.isError) {
    return card(
      <ErrorState message={policy.error.message} onRetry={() => void policy.refetch()} />,
    );
  }
  return card(
    // Remounted when the stored limits change, so the fields show what was saved.
    <LimitsForm
      key={JSON.stringify(policy.data.overrides)}
      policy={policy.data}
      workspaceId={workspaceId}
      baseUrl={baseUrl}
    />,
  );
}

function LimitsForm({
  policy,
  workspaceId,
  baseUrl,
}: {
  policy: WorkspacePolicy;
  workspaceId: string;
  baseUrl?: string;
}) {
  const save = useSavePolicy({ workspaceId, baseUrl });
  const autonomousId = useId();
  const adaptId = useId();
  const { defaults, ceilings, overrides } = policy;
  const { breakers } = policy;
  const form = useForm<Values>({
    resolver: zodResolver(schemaFor(defaults, ceilings, breakers.ranges)),
    defaultValues: valuesOf(overrides),
  });
  const errors = form.formState.errors;
  const pending = form.formState.isSubmitting || save.isPending;
  const dirty = form.formState.isDirty;
  const lowered =
    overrides.allow_autonomous === true ||
    overrides.adapt_runs === true ||
    Object.entries(overrides).some(
      ([k, v]) => k !== "breakers" && k !== "allow_autonomous" && k !== "adapt_runs" && v != null,
    ) ||
    Object.values(overrides.breakers ?? {}).some((v) => v != null);

  async function onSubmit(values: Values) {
    try {
      await save.mutateAsync(overridesOf(values));
      // The card remounts with what was stored; until then the bar has nothing left to save.
      form.reset(values);
      toast.success("Run limits saved. New runs get them.");
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 422) return; // Shown below.
      // A 422 names the field: `["body", "<limit>"]`.
      for (const issue of validationIssues(err.body)) {
        const field = issue.loc.at(-1);
        if (field === "wall_time_s") form.setError("wall_time_hours", { message: issue.msg });
        if (field === "approval_ttl_s") {
          form.setError("approval_ttl_hours", { message: issue.msg });
        }
        if (field === "budget_usd") form.setError("budget_usd", { message: issue.msg });
        if (field === "sandbox_ttl_s") form.setError("sandbox_ttl_hours", { message: issue.msg });
        if (field === "branch_retention_days") {
          form.setError("branch_retention_days", { message: issue.msg });
        }
        if (field === "review_rounds") form.setError("review_rounds", { message: issue.msg });
        if (field === "max_adaptations") {
          form.setError("max_adaptations", { message: issue.msg });
        }
        const known = COUNT_FIELDS.find((f) => f.key === field);
        if (known) form.setError(known.key, { message: issue.msg });
        const breaker = BREAKER_FIELDS.find((f) => f.key === field);
        if (breaker) form.setError(breaker.key, { message: issue.msg });
      }
    }
  }

  const formError =
    save.error && !(save.error instanceof ApiError && save.error.status === 422)
      ? save.error.message
      : null;

  return (
    <form
      onSubmit={(e) => void form.handleSubmit(onSubmit)(e)}
      className="flex flex-col gap-4"
      noValidate
      aria-label="Run limits"
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {COUNT_FIELDS.map((f) => (
          <LimitInput
            key={f.key}
            label={f.label}
            unit={f.unit}
            help={`${f.help} Platform limit: ${defaults[f.key]}.`}
            placeholder={String(defaults[f.key])}
            error={errors[f.key]?.message}
            registration={form.register(f.key)}
            disabled={pending}
          />
        ))}
      </div>
      <WallTimeInput
        platform={defaults.wall_time_s}
        error={errors.wall_time_hours?.message ?? errors.wall_time_minutes?.message}
        hours={form.register("wall_time_hours")}
        minutes={form.register("wall_time_minutes")}
        disabled={pending}
      />
      <LimitInput
        label="Approval time to live (hours)"
        help={`How long a gate waits for a decision; then the run is cancelled as "Expired". A gate may set a shorter time. Platform limit: ${duration(defaults.approval_ttl_s)}.`}
        placeholder={String(defaults.approval_ttl_s / 3600)}
        unit="h"
        inputMode="decimal"
        error={errors.approval_ttl_hours?.message}
        registration={form.register("approval_ttl_hours")}
        disabled={pending}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <LimitInput
          label="Keep a failed run's sandbox (hours)"
          help={`How long the sandbox of a failed or cancelled run stays, to look into; then it is removed and what its writers changed stays. Default ${duration(defaults.sandbox_ttl_s)}, at most ${duration(ceilings.sandbox_ttl_s)}.`}
          placeholder={String(defaults.sandbox_ttl_s / 3600)}
          unit="h"
          inputMode="decimal"
          error={errors.sandbox_ttl_hours?.message}
          registration={form.register("sandbox_ttl_hours")}
          disabled={pending}
        />
        <LimitInput
          label="Keep saved commits (days)"
          help={`How long a finished run's saved commits stay, for a rerun from a step; the files they changed stay for good. Default ${defaults.branch_retention_days} days, at most ${ceilings.branch_retention_days}.`}
          placeholder={String(defaults.branch_retention_days)}
          unit="days"
          error={errors.branch_retention_days?.message}
          registration={form.register("branch_retention_days")}
          disabled={pending}
        />
      </div>
      <LimitInput
        label="Follow-ups per pull request"
        help={`How many follow-up runs "@<app> fix this" comments on one pull request may start. Default ${defaults.review_rounds}, at most ${ceilings.review_rounds}.`}
        placeholder={String(defaults.review_rounds)}
        unit="runs"
        error={errors.review_rounds?.message}
        registration={form.register("review_rounds")}
        disabled={pending}
      />
      <LimitInput
        label="Budget (USD)"
        help="The most a run may spend; it stops once its cost reaches this. Empty: no budget, and runs are not capped. A run may set its own when it starts."
        placeholder="No budget"
        unit="$"
        unitFirst
        inputMode="decimal"
        error={errors.budget_usd?.message}
        registration={form.register("budget_usd")}
        disabled={pending}
      />
      <Controller
        control={form.control}
        name="allow_autonomous"
        render={({ field }) => (
          <Field orientation="horizontal" data-testid="allow-autonomous">
            <Switch
              id={autonomousId}
              checked={field.value}
              onCheckedChange={field.onChange}
              onBlur={field.onBlur}
              disabled={pending}
              aria-describedby={`${autonomousId}-help`}
            />
            <div className="flex flex-col gap-1">
              <FieldLabel htmlFor={autonomousId}>
                Let the Architect start runs on its own
              </FieldLabel>
              <FieldDescription id={`${autonomousId}-help`}>
                A draft in Autonomous mode, built on a template and within its budget, starts its
                run without anyone accepting the draft. Pushes, pull requests and every other write
                still wait for an approval at their gate.
              </FieldDescription>
            </div>
          </Field>
        )}
      />
      <Controller
        control={form.control}
        name="adapt_runs"
        render={({ field }) => (
          <Field orientation="horizontal" data-testid="adapt-runs">
            <Switch
              id={adaptId}
              checked={field.value}
              onCheckedChange={field.onChange}
              onBlur={field.onBlur}
              disabled={pending}
              aria-describedby={`${adaptId}-help`}
            />
            <div className="flex flex-col gap-1">
              <FieldLabel htmlFor={adaptId}>Let the Architect adapt runs at checkpoints</FieldLabel>
              <FieldDescription id={`${adaptId}-help`}>
                When a step fails, a reviewer sends work back twice or a plan is far off the
                estimate, the Architect proposes a change to the running workflow. A parameter
                tweak, like better instructions or a higher round limit, applies on its own;
                anything else waits for a person, unless the run is Autonomous and within budget.
                Off unless set; a workflow may set its own.
              </FieldDescription>
            </div>
          </Field>
        )}
      />
      <LimitInput
        label="Adaptations per run"
        help={`The most times one run may be adapted. 0 allows none. Default ${DEFAULT_ADAPTATIONS}, at most ${MAX_ADAPTATIONS}.`}
        placeholder={String(DEFAULT_ADAPTATIONS)}
        unit="changes"
        error={errors.max_adaptations?.message}
        registration={form.register("max_adaptations")}
        disabled={pending}
      />
      <fieldset className="flex flex-col gap-4" aria-label="Circuit breakers">
        <legend className="text-section font-medium">Circuit breakers</legend>
        <p className="text-meta text-foreground-secondary">
          The engine pauses a step that crosses one of these, so a person reads why and resumes or
          cancels the run. A workflow may set its own within the same ranges; none can be turned
          off.
        </p>
        <div className="grid gap-4 sm:grid-cols-2">
          {BREAKER_FIELDS.map((f) => {
            const range = breakers.ranges[f.key]!;
            return (
              <LimitInput
                key={f.key}
                label={f.label}
                unit={f.unit}
                unitFirst={f.key === "cost_floor_usd"}
                inputMode={f.whole ? "numeric" : "decimal"}
                help={`${f.help} From ${range.min} to ${range.max}; platform default ${breakers.defaults[f.key]}.`}
                placeholder={String(breakers.defaults[f.key])}
                error={errors[f.key]?.message}
                registration={form.register(f.key)}
                disabled={pending}
              />
            );
          })}
        </div>
      </fieldset>
      {formError ? (
        <Alert variant="destructive">
          <AlertDescription>{formError}</AlertDescription>
        </Alert>
      ) : null}
      {lowered ? (
        <div>
          <ConfirmButton
            label="Reset to defaults"
            title="Reset the run limits?"
            description="New runs get the platform's limits again, and no budget. Runs already started keep theirs."
            confirmLabel="Reset limits"
            disabled={pending}
            onConfirm={() =>
              save.mutate(
                // The Autonomous and adaptation switches are not limits: resetting the limits
                // leaves them as they are.
                { allow_autonomous: overrides.allow_autonomous, adapt_runs: overrides.adapt_runs },
                { onSuccess: () => toast.success("Run limits reset to the platform's.") },
              )
            }
          />
        </div>
      ) : null}
      {/* Only once there is something to save; it stays in view at the bottom while it does. */}
      {dirty ? (
        <div
          data-testid="limits-save-bar"
          className="sticky bottom-4 z-10 flex flex-wrap items-center gap-2 rounded-lg border bg-background p-3 shadow-dock"
        >
          <p role="status" className="mr-auto font-medium">
            Unsaved changes
          </p>
          <Button
            type="button"
            variant="outline"
            disabled={pending}
            onClick={() => {
              form.reset();
              save.reset();
            }}
          >
            Discard
          </Button>
          <Button type="submit" disabled={pending}>
            {form.formState.isSubmitting ? (
              <LoaderCircleIcon
                aria-hidden="true"
                data-icon="inline-start"
                className="motion-safe:animate-spin"
              />
            ) : null}
            {form.formState.isSubmitting ? "Saving…" : "Save limits"}
          </Button>
        </div>
      ) : null}
    </form>
  );
}

function LimitInput({
  label,
  unit,
  unitFirst = false,
  help,
  placeholder,
  inputMode = "numeric",
  error,
  registration,
  disabled,
}: {
  label: string;
  /** Shown in the field; the label or help already says it to a screen reader. */
  unit: string;
  unitFirst?: boolean;
  help: string;
  placeholder: string;
  inputMode?: "numeric" | "decimal";
  error: string | undefined;
  registration: UseFormRegisterReturn;
  disabled: boolean;
}) {
  const id = useId();
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <InputGroup data-disabled={disabled ? true : undefined}>
        <InputGroupInput
          id={id}
          inputMode={inputMode}
          autoComplete="off"
          placeholder={placeholder}
          className="tabular-nums"
          aria-invalid={error ? true : undefined}
          aria-describedby={[`${id}-help`, error ? `${id}-error` : null].filter(Boolean).join(" ")}
          disabled={disabled}
          {...registration}
        />
        <InputGroupAddon align={unitFirst ? "inline-start" : "inline-end"} aria-hidden="true">
          <InputGroupText>{unit}</InputGroupText>
        </InputGroupAddon>
      </InputGroup>
      <FieldDescription id={`${id}-help`}>{help}</FieldDescription>
      {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
    </Field>
  );
}

function WallTimeInput({
  platform,
  error,
  hours,
  minutes,
  disabled,
}: {
  platform: number;
  error: string | undefined;
  hours: UseFormRegisterReturn;
  minutes: UseFormRegisterReturn;
  disabled: boolean;
}) {
  const id = useId();
  const described = [`${id}-help`, error ? `${id}-error` : null].filter(Boolean).join(" ");
  return (
    <fieldset className="flex flex-col gap-2" data-invalid={error ? true : undefined}>
      <legend className="mb-2 text-meta font-medium">Wall time</legend>
      <div className="flex items-center gap-2">
        <Input
          aria-label="Wall time hours"
          inputMode="numeric"
          autoComplete="off"
          placeholder={String(Math.floor(platform / 3600))}
          className="w-20 tabular-nums"
          aria-invalid={error ? true : undefined}
          aria-describedby={described}
          disabled={disabled}
          {...hours}
        />
        <span className="text-meta text-muted-foreground">h</span>
        <Input
          aria-label="Wall time minutes"
          inputMode="numeric"
          autoComplete="off"
          placeholder={String(Math.floor((platform % 3600) / 60))}
          className="w-20 tabular-nums"
          aria-invalid={error ? true : undefined}
          aria-describedby={described}
          disabled={disabled}
          {...minutes}
        />
        <span className="text-meta text-muted-foreground">min</span>
      </div>
      <FieldDescription id={`${id}-help`}>
        Time a run may spend executing; time waiting for an approval does not count. Platform limit:{" "}
        {duration(platform)}.
      </FieldDescription>
      {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
    </fieldset>
  );
}
