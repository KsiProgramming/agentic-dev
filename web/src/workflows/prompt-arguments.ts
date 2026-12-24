import { useQueries } from "@tanstack/react-query";

import { apiBaseUrl, createApiClient } from "@/api/client";
import { promptVersionsKey } from "@/prompts/api";
import { allSpecNodes, type WorkflowSpec } from "@/runs/graph/spec-graph";

/** The arguments each step's pinned team prompt version declares, by node id (15.9). Nothing for
 * a step whose version did not load. Shares `usePromptVersions`' cache. */
export function usePromptArguments(
  workspaceId: string,
  spec: WorkflowSpec,
): Record<string, string[]> {
  const uses = allSpecNodes(spec).flatMap((node) => {
    const ref = node.type === "agent" ? node.instructions_from : undefined;
    return ref ? [{ nodeId: node.id, ref }] : [];
  });
  return useQueries({
    queries: uses.map(({ ref }) => ({
      queryKey: promptVersionsKey(workspaceId, ref.prompt),
      queryFn: async () => {
        const { data } = await createApiClient(apiBaseUrl()).GET("/prompts/{prompt_id}/versions", {
          params: { path: { prompt_id: ref.prompt }, query: { workspace_id: workspaceId } },
        });
        if (!data) throw new Error("Could not load the prompt");
        return data.items;
      },
    })),
    combine: (results) =>
      Object.fromEntries(
        uses.map(({ nodeId, ref }, i) => {
          const version = results[i].data?.find((v) => v.version === ref.version);
          return [nodeId, version?.arguments.map((a) => a.name) ?? []];
        }),
      ),
  });
}
