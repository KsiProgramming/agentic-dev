"use client";

import { BanIcon } from "lucide-react";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";

import { useCancelDefinition, type Definition } from "./api";

/** Cancel a live draft, confirmed. */
export function CancelDefinitionButton({
  workspaceId,
  draft,
  baseUrl,
}: {
  workspaceId: string;
  draft: Definition;
  baseUrl?: string;
}) {
  const cancel = useCancelDefinition(workspaceId, draft.id, baseUrl);
  const sent = draft.cancel_requested || cancel.isSuccess;
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button type="button" variant="outline" size="sm" disabled={cancel.isPending || sent}>
          <BanIcon aria-hidden="true" data-icon="inline-start" />
          {sent ? "Cancelling…" : "Cancel draft"}
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Cancel this draft?</AlertDialogTitle>
          <AlertDialogDescription>
            The agent stops within a few seconds. What it cost so far stays on the draft.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep drafting</AlertDialogCancel>
          <AlertDialogAction variant="destructive" onClick={() => cancel.mutate()}>
            Cancel draft
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
