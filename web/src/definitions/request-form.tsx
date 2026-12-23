"use client";

import { LoaderCircleIcon, SparklesIcon, UploadIcon } from "lucide-react";
import { useId, useState, type KeyboardEvent, type ReactNode } from "react";

import { useGithubUser } from "@/api/queries";
import { ApiError } from "@/api/errors";
import { MAX_GOAL_FILE_BYTES, goalFileError, toGoalFile } from "@/architect/goal-file-form";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { FieldMessage } from "@/forms/schema-form/schema-fields";
import { ProviderChoice, copilotOptions, type RunProvider } from "@/runs/new-run/provider-choice";
import { useReadiness } from "@/runs/new-run/readiness";
import { RepoCombobox } from "@/runs/new-run/repo-combobox";
import {
  EMPTY_SPEC_FILE,
  SpecFileControl,
  type SpecFileValues,
} from "@/runs/new-run/spec-file-field";
import { useDefaultProvider } from "@/runs/new-run/use-default-provider";

import {
  useCreateDefinition,
  type Definition,
  type DefinitionCreate,
  type DefinitionKind,
} from "./api";

const MAX_NOTE_CHARS = 300;
const REPO = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

type FieldName = "file" | "repo" | "provider";

const FIELD_OF_CODE: Record<string, FieldName> = {
  spec_file_invalid: "file",
  goal_file_too_large: "file",
  path_invalid: "file",
  path_not_found: "file",
  not_a_file: "file",
  github_not_connected: "file",
  repo_invalid: "repo",
  copilot_connection_required: "provider",
  copilot_connection_not_found: "provider",
  copilot_needs_attention: "provider",
};

const NOTE_EXAMPLE: Record<DefinitionKind, string> = {
  tool: "only the refund endpoints",
  skill: "only the part about reviews",
  template: "leave the branch name fixed",
};

/**
 * What a draft is asked with (15.5): the Markdown file (uploaded, or a repo and a path), an
 * optional line and the provider. It is not a `<form>`, so it can sit inside the publish sheet's
 * form; Enter in one of its inputs asks for the draft. `onImport` is offered when the file is
 * already a `SKILL.md`.
 */
