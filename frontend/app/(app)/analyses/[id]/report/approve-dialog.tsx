"use client";

import { useState } from "react";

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

function ApproveForm({
  client,
  id,
  review,
  contradicted,
  onClose,
  onApproved,
  onEditPatient,
  warnings,
  setWarnings,
  onGoBack,
}: Props & { warnings: string[]; setWarnings: (warnings: string[]) => void; onGoBack: () => void }) {
  const [name, setName] = useState(review.suggested_name ?? "");
  const [nameProblem, setNameProblem] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [noPatient, setNoPatient] = useState(review.needs_patient_details);

  async function approve(confirm: boolean) {
    if (saving) return;
    if (!name.trim()) {
      setNameProblem("Enter your name.");
      return;
    }
    setSaving(true);
    setProblem(null);
    setNameProblem(null);
    try {
      const answer = await scansApi(client).approveReport(id, name, review.version, confirm);
      if (!answer.approved) {
        setWarnings(answer.warnings);
        setSaving(false);
        return;
      }
    } catch (error) {
      const wrongName = error instanceof ApiError ? error.fieldErrors.name : undefined;
      if (error instanceof ApiError && error.message === NO_PATIENT) setNoPatient(true); // removed in another window
      else if (wrongName) setNameProblem(wrongName);
      else setProblem(`The report was not approved. ${problemText(error)}`);
      if (wrongName) setWarnings([]);
      setSaving(false);
      return;
    }
    onApproved();
  }

  if (noPatient) return <MissingPatient onClose={onClose} onEditPatient={onEditPatient} />;
  if (warnings.length > 0) {
    return (
      <div className="grid gap-4">
        <Alert tone="warning">
          <AlertDescription className="grid gap-1 text-text">
            {warnings.map((warning, index) => (
              <p key={warning}>
                {warning}
                {index === warnings.length - 1 ? " Approve anyway?" : null}
              </p>
            ))}
          </AlertDescription>
        </Alert>
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{problem}</AlertDescription>
          </Alert>
        ) : null}
        <DialogFooter className="mt-1">
          <Button variant="soft" size="xl" loading={saving} onClick={() => void approve(true)}>
            Approve anyway
          </Button>
          {/* The careful choice has the focus and is the primary one. */}
          <Button size="xl" autoFocus disabled={saving} onClick={onGoBack}>
            Go back
          </Button>
        </DialogFooter>
      </div>
    );
  }
  return (
    <form method="post"
      onSubmit={(event) => {
        event.preventDefault();
        void approve(false);
      }}
      noValidate
      className="grid gap-4"
    >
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
  const [warnings, setWarnings] = useState<string[]>([]);

  /** "Go back", Escape and the X are the same answer. Recorded for the trail; nothing waits for it. */
  function goBack() {
    setWarnings([]);
    props.onClose();
    void scansApi(props.client)
      .wentBack(props.id, props.review.version)
      .catch(() => undefined);
  }

  function close() {
    if (warnings.length > 0) goBack();
    else props.onClose();
  }

  return (
    <Dialog open={open} onOpenChange={(next) => (next ? undefined : close())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Approve report</DialogTitle>
          <DialogDescription>
            You approve the report as it is shown now. A later change of a sentence or of the patient details removes
            the approval.
          </DialogDescription>
        </DialogHeader>
        <ApproveForm {...props} warnings={warnings} setWarnings={setWarnings} onGoBack={goBack} />
      </DialogContent>
    </Dialog>
  );
}
