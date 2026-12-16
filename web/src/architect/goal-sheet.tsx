"use client";

import { LoaderCircleIcon, SparklesIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useId, useState, type FormEvent, type ReactNode } from "react";

import { useGithubUser, usePolicy } from "@/api/queries";
import { ApiError, codeOf } from "@/api/errors";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { MD_UP, useMediaQuery } from "@/lib/use-media-query";
import { BUDGET_MAX_USD, BUDGET_MIN_USD, parseBudget } from "@/runs/budget";
import { ProviderChoice, copilotOptions, type RunProvider } from "@/runs/new-run/provider-choice";
import {
  EMPTY_SPEC_FILE,
  SpecFileControl,
  type SpecFileValues,
} from "@/runs/new-run/spec-file-field";
import { useReadiness } from "@/runs/new-run/readiness";
import { RepoCombobox } from "@/runs/new-run/repo-combobox";
import { useDefaultProvider } from "@/runs/new-run/use-default-provider";
import { useCreateBlankWorkflow, useWorkflows } from "@/workflows/api";
import { WORKFLOW_ID, slugify } from "@/workflows/new-workflow";

import { useCreateDraft, type DraftCreate } from "./api";
import { MAX_GOAL_FILE_BYTES, goalFileError, toGoalFile } from "./goal-file-form";
import { stashHandoff } from "./handoff";

/** The longest goal the API takes (`MAX_GOAL_CHARS`). */
export const MAX_GOAL_CHARS = 4000;

const REPO = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

export type BaseMode = "new" | "edit";
/** What happens with the goal (9.7): the Architect drafts it for review (Assisted), drafts it and
 * starts the run (Autonomous), or the person builds it themselves and the Architect only suggests
 * (Manual). */
export type LaunchMode = "review" | "run" | "manual";
/** What the goal is (9.11): described in words, or a Markdown file with an optional line. */
export type GoalSource = "describe" | "file";
export type GoalField = "goal" | "repo" | "name" | "workflow" | "budget" | "mode" | "file";
export type GoalErrors = Partial<Record<GoalField, string>>;

export interface GoalForm {
  source: GoalSource;
  /** The goal file, when `source` is `file`. */
  file: SpecFileValues;
  goal: string;
  repo: string;
  mode: BaseMode;
  name: string;
  workflowId: string;
  launch: LaunchMode;
  /** The budget of an Autonomous run, as typed. */
  budget: string;
}

/** Draft and run is offered only when the workspace allows it and the base is a new workflow:
 * Autonomous never edits a workflow a person approved. Otherwise the choice falls back to review. */
export function effectiveLaunch(
  form: Pick<GoalForm, "launch" | "mode"> & { source?: GoalSource },
  allowAutonomous: boolean,
): LaunchMode {
  // Build it yourself opens a conversation with the goal in its composer: a file is attached
  // there, so a goal that is a file is drafted instead.
  if (form.launch === "manual" && form.source === "file") return "review";
  return form.launch === "run" && !(allowAutonomous && form.mode === "new")
    ? "review"
    : form.launch;
}

/** What is wrong with the form before anything is sent; the API checks the same again. */
export function goalProblems(form: GoalForm): GoalErrors {
  const found: GoalErrors = {};
  const goal = form.goal.trim();
  if (form.source === "file") {
    const problem = goalFileError(form.file);
    if (problem) found.file = problem;
  }
  if (!goal && form.source === "describe") found.goal = "Describe what the workflow should do.";
  else if (goal.length > MAX_GOAL_CHARS) {
    found.goal = `The goal is ${goal.length} characters; at most ${MAX_GOAL_CHARS}.`;
  }
  if (!REPO.test(form.repo.trim())) found.repo = "Pick a repository, as owner/name.";
  if (form.mode === "new" && !form.name.trim()) found.name = "Give the new workflow a name.";
  if (form.mode === "edit" && !form.workflowId) found.workflow = "Pick the workflow to change.";
  if (form.launch === "run") {
    const budget = parseBudget(form.budget);
    if (budget === null || Number.isNaN(budget)) {
      found.budget = "Give the run a budget: it is the run's hard stop.";
    } else if (budget < BUDGET_MIN_USD || budget > BUDGET_MAX_USD) {
      found.budget = "From $0.01 to $1,000,000.";
    }
  }
  return found;
}

