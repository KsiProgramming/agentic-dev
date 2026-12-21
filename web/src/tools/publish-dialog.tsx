"use client";

import { useQueryClient } from "@tanstack/react-query";
import { LoaderCircleIcon, TriangleAlertIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Alert, AlertDescription } from "@/components/ui/alert";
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

import { toolVersionsKey, usePublishTool, type ToolVersion } from "./api";

/**
 * Publishing is one way: a published version can be pinned by workflows and there is no
 * unpublish, so it asks first. It warns, without blocking, when this version was not tested in
 * this session.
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
  const [error, setError] = useState<string | null>(null);

  async function onConfirm() {
    setError(null);
    try {
      const published = await publish.mutateAsync(version);
      toast.success(`Published version ${version} of custom.${toolId}`);
      onOpenChange(false);
      onPublished(published);
    } catch (err) {
      const code = err instanceof Error && "code" in err ? (err as { code: unknown }).code : null;
      if (code === "already_published") {
        // Someone else published it meanwhile: show the page as it now is.
        void queryClient.invalidateQueries({ queryKey: toolVersionsKey(workspaceId, toolId) });
        setError("This version is already published.");
      } else {
        setError(err instanceof Error ? err.message : "Could not publish the version.");
      }
    }
  }

  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (publish.isPending) return;
        setError(null);
        onOpenChange(next);
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Publish v{version} of custom.{toolId}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            Workflows can pin a published version, and there is no unpublish. To change it later,
            save a new version and publish that.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {!tested ? (
          <Alert variant="waiting" role="status" data-testid="untested-warning">
            <TriangleAlertIcon aria-hidden="true" />
            <AlertDescription>
              Version {version} has not been tested in this session. Run a test first if you can.
            </AlertDescription>
          </Alert>
        ) : null}
        {error ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={publish.isPending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={publish.isPending}
            onClick={(event) => {
              // Stay open until the server has answered.
              event.preventDefault();
              void onConfirm();
            }}
          >
            {publish.isPending ? (
              <LoaderCircleIcon
                aria-hidden="true"
                data-icon="inline-start"
                className="animate-spin"
              />
            ) : null}
            Publish v{version}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
