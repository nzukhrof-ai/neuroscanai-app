"use client";

import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { ApiClient } from "@/lib/api/client";
import { ApiError, problemText } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";

/** "Delete this scan?" Always asks first: there is no undo. */
export function DeleteScanDialog({
  client,
  scan,
  onClose,
  onDeleted,
}: {
  client: ApiClient;
  /** The scan to ask about, in the words of the list ("16 Dec 2026, 11:05"); null: closed. */
  scan: { id: string; when: string } | null;
  onClose: () => void;
  onDeleted: (id: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function confirm(id: string) {
    setBusy(true);
    setProblem(null);
    try {
      await scansApi(client).remove(id);
    } catch (error) {
      // Already gone, for example deleted in another tab: that is what was asked for.
      if (!(error instanceof ApiError && error.status === 404)) {
        setProblem(`The scan was not deleted. ${problemText(error)}`);
        setBusy(false);
        return;
      }
    }
    setBusy(false);
    onDeleted(id);
  }

  return (
    <Dialog
      open={scan !== null}
      onOpenChange={(open) => {
        if (open || busy) return;
        setProblem(null);
        onClose();
      }}
    >
      {scan ? (
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete this scan?</DialogTitle>
            <DialogDescription>
              The scan uploaded on {scan.when}, its result, its report and its patient details are deleted
              permanently. This cannot be undone.
            </DialogDescription>
          </DialogHeader>
          {problem ? (
            <Alert tone="error">
              <AlertDescription className="text-text">{problem}</AlertDescription>
            </Alert>
          ) : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="secondary" disabled={busy}>
                Cancel
              </Button>
            </DialogClose>
            <Button variant="danger" loading={busy} onClick={() => void confirm(scan.id)}>
              Delete scan
            </Button>
          </DialogFooter>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