/** The request the form makes. */
export function draftRequest(
  form: GoalForm,
  provider: RunProvider,
  copilotConnectionId: string,
): DraftCreate {
  const request: DraftCreate = {
    goal: form.goal.trim(),
    repo: form.repo.trim(),
    base: form.mode === "new" ? { name: form.name.trim() } : { workflow_id: form.workflowId },
    provider,
    mode: form.launch === "run" ? "autonomous" : "assisted",
  };
  if (form.source === "file") request.goal_file = toGoalFile(form.file);
  if (form.launch === "run") request.budget_usd = parseBudget(form.budget);
  if (provider === "copilot" && copilotConnectionId) {
    request.copilot_connection_id = copilotConnectionId;
  }
  return request;
}

/** Where the API's refusal belongs on the form, from its `code`. */
export function fieldOfRefusal(code: string | null): GoalField | "provider" | null {
  switch (code) {
    case "autonomous_needs_budget":
      return "budget";
    case "autonomous_disabled":
    case "autonomous_needs_new_base":
      return "mode";
    case "goal_empty":
    case "goal_too_long":
      return "goal";
    case "spec_file_invalid":
    case "goal_file_too_large":
    case "path_invalid":
    case "path_not_found":
    case "not_a_file":
    case "github_not_connected":
      return "file";
    case "repo_invalid":
    case "repo_not_reachable":
      return "repo";
    case "workflow_not_found":
      return "workflow";
    case "copilot_connection_required":
    case "copilot_connection_not_found":
    case "copilot_needs_attention":
      return "provider";
    default:
      return null;
  }
}

/**
 * "Describe a goal" (9.4): the goal, the repository, a new workflow or one to change, and the
 * provider. Submitting queues a draft and opens its page. A side sheet from 768 px, a full-height
 * bottom sheet below, like the New workflow sheet.
 */
export function GoalSheet({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  navigate,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  navigate?: (url: string) => void;
}) {
  const wide = useMediaQuery(MD_UP);
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        side={wide ? "right" : "bottom"}
        className="data-[side=bottom]:h-svh"
        size="sm"
        data-testid="goal-sheet"
      >
        {/* Mounted only while open, so a closed sheet asks the API for nothing. */}
        <SheetBody
          onCancel={() => onOpenChange(false)}
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          navigate={navigate}
        />
      </SheetContent>
    </Sheet>
  );
}

