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
  /** "Edit patient details", in place of this dialog. */
  onEditPatient: () => void;
}

/** The same words as the backend (app/api/report_review.py). */
const NO_PATIENT = "Add the patient's name and ID before approving.";

/** The server refuses it too; this only saves the clinician from typing a name first. */
function MissingPatient({ onClose, onEditPatient }: Pick<Props, "onClose" | "onEditPatient">) {
  return (
    <div className="grid gap-4">
      <Alert tone="error">
        <AlertDescription className="text-text">{NO_PATIENT}</AlertDescription>
      </Alert>
      <DialogFooter className="mt-1">
        <DialogClose asChild>
          <Button variant="soft" size="xl" onClick={onClose}>
            Cancel
          </Button>
        </DialogClose>
        <Button size="xl" onClick={onEditPatient}>Edit patient details</Button>
      </DialogFooter>
    </div>
  );
}

function ApproveForm({ client, id, review, contradicted, onClose, onApproved, onEditPatient }: Props) {
  const [name, setName] = useState(review.suggested_name ?? "");
  const [nameProblem, setNameProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [noPatient, setNoPatient] = useState(review.needs_patient_details);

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
      if (error instanceof ApiError && error.message === NO_PATIENT) setNoPatient(true); // removed in another window
      else if (wrongName) setNameProblem(wrongName);
      else setProblem(`The report was not approved. ${problemText(error)}`);
      setSaving(false);
      return;
    }
    onApproved();
  }

  if (noPatient) return <MissingPatient onClose={onClose} onEditPatient={onEditPatient} />;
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
          <Button variant="soft" size="xl" disabled={saving} onClick={onClose}>
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" size="xl" loading={saving}>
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
