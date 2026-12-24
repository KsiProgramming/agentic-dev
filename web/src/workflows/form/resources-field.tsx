"use client";

import { errorId, type FieldProps } from "@rjsf/utils";
import { PlusIcon, XIcon } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { apiBaseUrl } from "@/api/client";
import { failure } from "@/api/errors";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";
import { useToolConnections } from "@/tools/api";
import {
  closeSession,
  listResources,
  listTemplates,
  openSession,
  type ExplorerResource,
  type ExplorerTemplate,
  type SessionRef,
} from "@/tools/explorer/api";

import { pickerPlace } from "./picker-context";

/** The engine's limits on a node's grants (15.9). */
const MAX_RESOURCES = 8;
const DESCRIPTION_MAX = 500;

interface Grant {
  connection: string;
  uri?: string;
  uri_template?: string;
  description?: string;
}

const isGrant = (value: unknown): value is Grant =>
  typeof value === "object" && value !== null && typeof (value as Grant).connection === "string";

const addressOf = (grant: Grant) => grant.uri ?? grant.uri_template ?? "";

type Listed =
  | { phase: "loading" }
  | { phase: "failed"; message: string }
  | { phase: "listed"; resources: ExplorerResource[]; templates: ExplorerTemplate[] };

/** What one connection's server lists, over an explorer session that lives as long as this does.
 * Everything in it is the server's text: data. */