function SheetBody({
  onCancel,
  workspaceId,
  baseUrl,
  navigate,
}: {
  onCancel: () => void;
  workspaceId: string;
  baseUrl?: string;
  navigate?: (url: string) => void;
}) {
  const router = useRouter();
  const ids = {
    form: useId(),
    goal: useId(),
    repo: useId(),
    name: useId(),
    workflow: useId(),
    budget: useId(),
    launch: useId(),
  };
  const readiness = useReadiness({ workspaceId, baseUrl });
  const workflows = useWorkflows(workspaceId, true, baseUrl);
  const githubUser = useGithubUser({ workspaceId, baseUrl });
  const defaultProvider = useDefaultProvider({ workspaceId, baseUrl });
  const create = useCreateDraft(workspaceId, baseUrl);
  const blank = useCreateBlankWorkflow(workspaceId, baseUrl);
  const policy = usePolicy({ workspaceId, baseUrl });
  const [form, setForm] = useState<GoalForm>({
    source: "describe",
    file: EMPTY_SPEC_FILE,
    goal: "",
    repo: "",
    mode: "new",
    name: "",
    workflowId: "",
    launch: "review",
    budget: "",
  });
  const allowRun = policy.data?.overrides.allow_autonomous === true;
  const defaultBudget = policy.data?.effective.budget_usd ?? null;
  const launch = effectiveLaunch(form, allowRun);
  // Until they type, the budget is the workspace's own.
  const budgetText =
    form.budget !== "" ? form.budget : defaultBudget !== null ? String(defaultBudget) : "";
  // What the person picked; until they pick, the workspace's default provider if it can be used.
  const [pick, setPick] = useState<{ provider: RunProvider; connectionId: string } | null>(null);
  const [errors, setErrors] = useState<GoalErrors & { provider?: string }>({});
  const [rootError, setRootError] = useState<ReactNode>(null);
  const accounts = copilotOptions(githubUser.data, githubUser.isError).usable;
  const provider: RunProvider =
    pick?.provider ??
    (defaultProvider.provider === "copilot" && accounts[0] ? "copilot" : "claude");
  const copilotConnectionId = pick?.connectionId ?? accounts[0]?.id ?? "";

  const set = <K extends keyof GoalForm>(key: K, value: GoalForm[K]) =>
    setForm((current) => ({ ...current, [key]: value }));
  const repos = readiness.repos;
  const selected = repos.find((r) => r.full_name === form.repo);
  const pending = create.isPending || blank.isPending;

  function go(url: string) {
    if (navigate) navigate(url);
    else router.push(url);
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    const submitted: GoalForm = { ...form, launch, budget: budgetText };
    const found = goalProblems(submitted);
    setErrors(found);
    setRootError(null);
    if (Object.keys(found).length > 0) return;
    try {
      if (launch === "manual") {
        // Build it yourself: the workflow is the person's to design; the Architect only suggests,
        // from a conversation the person opens with the goal in its composer.
        let workflowId = form.workflowId;
        if (form.mode === "new") {
          const id = slugify(form.name);
          if (!WORKFLOW_ID.test(id)) {
            setErrors({ name: "Use a name that starts with a letter." });
            return;
          }
          workflowId = (await blank.mutateAsync({ name: form.name.trim(), id })).workflow_id;
        }
        stashHandoff(workflowId, { goal: form.goal.trim(), repo: form.repo.trim() });
        go(`/workflows/${encodeURIComponent(workflowId)}?architect=1&mode=manual`);
        return;
      }
      const draft = await create.mutateAsync(
        draftRequest(submitted, provider, copilotConnectionId),
      );
      go(`/workflows/drafts/${encodeURIComponent(draft.id)}`);
    } catch (err) {
      if (err instanceof ApiError && err.code === "workflow_exists") {
        setErrors({ name: "A workflow with this id exists. Pick another name." });
        return;
      }
      const code = err instanceof ApiError ? codeOf(err.body) : null;
      const field = fieldOfRefusal(code);
      if (field && err instanceof Error) setErrors({ [field]: err.message });
      else setRootError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <>
      <SheetHeader>
        <SheetTitle>Describe a goal</SheetTitle>
        <SheetDescription>
          The Architect drafts a workflow for it in the background. Nothing runs and nothing is
          saved until you read the draft and create the workflow.
        </SheetDescription>
      </SheetHeader>
      <form
        id={ids.form}
        onSubmit={(e) => void onSubmit(e)}
        noValidate
        className="flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-4"
      >
        <Tabs
          value={form.source}
          onValueChange={(source) => set("source", source as GoalSource)}
          className="gap-3"
        >
          <TabsList aria-label="Describe it or use a file" className="w-full">
            <TabsTrigger value="describe" disabled={pending} aria-controls={undefined}>
              Describe
            </TabsTrigger>
            <TabsTrigger value="file" disabled={pending} aria-controls={undefined}>
              From a file
            </TabsTrigger>
          </TabsList>
        </Tabs>
        {form.source === "file" ? (
          <SpecFileControl
            value={form.file}
            onChange={(file) => set("file", file)}
            error={errors.file}
            label="Goal file"
            description={`A Markdown spec, RFC or README section, up to ${MAX_GOAL_FILE_BYTES / 1024} KB.`}
            example="docs/spec.md"
            maxBytes={MAX_GOAL_FILE_BYTES}
            repoHelp="Read from the repository's default branch when the draft starts."
            disabled={pending}
          />
        ) : null}
        <Field data-invalid={errors.goal ? true : undefined}>
          <FieldLabel htmlFor={ids.goal}>
            {form.source === "file" ? "What to do with it (optional)" : "Goal"}
          </FieldLabel>
          <Textarea
            id={ids.goal}
            rows={form.source === "file" ? 2 : 5}
            value={form.goal}
            disabled={pending}
            placeholder="Document the repo and open a PR after my approval"
            aria-invalid={errors.goal ? true : undefined}
            aria-describedby={errors.goal ? `${ids.goal}-error` : `${ids.goal}-help`}
            onChange={(e) => set("goal", e.target.value)}
          />
          {errors.goal ? (
            <FieldMessage id={`${ids.goal}-error`}>{errors.goal}</FieldMessage>
          ) : (
            <FieldDescription id={`${ids.goal}-help`}>
              {form.source === "file"
                ? "A short line, if the file alone is not enough."
                : "In plain language."}{" "}
              <span className="tabular-nums">
                {form.goal.trim().length} / {MAX_GOAL_CHARS}
              </span>
            </FieldDescription>
          )}
        </Field>
        <Field data-invalid={errors.repo ? true : undefined}>
          <FieldLabel htmlFor={ids.repo}>Repository</FieldLabel>
          {repos.length > 0 ? (
            <RepoCombobox
              id={ids.repo}
              repos={repos}
              value={selected?.html_url ?? ""}
              onChange={(url) =>
                set("repo", repos.find((r) => r.html_url === url)?.full_name ?? "")
              }
              manageUrl={readiness.manageUrl}
              invalid={errors.repo !== undefined}
              describedBy={errors.repo ? `${ids.repo}-error` : `${ids.repo}-help`}
              disabled={pending}
            />
          ) : (
            <Input
              id={ids.repo}
              value={form.repo}
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
              placeholder="owner/name"
              disabled={pending}
              aria-invalid={errors.repo ? true : undefined}
              aria-describedby={errors.repo ? `${ids.repo}-error` : `${ids.repo}-help`}
              onChange={(e) => set("repo", e.target.value)}
            />
          )}
          {errors.repo ? (
            <FieldMessage id={`${ids.repo}-error`}>{errors.repo}</FieldMessage>
          ) : (
            <FieldDescription id={`${ids.repo}-help`}>
              The Architect reads its profile to design for its real stack.
            </FieldDescription>
          )}
        </Field>
        <Tabs
          value={form.mode}
          onValueChange={(mode) => set("mode", mode as BaseMode)}
          className="gap-3"
        >
          <TabsList variant="segmented" aria-label="What to draft" className="w-full">
            <TabsTrigger value="new" disabled={pending} aria-controls={undefined}>
              New workflow
            </TabsTrigger>
            <TabsTrigger value="edit" disabled={pending} aria-controls={undefined}>
              Change a workflow
            </TabsTrigger>
          </TabsList>
        </Tabs>
        {form.mode === "new" ? (
          <Field data-invalid={errors.name ? true : undefined}>
            <FieldLabel htmlFor={ids.name}>Name</FieldLabel>
            <Input
              id={ids.name}
              value={form.name}
              autoComplete="off"
              placeholder="Docs flow"
              disabled={pending}
              aria-invalid={errors.name ? true : undefined}
              aria-describedby={errors.name ? `${ids.name}-error` : undefined}
              onChange={(e) => set("name", e.target.value)}
            />
            {errors.name ? (
              <FieldMessage id={`${ids.name}-error`}>{errors.name}</FieldMessage>
            ) : null}
          </Field>
        ) : (
          <Field data-invalid={errors.workflow ? true : undefined}>
            <FieldLabel htmlFor={ids.workflow}>Workflow</FieldLabel>
            <NativeSelect
              id={ids.workflow}
              value={form.workflowId}
              disabled={pending || workflows.isPending}
              aria-invalid={errors.workflow ? true : undefined}
              aria-describedby={errors.workflow ? `${ids.workflow}-error` : `${ids.workflow}-help`}
              onChange={(e) => set("workflowId", e.target.value)}
            >
              <NativeSelectOption value="">
                {workflows.isPending ? "Loading workflows…" : "Pick a workflow"}
              </NativeSelectOption>
              {(workflows.data ?? []).map((w) => (
                <NativeSelectOption key={w.workflow_id} value={w.workflow_id}>
                  {w.name}
                </NativeSelectOption>
              ))}
            </NativeSelect>
            {errors.workflow ? (
              <FieldMessage id={`${ids.workflow}-error`}>{errors.workflow}</FieldMessage>
            ) : workflows.isError ? (
              <FieldMessage id={`${ids.workflow}-help`}>Could not load the workflows.</FieldMessage>
            ) : (
              <FieldDescription id={`${ids.workflow}-help`}>
                The draft changes its latest version. Your workflow stays as it is until you accept.
              </FieldDescription>
            )}
          </Field>
        )}
        <Field data-invalid={errors.mode ? true : undefined}>
          <FieldLabel id={ids.launch}>What should happen with it?</FieldLabel>
          <Tabs
            value={launch}
            onValueChange={(next) => set("launch", next as LaunchMode)}
            className="gap-3"
          >
            <TabsList variant="segmented" aria-labelledby={ids.launch} className="w-full">
              <TabsTrigger value="review" disabled={pending} aria-controls={undefined}>
                Draft for review
              </TabsTrigger>
              {allowRun && form.mode === "new" ? (
                <TabsTrigger value="run" disabled={pending} aria-controls={undefined}>
                  Draft and run
                </TabsTrigger>
              ) : null}
              {form.source === "describe" ? (
                <TabsTrigger value="manual" disabled={pending} aria-controls={undefined}>
                  Build it yourself
                </TabsTrigger>
              ) : null}
            </TabsList>
          </Tabs>
          {errors.mode ? (
            <FieldMessage id={`${ids.launch}-error`}>{errors.mode}</FieldMessage>
          ) : (
            <FieldDescription id={`${ids.launch}-help`}>
              {launch === "run"
                ? "The Architect starts the run if the draft is valid. Pushes and pull requests still wait for your approval."
                : launch === "manual"
                  ? "You design the workflow on the canvas. The Architect only checks it and suggests, in a conversation you open."
                  : "The Architect drafts it and you read it before anything is saved."}
            </FieldDescription>
          )}
        </Field>
        {launch === "run" ? (
          <Field data-invalid={errors.budget ? true : undefined}>
            <FieldLabel htmlFor={ids.budget}>Budget (USD)</FieldLabel>
            <Input
              id={ids.budget}
              inputMode="decimal"
              autoComplete="off"
              className="tabular-nums"
              value={budgetText}
              disabled={pending}
              aria-invalid={errors.budget ? true : undefined}
              aria-describedby={errors.budget ? `${ids.budget}-error` : `${ids.budget}-help`}
              onChange={(e) => set("budget", e.target.value)}
            />
            {errors.budget ? (
              <FieldMessage id={`${ids.budget}-error`}>{errors.budget}</FieldMessage>
            ) : (
              <FieldDescription id={`${ids.budget}-help`}>
                Required. The run stops once its cost reaches this, and the draft is not started if
                its estimate is above it.
              </FieldDescription>
            )}
          </Field>
        ) : null}
        {launch !== "manual" ? (
          <ProviderChoice
            provider={provider}
            connectionId={copilotConnectionId}
            onChange={(next, id) => setPick({ provider: next, connectionId: id })}
            accounts={githubUser.data}
            failed={githubUser.isError}
            error={errors.provider}
            disabled={pending}
          />
        ) : null}
        {rootError ? (
          <Alert variant="destructive">
            <AlertDescription>{rootError}</AlertDescription>
          </Alert>
        ) : null}
      </form>
      <SheetFooter className="flex-row justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" form={ids.form} disabled={pending}>
          {pending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : (
            <SparklesIcon aria-hidden="true" data-icon="inline-start" />
          )}
          {pending
            ? launch === "manual"
              ? "Opening…"
              : "Asking…"
            : launch === "run"
              ? "Draft and run"
              : launch === "manual"
                ? "Open the builder"
                : "Draft workflow"}
        </Button>
      </SheetFooter>
    </>
  );
}
