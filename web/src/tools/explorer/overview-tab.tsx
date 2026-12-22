import { CheckIcon, MinusIcon } from "lucide-react";
import type { ReactNode } from "react";

import type { ExplorerSessionInfo } from "./api";
import { Label, MarkdownBox, Panel } from "./parts";

const CAPABILITIES = [
  ["tools", "Tools"],
  ["resources", "Resources"],
  ["prompts", "Prompts"],
  ["logging", "Logging"],
  ["completions", "Completions"],
] as const;

function Fact({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-caption font-medium text-muted-foreground">{term}</dt>
      <dd className="text-meta break-words text-foreground">{children}</dd>
    </div>
  );
}

/** What the server said about itself when the session started. All of it is text. */
export function OverviewTab({
  info,
  stream,
}: {
  info: ExplorerSessionInfo;
  /** As it is now; `null` until the API said. */
  stream: boolean | null;
}) {
  return (
    <Panel title="Server">
      {/* Facts beside the instructions on a wide screen, above them on a narrow one. */}
      <div className="grid items-start gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-4">
          <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-1">
            <Fact term="Name">{info.title ?? info.name ?? "—"}</Fact>
            <Fact term="Version">{info.version ?? "—"}</Fact>
            <Fact term="Protocol version">
              <span className="font-mono">{info.protocol_version}</span>
            </Fact>
            <Fact term="Notification stream">
              {(stream ?? info.notification_stream)
                ? "Open"
                : info.notification_stream
                  ? "Lost"
                  : "Not offered"}
            </Fact>
          </dl>
          <div className="flex flex-col gap-2">
            <Label>Capabilities</Label>
            <ul aria-label="Capabilities" className="flex flex-wrap gap-x-6 gap-y-2 lg:flex-col">
              {CAPABILITIES.map(([key, name]) => {
                const offered = info.capabilities[key];
                const Icon = offered ? CheckIcon : MinusIcon;
                return (
                  <li key={key} className="flex items-center gap-1.5 text-meta text-foreground">
                    <Icon aria-hidden="true" className="size-4 text-foreground-secondary" />
                    {name}
                    <span className="text-foreground-secondary">
                      {offered ? "offered" : "not offered"}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        </div>
        <div className="flex min-w-0 flex-col gap-2">
          <Label>Instructions</Label>
          {info.instructions ? (
            <MarkdownBox text={info.instructions} />
          ) : (
            <p className="text-meta text-foreground-secondary">The server gave none.</p>
          )}
        </div>
      </div>
    </Panel>
  );
}
