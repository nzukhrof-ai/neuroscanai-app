"use client";

import { useState, type FormEvent } from "react";

import { Field } from "@/components/auth/field";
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
import { scansApi, type ReportReview } from "@/lib/api/scans";

interface Props {
  client: ApiClient;
  id: string;
  review: ReportReview;
  /** "1 sentence in this report is contradicted by the tumor outline", or null. */
  contradicted: string | null;
  onClose: () => void;
  onApproved: () => void;
}

function ApproveForm({ client, id, review, contradicted, onClose, onApproved }: Props) {
  const [name, setName] = useState(review.suggested_name ?? "");
  const [nameProblem, setNameProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function approve(event: FormEvent) {
    event.preventDefault();
    if (saving) return;
    if (!name.trim()) {
      setNameProblem("Enter your name.");
      return;
    }
    setSaving(true);
    setProblem(null);
    setNameProblem(null);
    try {
      await scansApi(client).approveReport(id, name, review.version);
    } catch (error) {
      const wrongName = error instanceof ApiError ? error.fieldErrors.name : undefined;
      if (wrongName) setNameProblem(wrongName);
      else setProblem(`The report was not approved. ${problemText(error)}`);
      setSaving(false);
      return;
    }
    onApproved();
  }

  return (
    <form onSubmit={(event) => void approve(event)} noValidate className="grid gap-4">
      {contradicted ? (
        <Alert tone="warning">
          <AlertDescription className="text-text">{contradicted}.</AlertDescription>
        </Alert>
      ) : null}
      {problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{problem}</AlertDescription>
        </Alert>
      ) : null}
      <Field
        label="Your name"
        name="name"
        autoComplete="name"
        maxLength={120}
        value={name}
        error={nameProblem}
        hint="Shown on the report and its PDF."
        disabled={saving}
        onChange={(event) => setName(event.target.value)}
      />
      <DialogFooter className="mt-1">
        <DialogClose asChild>
          <Button variant="secondary" disabled={saving} onClick={onClose}>
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" loading={saving}>
          Approve
        </Button>
      </DialogFooter>
    </form>
  );
}

/** "Approve report": the clinician stands behind the text as it is shown now (D213). */
export function ApproveDialog({ open, ...props }: Props & { open: boolean }) {
  return (
    <Dialog open={open} onOpenChange={(next) => (next ? undefined : props.onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Approve report</DialogTitle>
          <DialogDescription>
            You approve the report as it is shown now. A later change of a sentence or of the patient details removes
            the approval.
          </DialogDescription>
        </DialogHeader>
        <ApproveForm {...props} />
      </DialogContent>
    </Dialog>
  );
}
