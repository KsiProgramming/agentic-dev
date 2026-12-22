"use client";

import { useQueryClient } from "@tanstack/react-query";
import { TriangleAlertIcon } from "lucide-react";
import { toast } from "sonner";

import { PublishDialog as SharedPublishDialog } from "@/components/publish-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";

import { toolVersionsKey, usePublishTool, type ToolVersion } from "./api";

/**
 * Publishing a tool version: a published version can be pinned by workflows. It warns, without
 * blocking, when this version was not tested in this session.
 */
export function PublishDialog({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  toolId,
  version,
  tested,
  onPublished,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  toolId: string;
  version: number;
  tested: boolean;
  onPublished: (version: ToolVersion) => void;
}) {
  const publish = usePublishTool(workspaceId, toolId, baseUrl);
  const queryClient = useQueryClient();

  return (
    <SharedPublishDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Publish v${version} of custom.${toolId}?`}
      description="Workflows can pin a published version, and there is no unpublish. To change it later, save a new version and publish that."
      confirmLabel={`Publish v${version}`}
      pending={publish.isPending}
      publish={async () => {
        const published = await publish.mutateAsync(version);
        toast.success(`Published version ${version} of custom.${toolId}`);
        onPublished(published);
      }}
      onAlreadyPublished={() =>
        // Someone else published it meanwhile: show the page as it now is.
        void queryClient.invalidateQueries({ queryKey: toolVersionsKey(workspaceId, toolId) })
      }
    >
      {!tested ? (
        <Alert variant="waiting" role="status" data-testid="untested-warning">
          <TriangleAlertIcon aria-hidden="true" />
          <AlertDescription>
            Version {version} has not been tested in this session. Run a test first if you can.
          </AlertDescription>
        </Alert>
      ) : null}
    </SharedPublishDialog>
  );
}