function ServerList({
  workspaceId,
  connectionId,
  baseUrl,
  onPick,
}: {
  workspaceId: string;
  connectionId: string;
  baseUrl: string;
  onPick: (picked: { uri: string } | { uri_template: string }) => void;
}) {
  const [listed, setListed] = useState<Listed>({ phase: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let left = false;
    let ref: SessionRef | null = null;
    async function load() {
      try {
        const info = await openSession(workspaceId, connectionId, baseUrl);
        const session = { workspaceId, connectionId, sessionId: info.session_id, baseUrl };
        if (left) return closeSession(session);
        ref = session;
        const offers = info.capabilities.resources;
        const [resources, templates] = offers
          ? await Promise.all([listResources(session), listTemplates(session)])
          : [[], []];
        if (!left) setListed({ phase: "listed", resources, templates });
      } catch (err) {
        if (!left) setListed({ phase: "failed", message: failure(err) });
      }
    }
    void load();
    return () => {
      left = true;
      if (ref) closeSession(ref);
    };
  }, [workspaceId, connectionId, baseUrl, attempt]);

  if (listed.phase === "loading") return <LoadingState rows={2} label="Asking the server…" />;
  if (listed.phase === "failed") {
    return (
      <ErrorState
        message={`${listed.message} You can still type a URI.`}
        onRetry={() => {
          setListed({ phase: "loading" });
          setAttempt((n) => n + 1);
        }}
      />
    );
  }
  const items = [
    ...listed.resources.map((r) => ({
      address: r.uri,
      about: r.description,
      picked: { uri: r.uri },
      template: false,
    })),
    ...listed.templates.map((t) => ({
      address: t.uri_template,
      about: t.description,
      picked: { uri_template: t.uri_template },
      template: true,
    })),
  ];
  if (items.length === 0) {
    return (
      <p className="text-meta text-foreground-secondary">
        The server lists no resource. You can still type a URI.
      </p>
    );
  }
  return (
    <ul
      aria-label="The server's resources"
      tabIndex={0}
      className="flex max-h-56 min-w-0 flex-col gap-1 overflow-y-auto"
    >
      {items.map((item) => (
        <li key={`${item.template} ${item.address}`} className="min-w-0">
          <button
            type="button"
            onClick={() => onPick(item.picked)}
            className="flex w-full min-w-0 flex-col items-start rounded-md border px-2 py-1.5 text-left outline-none hover:bg-surface-subtle focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="font-mono text-caption break-all">{item.address}</span>
            {item.template ? (
              <span className="text-caption text-muted-foreground">URI template</span>
            ) : null}
            {item.about ? (
              <span className="text-caption break-words text-foreground-secondary">
                {item.about}
              </span>
            ) : null}
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Choose one grant: a connection, then a listed resource or template, or a typed URI. */
function Picker({
  workspaceId,
  baseUrl,
  taken,
  onAdd,
  onCancel,
}: {
  workspaceId: string;
  baseUrl: string;
  taken: Grant[];
  onAdd: (grant: Grant) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const connections = useToolConnections(workspaceId, baseUrl);
  const [connection, setConnection] = useState("");
  const [address, setAddress] = useState("");
  // Which kind was picked from the list; a typed address with a `{` is a template.
  const [picked, setPicked] = useState<"uri" | "uri_template" | null>(null);
  const [description, setDescription] = useState("");

  if (connections.isPending) return <LoadingState rows={2} label="Loading connections…" />;
  if (connections.isError) {
    return (
      <ErrorState message={connections.error.message} onRetry={() => void connections.refetch()} />
    );
  }
  const mcp = connections.data.filter((c) => c.kind === "mcp");
  const typed = address.trim();
  const duplicate = taken.some((g) => g.connection === connection && addressOf(g) === typed);
  const kind = picked ?? (typed.includes("{") ? "uri_template" : "uri");

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-lg border p-3">
      {mcp.length === 0 ? (
        <p className="text-meta text-foreground-secondary">
          The workspace has no MCP connection. Add one on the Tools page.
        </p>
      ) : (
        <>
          <Label htmlFor={`${id}-connection`} className="text-meta">
            Connection
          </Label>
          <NativeSelect
            id={`${id}-connection`}
            className="w-full"
            value={connection}
            onChange={(e) => {
              setConnection(e.target.value);
              setAddress("");
              setPicked(null);
            }}
          >
            <NativeSelectOption value="">Choose a connection</NativeSelectOption>
            {mcp.map((c) => (
              <NativeSelectOption key={c.connection_id} value={c.connection_id}>
                {c.name}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </>
      )}
      {connection ? (
        <>
          <ServerList
            key={connection}
            workspaceId={workspaceId}
            connectionId={connection}
            baseUrl={baseUrl}
            onPick={(item) => {
              setAddress("uri" in item ? item.uri : item.uri_template);
              setPicked("uri" in item ? "uri" : "uri_template");
            }}
          />
          <Label htmlFor={`${id}-uri`} className="text-meta">
            URI or URI template
          </Label>
          <Input
            id={`${id}-uri`}
            value={address}
            maxLength={2048}
            spellCheck={false}
            autoComplete="off"
            className="font-mono"
            aria-invalid={duplicate || undefined}
            onChange={(e) => {
              setAddress(e.target.value);
              setPicked(null);
            }}
          />
          {duplicate ? (
            <p role="alert" className="text-caption text-status-failed">
              This step already has this resource.
            </p>
          ) : null}
          <Label htmlFor={`${id}-about`} className="text-meta">
            What it holds (optional)
          </Label>
          <Input
            id={`${id}-about`}
            value={description}
            maxLength={DESCRIPTION_MAX}
            autoComplete="off"
            onChange={(e) => setDescription(e.target.value)}
          />
        </>
      ) : null}
      <div className="flex justify-end gap-2">
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          size="sm"
          disabled={!connection || !typed || duplicate}
          onClick={() =>
            onAdd({
              connection,
              [kind]: typed,
              ...(description.trim() ? { description: description.trim() } : {}),
            })
          }
        >
          Add
        </Button>
      </div>
    </div>
  );
}

/**
 * An agent's `resources` (15.9, `ui:field: resources`): the MCP resources it may read, each a
 * URI or a URI template on a connection, with the author's own description. The server's
 * description is shown while choosing and never copied into the grant.
 */
export function ResourcesField(props: FieldProps) {
  const { formData, onChange, fieldPathId, schema, name, disabled, readonly, rawErrors, registry } =
    props;
  const { workspaceId, baseUrl = apiBaseUrl() } = pickerPlace(registry.formContext);
  const [adding, setAdding] = useState(false);
  const grants: Grant[] = Array.isArray(formData) ? formData.filter(isGrant) : [];
  const locked = !!disabled || !!readonly;
  const set = (next: Grant[]) => onChange(next as never, fieldPathId.path);
  const full = grants.length >= MAX_RESOURCES;

  return (
    <fieldset id={fieldPathId.$id} className="flex min-w-0 flex-col gap-2">
      <legend className="text-meta font-medium text-foreground">{schema.title ?? name}</legend>
      <p className="text-caption text-muted-foreground">
        MCP resources the agent may read while it works. What it reads is untrusted data.
      </p>
      {grants.length > 0 ? (
        <ul aria-label="Resources" className="flex min-w-0 flex-col gap-2">
          {grants.map((grant, i) => (
            <li
              key={`${grant.connection} ${addressOf(grant)}`}
              className="flex min-w-0 flex-col gap-1.5 rounded-lg border p-3"
            >
              <div className="flex min-w-0 items-start gap-2">
                <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="font-mono text-caption break-all">{addressOf(grant)}</span>
                  <span className="text-caption break-words text-foreground-secondary">
                    <span className="font-mono">{grant.connection}</span>
                    {grant.uri_template ? " · URI template" : ""}
                  </span>
                </div>
                {locked ? null : (
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    aria-label={`Remove ${addressOf(grant)}`}
                    onClick={() => set(grants.filter((_, j) => j !== i))}
                  >
                    <XIcon aria-hidden="true" />
                  </Button>
                )}
              </div>
              <Input
                aria-label={`What ${addressOf(grant)} holds`}
                placeholder="What it holds (optional)"
                value={grant.description ?? ""}
                maxLength={DESCRIPTION_MAX}
                readOnly={locked}
                onChange={(e) =>
                  set(
                    grants.map((g, j) =>
                      j === i ? { ...g, description: e.target.value || undefined } : g,
                    ),
                  )
                }
              />
            </li>
          ))}
        </ul>
      ) : null}
      {adding && !locked && workspaceId ? (
        <Picker
          workspaceId={workspaceId}
          baseUrl={baseUrl}
          taken={grants}
          onAdd={(grant) => {
            set([...grants, grant]);
            setAdding(false);
          }}
          onCancel={() => setAdding(false)}
        />
      ) : !locked && !full ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          className="self-start"
          onClick={() => setAdding(true)}
        >
          <PlusIcon aria-hidden="true" data-icon="inline-start" />
          Add resource
        </Button>
      ) : null}
      {full ? (
        <p className="text-caption text-muted-foreground">
          A step reads at most {MAX_RESOURCES} resources.
        </p>
      ) : null}
      {rawErrors?.length ? (
        <p id={errorId(fieldPathId.$id)} role="alert" className="text-caption text-status-failed">
          {rawErrors[0]}
        </p>
      ) : null}
    </fieldset>
  );
}
