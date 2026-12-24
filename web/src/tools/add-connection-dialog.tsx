"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { LoaderCircleIcon } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { useForm, useWatch, type UseFormRegisterReturn } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { ApiError, validationIssues } from "@/api/errors";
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
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { FieldMessage } from "@/forms/schema-form/schema-fields";

import { useCreateConnection, type NewConnection } from "./api";

/** The connection id rule of the runtime (`CONNECTION_ID_PATTERN` in `custom_tools.py`). */
export const CONNECTION_ID_PATTERN = /^[a-z][a-z0-9-]{0,47}$/;

const schema = z
  .object({
    connection_id: z
      .string()
      .trim()
      .regex(
        CONNECTION_ID_PATTERN,
        "Use lowercase letters, digits and hyphens, starting with a letter (up to 48).",
      ),
    name: z
      .string()
      .trim()
      .min(1, "Give the connection a name.")
      .max(100, "That name is too long."),
    kind: z.enum(["http", "mcp"]),
    base_url: z
      .string()
      .trim()
      .regex(/^https?:\/\/\S+$/i, "Enter a full URL starting with http:// or https://."),
    auth: z.enum(["none", "bearer", "header"]),
    header_name: z.string().trim(),
    secret: z.string(),
  })
  .superRefine((value, ctx) => {
    if (value.auth === "header" && value.header_name === "") {
      ctx.addIssue({ code: "custom", path: ["header_name"], message: "Name the header." });
    }
    if (value.auth !== "none" && value.secret === "") {
      ctx.addIssue({ code: "custom", path: ["secret"], message: "Enter the secret to send." });
    }
  });

type Values = z.infer<typeof schema>;
type FieldName = keyof Values;

/** The field each refusal of `POST /tool-connections` belongs to (codes of `agentic_store`'s
 * `ConnectionInvalidError`, and the 409). */
export const CONNECTION_ERROR_FIELDS: Record<string, FieldName> = {
  connection_id_invalid: "connection_id",
  connection_exists: "connection_id",
  name_invalid: "name",
  kind_invalid: "kind",
  auth_invalid: "auth",
  base_url_invalid: "base_url",
  header_name_invalid: "header_name",
  header_name_required: "header_name",
  secret_required: "secret",
  secret_not_allowed: "secret",
};

const FIELD_NAMES = new Set<string>(Object.values(CONNECTION_ERROR_FIELDS));

/** The field an API refusal names: by its code, else by the `loc` of a 422's first issue. */
export function errorField(err: ApiError): FieldName | null {
  if (err.code && err.code in CONNECTION_ERROR_FIELDS) return CONNECTION_ERROR_FIELDS[err.code];
  const loc = validationIssues(err.body)[0]?.loc.at(-1);
  return typeof loc === "string" && FIELD_NAMES.has(loc) ? (loc as FieldName) : null;
}

function TextField({
  label,
  help,
  error,
  registration,
  disabled,
  mono,
  placeholder,
  type,
}: {
  label: string;
  help?: string;
  error?: string;
  registration: UseFormRegisterReturn;
  disabled: boolean;
  mono?: boolean;
  placeholder?: string;
  type?: string;
}) {
  const id = useId();
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input
        id={id}
        type={type}
        autoComplete="off"
        spellCheck={false}
        placeholder={placeholder}
        className={mono ? "font-mono" : undefined}
        aria-invalid={error ? true : undefined}
        aria-describedby={[help ? `${id}-help` : null, error ? `${id}-error` : null]
          .filter(Boolean)
          .join(" ")}
        disabled={disabled}
        {...registration}
      />
      {help ? <FieldDescription id={`${id}-help`}>{help}</FieldDescription> : null}
      {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
    </Field>
  );
}

