"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { LoaderCircleIcon } from "lucide-react";
import { useId } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { ApiError } from "@/api/errors";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { FieldMessage } from "@/forms/schema-form/schema-fields";

import { useSetConnectionSecret } from "./api";

const schema = z.object({ secret: z.string().min(1, "Enter the new secret.") });
type Values = z.infer<typeof schema>;

function ReplaceSecretForm({
  connectionId,
  workspaceId,
  baseUrl,
  onClose,
}: {
  connectionId: string;
  workspaceId: string;
  baseUrl?: string;
  onClose: () => void;
}) {
  const id = useId();
  const save = useSetConnectionSecret(workspaceId, baseUrl);
  const form = useForm<Values>({ resolver: zodResolver(schema), defaultValues: { secret: "" } });
  const error = form.formState.errors.secret?.message;
  const pending = form.formState.isSubmitting;

  async function onSubmit({ secret }: Values) {
    try {
      await save.mutateAsync({ connectionId, secret });
      form.reset();
      toast.success("Secret replaced.");
      onClose();
    } catch (err) {
      if (err instanceof ApiError && (err.code === "secret_required" || err.status === 422)) {
        form.setError("secret", { message: err.message });
      }
    }
  }

  const formError =
    save.error && !(save.error instanceof ApiError && save.error.status === 422)
      ? save.error.message
      : null;

  return (
    <>
      <form
        id="replace-secret-form"
        onSubmit={(e) => void form.handleSubmit(onSubmit)(e)}
        className="flex flex-col gap-4"
        noValidate
      >
        <Field data-invalid={error ? true : undefined}>
          <FieldLabel htmlFor={id}>New secret</FieldLabel>
          <Input
            id={id}
            type="password"
            autoComplete="off"
            spellCheck={false}
            className="font-mono"
            aria-invalid={error ? true : undefined}
            aria-describedby={[`${id}-help`, error ? `${id}-error` : null]
              .filter(Boolean)
              .join(" ")}
            disabled={pending}
            {...form.register("secret")}
          />
          <FieldDescription id={`${id}-help`}>
            The stored secret is never shown. Saving replaces it at once.
          </FieldDescription>
          {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
        </Field>
        {formError ? (
          <Alert variant="destructive">
            <AlertDescription>{formError}</AlertDescription>
          </Alert>
        ) : null}
      </form>
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onClose} disabled={pending}>
          Cancel
        </Button>
        <Button type="submit" form="replace-secret-form" disabled={pending}>
          {pending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : null}
          {pending ? "Saving…" : "Replace secret"}
        </Button>
      </DialogFooter>
    </>
  );
}

/** "Replace secret": one write-only field that sends `{secret}` and nothing else. Open while
 * `connectionId` is set; the form is mounted only then, so the typed secret goes with the dialog. */
export function ReplaceSecretDialog({
  connectionId,
  onClose,
  workspaceId,
  baseUrl,
}: {
  connectionId: string | null;
  onClose: () => void;
  workspaceId: string;
  baseUrl?: string;
}) {
  return (
    <Dialog open={connectionId !== null} onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Replace secret</DialogTitle>
          <DialogDescription>
            New secret for the connection <span className="font-mono">{connectionId}</span>.
          </DialogDescription>
        </DialogHeader>
        {connectionId !== null ? (
          <ReplaceSecretForm
            connectionId={connectionId}
            workspaceId={workspaceId}
            baseUrl={baseUrl}
            onClose={onClose}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
