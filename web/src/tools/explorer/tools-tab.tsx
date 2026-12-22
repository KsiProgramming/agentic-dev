"use client";

import { useMutation } from "@tanstack/react-query";
import { WrenchIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useMemo, useState } from "react";

import { failure } from "@/api/errors";
import { JsonView } from "@/components/json-view";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { parseSchema } from "@/forms/schema-form/schema";

import { DefinitionSheet, suggestToolId } from "../definition-form";
import { ArgumentsForm, JsonArguments, ResultView } from "../test-panel";
import { callTool, listTools, type ExplorerTool, type SessionRef } from "./api";
import {
  Ended,
  Label,
  ListStates,
  MasterDetail,
  Panel,
  PlainText,
  Row,
  Rows,
  useList,
} from "./parts";
import type { ExplorerSession } from "./use-explorer-session";

export const readOnly = (tool: ExplorerTool) => tool.annotations?.readOnlyHint === true;

/** The server's tools: what each takes, a call that really runs it, and "Make a team tool". */
export function ToolsTab({
  session,
  connectionUrl,
  active,
}: {
  session: ExplorerSession;
  connectionUrl: string;
  active: boolean;
}) {
  const list = useList(session, "tools", "tools", listTools, active);
  const [name, setName] = useState<string | null>(null);
  const open = session.state.phase === "open" ? session.state : null;
  if (!open && !list.data) return <Ended onReconnect={session.reconnect} />;

  return (
    <ListStates list={list} what="tools" icon={WrenchIcon}>
      {(items) => {
        const chosen = items.find((t) => t.name === name) ?? items[0]!;
        return (
          <MasterDetail
            chosen={name}
            list={
              <Rows label="Tools">
                {items.map((tool) => (
                  <Row
                    key={tool.name}
                    chosen={tool.name === chosen.name}
                    onChoose={() => setName(tool.name)}
                  >
                    <span className="truncate font-mono font-medium text-foreground">
                      {tool.name}
                    </span>
                    {tool.description ? (
                      <span className="line-clamp-2 text-caption text-foreground-secondary">
                        {tool.description}
                      </span>
                    ) : null}
                  </Row>
                ))}
              </Rows>
            }
            detail={
              <ToolDetail
                key={chosen.name}
                tool={chosen}
                session={session}
                connectionUrl={connectionUrl}
              />
            }
          />
        );
      }}
    </ListStates>
  );
}

function ToolDetail({
  tool,
  session,
  connectionUrl,
}: {
  tool: ExplorerTool;
  session: ExplorerSession;
  connectionUrl: string;
}) {
  const router = useRouter();
  const [making, setMaking] = useState(false);
  const open = session.state.phase === "open" ? session.state : null;
  const ref: SessionRef | null = open?.ref ?? null;
  return (
    <>
      <Panel
        title={<span className="font-mono">{tool.name}</span>}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline">
              {readOnly(tool) ? "Read-only" : "Not said to be read-only"}
            </Badge>
            {ref ? (
              <Button type="button" variant="outline" onClick={() => setMaking(true)}>
                Make a team tool
              </Button>
            ) : null}
          </div>
        }
      >
        {tool.description ? (
          <p className="max-w-prose text-body whitespace-pre-wrap">{tool.description}</p>
        ) : (
          <p className="text-meta text-foreground-secondary">The server gives no description.</p>
        )}
        <div className="flex flex-col gap-2">
          <Label>Input schema</Label>
          <JsonView value={tool.input_schema} openDepth={2} />
        </div>
        {tool.output_schema ? (
          <div className="flex flex-col gap-2">
            <Label>Output schema</Label>
            <JsonView value={tool.output_schema} openDepth={2} />
          </div>
        ) : null}
        {tool.annotations ? (
          <div className="flex flex-col gap-2">
            <Label>Annotations</Label>
            <PlainText mono text={JSON.stringify(tool.annotations, null, 2)} />
          </div>
        ) : null}
      </Panel>
      <Panel title="Try it">
        {ref ? (
          <TryTool tool={tool} sessionRef={ref} session={session} connectionUrl={connectionUrl} />
        ) : (
          <Ended onReconnect={session.reconnect} />
        )}
      </Panel>
      {ref ? (
        <DefinitionSheet
          open={making}
          onOpenChange={setMaking}
          title="Make a team tool"
          description="It starts as a draft: test it, then publish it."
          mode={{
            kind: "new",
            prefill: {
              id: suggestToolId(tool.name),
              connectionId: ref.connectionId,
              remoteTool: tool.name,
              description: tool.description ?? "",
            },
          }}
          workspaceId={ref.workspaceId}
          baseUrl={ref.baseUrl}
          onSaved={(version) => {
            setMaking(false);
            router.push(`/tools/${encodeURIComponent(version.tool_id)}`);
          }}
        />
      ) : null}
    </>
  );
}

function TryTool({
  tool,
  sessionRef,
  session,
  connectionUrl,
}: {
  tool: ExplorerTool;
  sessionRef: SessionRef;
  session: ExplorerSession;
  connectionUrl: string;
}) {
  const [pending, setPending] = useState<Record<string, unknown> | null>(null);
  const parsed = useMemo(() => parseSchema(tool.input_schema), [tool.input_schema]);
  const call = useMutation({
    mutationFn: ({ args, confirm }: { args: Record<string, unknown>; confirm: boolean }) =>
      callTool(sessionRef, tool.name, args, confirm),
    onError: session.failed,
  });

  function request(args: Record<string, unknown>) {
    if (readOnly(tool)) call.mutate({ args, confirm: false });
    else setPending(args);
  }

  return (
    <>
      {"fields" in parsed ? (
        <ArgumentsForm
          fields={parsed.fields}
          busy={call.isPending}
          onRun={request}
          runLabel="Run"
        />
      ) : (
        <JsonArguments reason={parsed.error} busy={call.isPending} onRun={request} runLabel="Run" />
      )}
      {call.isError ? (
        <Alert variant="destructive" role="alert">
          <AlertDescription>{failure(call.error)}</AlertDescription>
        </Alert>
      ) : null}
      {call.data ? <ResultView result={call.data} /> : null}
      <AlertDialog open={pending !== null} onOpenChange={(o) => (o ? null : setPending(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>This calls the server for real</AlertDialogTitle>
            <AlertDialogDescription>
              The server does not say {tool.name} is read-only. Running it may change something at{" "}
              {connectionUrl}.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                const args = pending;
                setPending(null);
                if (args) call.mutate({ args, confirm: true });
              }}
            >
              Run tool
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