function SelectField({
  label,
  error,
  registration,
  disabled,
  children,
}: {
  label: string;
  error?: string;
  registration: UseFormRegisterReturn;
  disabled: boolean;
  children: React.ReactNode;
}) {
  const id = useId();
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <NativeSelect
        className="w-full"
        id={id}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${id}-error` : undefined}
        disabled={disabled}
        {...registration}
      >
        {children}
      </NativeSelect>
      {error ? <FieldMessage id={`${id}-error`}>{error}</FieldMessage> : null}
    </Field>
  );
}

function AddConnectionForm({
  workspaceId,
  baseUrl,
  kind,
  url,
  onClose,
  onAdded,
}: {
  workspaceId: string;
  baseUrl?: string;
  kind: NewConnection["kind"];
  url: string;
  onClose: () => void;
  onAdded: (added: NewConnection) => void;
}) {
  const create = useCreateConnection(workspaceId, baseUrl);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      connection_id: "",
      name: "",
      kind,
      base_url: url,
      // Opened to explore a server: the public ones ask for nothing.
      auth: kind === "mcp" ? "none" : "bearer",
      header_name: "",
      secret: "",
    },
  });
  // Escape or the close button can dismiss the dialog while the request is out: the connection is
  // still saved, but a dialog the user left must not move them.
  const shown = useRef(false);
  useEffect(() => {
    shown.current = true;
    return () => {
      shown.current = false;
    };
  }, []);
  const errors = form.formState.errors;
  const auth = useWatch({ control: form.control, name: "auth" });
  const pending = form.formState.isSubmitting;

  async function onSubmit(values: Values) {
    const body: NewConnection = {
      connection_id: values.connection_id,
      name: values.name,
      kind: values.kind,
      base_url: values.base_url,
      auth: values.auth,
      header_name: values.auth === "header" ? values.header_name : null,
      secret: values.auth === "none" ? null : values.secret,
    };
    try {
      await create.mutateAsync(body);
      form.reset();
      toast.success(`Connection ${values.connection_id} added.`);
      if (shown.current) onAdded(body);
    } catch (err) {
      const field = err instanceof ApiError ? errorField(err) : null;
      if (field) form.setError(field, { message: (err as ApiError).message });
    }
  }

  // A refusal that names a field shows there; anything else above the buttons.
  const formError =
    create.error && !(create.error instanceof ApiError && errorField(create.error) !== null)
      ? create.error.message
      : null;

  return (
    <>
      <form
        id="add-connection-form"
        onSubmit={(e) => void form.handleSubmit(onSubmit)(e)}
        className="flex flex-col gap-4"
        noValidate
      >
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField
            label="Id"
            mono
            placeholder="team-api"
            help="Tools name it. It cannot be changed."
            error={errors.connection_id?.message}
            registration={form.register("connection_id")}
            disabled={pending}
          />
          <TextField
            label="Name"
            placeholder="Team API"
            error={errors.name?.message}
            registration={form.register("name")}
            disabled={pending}
          />
        </div>
        <SelectField
          label="Kind"
          error={errors.kind?.message}
          registration={form.register("kind")}
          disabled={pending}
        >
          <NativeSelectOption value="http">HTTP</NativeSelectOption>
          <NativeSelectOption value="mcp">MCP</NativeSelectOption>
        </SelectField>
        <TextField
          label="Base URL"
          mono
          placeholder="https://api.example.com"
          help="The URL can never change after the connection is created: add a new connection for another address."
          error={errors.base_url?.message}
          registration={form.register("base_url")}
          disabled={pending}
        />
        <SelectField
          label="Authentication"
          error={errors.auth?.message}
          registration={form.register("auth")}
          disabled={pending}
        >
          <NativeSelectOption value="bearer">Bearer token</NativeSelectOption>
          <NativeSelectOption value="header">Custom header</NativeSelectOption>
          <NativeSelectOption value="none">None</NativeSelectOption>
        </SelectField>
        {auth === "header" ? (
          <TextField
            label="Header name"
            mono
            placeholder="X-Api-Key"
            error={errors.header_name?.message}
            registration={form.register("header_name")}
            disabled={pending}
          />
        ) : null}
        {auth !== "none" ? (
          <TextField
            label="Secret"
            type="password"
            mono
            help="Stored encrypted and never shown again."
            error={errors.secret?.message}
            registration={form.register("secret")}
            disabled={pending}
          />
        ) : null}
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
        <Button type="submit" form="add-connection-form" disabled={pending}>
          {pending ? (
            <LoaderCircleIcon
              aria-hidden="true"
              data-icon="inline-start"
              className="motion-safe:animate-spin"
            />
          ) : null}
          {pending ? "Adding…" : "Add connection"}
        </Button>
      </DialogFooter>
    </>
  );
}

/** "Add connection" (15.7): where a team's tools call. The form is mounted only while the dialog
 * is open, so the secret is dropped with it. The secret goes up once and is never read back.
 * `kind` preselects the kind (15.8, "Explore MCP server"). `onAdded` takes over from closing once
 * the connection is saved: the caller closes the dialog or leaves the page. */
export function AddConnectionDialog({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  kind = "http",
  url = "",
  onAdded,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  kind?: NewConnection["kind"];
  /** A base URL to start with (15.5: the one a drafted tool's file writes). */
  url?: string;
  onAdded?: (added: NewConnection) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Add connection</DialogTitle>
          <DialogDescription>
            A server your tools call. Tools pick a connection and add a path or a remote tool.
          </DialogDescription>
        </DialogHeader>
        <AddConnectionForm
          // The palette can ask for MCP while the dialog is already open on HTTP.
          key={kind}
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          kind={kind}
          url={url}
          onClose={() => onOpenChange(false)}
          onAdded={onAdded ?? (() => onOpenChange(false))}
        />
      </DialogContent>
    </Dialog>
  );
}