export function DraftRequestForm({
  workspaceId,
  baseUrl,
  kind,
  workflow,
  onStarted,
  onImport,
  onCancel,
  className,
}: {
  workspaceId: string;
  baseUrl?: string;
  kind: DefinitionKind;
  workflow?: { id: string; version: number };
  onStarted: (draft: Definition) => void;
  onImport?: () => void;
  onCancel?: () => void;
  className?: string;
}) {
  const ids = { repo: useId(), note: useId() };
  const readiness = useReadiness({ workspaceId, baseUrl });
  const githubUser = useGithubUser({ workspaceId, baseUrl });
  const defaultProvider = useDefaultProvider({ workspaceId, baseUrl });
  const create = useCreateDefinition(workspaceId, baseUrl);
  const [file, setFile] = useState<SpecFileValues>(EMPTY_SPEC_FILE);
  const [repo, setRepo] = useState("");
  const [note, setNote] = useState("");
  const [pick, setPick] = useState<{ provider: RunProvider; connectionId: string } | null>(null);
  const [errors, setErrors] = useState<Partial<Record<FieldName, string>>>({});
  const [refused, setRefused] = useState<{ code: string | null; message: string } | null>(null);
  const accounts = copilotOptions(githubUser.data, githubUser.isError).usable;
  const provider: RunProvider =
    pick?.provider ??
    (defaultProvider.provider === "copilot" && accounts[0] ? "copilot" : "claude");
  const connectionId = pick?.connectionId ?? accounts[0]?.id ?? "";
  const repos = readiness.repos;
  const selected = repos.find((r) => r.full_name === repo);
  const pending = create.isPending;

  async function submit() {
    if (pending) return;
    const found: Partial<Record<FieldName, string>> = {};
    const problem = goalFileError(file);
    if (problem) found.file = problem;
    if (file.source === "repo" && !REPO.test(repo.trim())) {
      found.repo = "Pick a repository, as owner/name.";
    }
    setErrors(found);
    setRefused(null);
    if (Object.keys(found).length > 0) return;
    const body: DefinitionCreate = { kind, file: toGoalFile(file), provider };
    if (file.source === "repo") body.repo = repo.trim();
    if (note.trim()) body.note = note.trim();
    if (workflow) body.workflow = workflow;
    if (provider === "copilot" && connectionId) body.copilot_connection_id = connectionId;
    try {
      onStarted(await create.mutateAsync(body));
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null;
      const message = err instanceof Error ? err.message : String(err);
      const field = code ? FIELD_OF_CODE[code] : undefined;
      if (field) setErrors({ [field]: message });
      else setRefused({ code, message });
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== "Enter" || !(event.target instanceof HTMLInputElement)) return;
    if (event.target.type === "file" || event.target.type === "radio") return;
    event.preventDefault();
    void submit();
  }

  let refusal: ReactNode = null;
  if (refused?.code === "already_a_skill" && onImport) {
    refusal = (
      <Alert role="status">
        <UploadIcon aria-hidden="true" />
        <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
          <span>This file is already a SKILL.md, so there is nothing to draft.</span>
          <Button type="button" variant="outline" size="sm" onClick={onImport}>
            Import it
          </Button>
        </AlertDescription>
      </Alert>
    );
  } else if (refused) {
    refusal = (
      <Alert variant="destructive">
        <AlertDescription>{refused.message}</AlertDescription>
      </Alert>
    );
  }

  return (
    <div className={className ?? "flex flex-col gap-5"} onKeyDown={onKeyDown}>
      <SpecFileControl
        value={file}
        onChange={(next) => {
          setFile(next);
          setRefused(null);
        }}
        error={errors.file}
        label="Markdown file"
        description={`One .md file, up to ${MAX_GOAL_FILE_BYTES / 1024} KB.`}
        example="docs/api.md"
        maxBytes={MAX_GOAL_FILE_BYTES}
        repoHelp="Read from the repository's default branch when you ask."
        disabled={pending}
      />
      {file.source === "repo" ? (
        <Field data-invalid={errors.repo ? true : undefined}>
          <FieldLabel htmlFor={ids.repo}>Repository</FieldLabel>
          {repos.length > 0 ? (
            <RepoCombobox
              id={ids.repo}
              repos={repos}
              value={selected?.html_url ?? ""}
              onChange={(url) => setRepo(repos.find((r) => r.html_url === url)?.full_name ?? "")}
              manageUrl={readiness.manageUrl}
              invalid={errors.repo !== undefined}
              describedBy={errors.repo ? `${ids.repo}-error` : undefined}
              disabled={pending}
            />
          ) : (
            <Input
              id={ids.repo}
              value={repo}
              autoComplete="off"
              spellCheck={false}
              className="font-mono"
              placeholder="owner/name"
              disabled={pending}
              aria-invalid={errors.repo ? true : undefined}
              aria-describedby={errors.repo ? `${ids.repo}-error` : undefined}
              onChange={(e) => setRepo(e.target.value)}
            />
          )}
          {errors.repo ? <FieldMessage id={`${ids.repo}-error`}>{errors.repo}</FieldMessage> : null}
        </Field>
      ) : null}
      <Field>
        <FieldLabel htmlFor={ids.note}>What to draft (optional)</FieldLabel>
        <Input
          id={ids.note}
          value={note}
          maxLength={MAX_NOTE_CHARS}
          autoComplete="off"
          placeholder={NOTE_EXAMPLE[kind]}
          disabled={pending}
          aria-describedby={`${ids.note}-help`}
          onChange={(e) => setNote(e.target.value)}
        />
        <FieldDescription id={`${ids.note}-help`}>
          Token-shaped strings are replaced before the file is stored or sent to a model. Other
          secrets are not found, so remove them from the file first.
        </FieldDescription>
      </Field>
      <ProviderChoice
        provider={provider}
        connectionId={connectionId}
        onChange={(next, id) => setPick({ provider: next, connectionId: id })}
        accounts={githubUser.data}
        failed={githubUser.isError}
        error={errors.provider}
        disabled={pending}
      />
      {refusal}
      <div className="flex justify-end gap-2">
        {onCancel ? (
          <Button type="button" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
        <Button type="button" disabled={pending} onClick={() => void submit()}>
          {pending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : (
            <SparklesIcon aria-hidden="true" data-icon="inline-start" />
          )}
          {pending ? "Asking…" : "Draft from this file"}
        </Button>
      </div>
    </div>
  );
}
