"use client";

import { LoaderCircleIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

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

/**
 * Publishing is one way (there is no unpublish), so it asks first. It stays open until the server
 * has answered; `already_published` (someone else did it) calls `onAlreadyPublished`.
 */
export function PublishDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  pending,
  publish,
  onAlreadyPublished,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description: ReactNode;
  confirmLabel: string;
  pending: boolean;
  /** Publishes and reports success; a refusal is thrown. */
  publish: () => Promise<void>;
  onAlreadyPublished: () => void;
  children?: ReactNode;
}) {
  const [error, setError] = useState<string | null>(null);

  async function onConfirm() {
    setError(null);
    try {
      await publish();
      onOpenChange(false);
    } catch (err) {
      const code = err instanceof Error && "code" in err ? (err as { code: unknown }).code : null;
      if (code === "already_published") {
        onAlreadyPublished();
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
        if (pending) return;
        setError(null);
        onOpenChange(next);
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        {error ? (
          <Alert variant="destructive" role="alert">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={pending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={pending}
            onClick={(event) => {
              event.preventDefault();
              void onConfirm();
            }}
          >
            {pending ? (
              <LoaderCircleIcon
                aria-hidden="true"
                data-icon="inline-start"
                className="animate-spin"
              />
            ) : null}
            {confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
