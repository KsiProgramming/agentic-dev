"use client";

import { toast } from "sonner";

import { PublishDialog } from "@/components/publish-dialog";

import { usePublishPrompt } from "./api";

/** "Publish vN of a team prompt": one way, so it asks first. */
export function PublishPromptDialog({
  open,
  onOpenChange,
  workspaceId,
  baseUrl,
  promptId,
  version,
  onPublished,
  onAlreadyPublished,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  workspaceId: string;
  baseUrl?: string;
  promptId: string;
  version: number;
  onPublished?: () => void;
  onAlreadyPublished: () => void;
}) {
  const publish = usePublishPrompt(workspaceId, baseUrl);
  return (
    <PublishDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Publish v${version} of ${promptId}?`}
      description="Workflows can use a published version, and there is no unpublish. Publishing changes no workflow: each one stays on the version it pins."
      confirmLabel={`Publish v${version}`}
      pending={publish.isPending}
      publish={async () => {
        await publish.mutateAsync({ promptId, version });
        toast.success(`Published version ${version} of ${promptId}`);
        onPublished?.();
      }}
      onAlreadyPublished={onAlreadyPublished}
    />
  );
}
