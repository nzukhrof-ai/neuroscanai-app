"use client";

import { useEffect, useState, type FormEvent } from "react";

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
import { DETAILS_UNREADABLE, scansApi } from "@/lib/api/scans";
import { detailsFrom, EMPTY_FORM, formFrom, problemsIn, type PatientForm, type PatientProblems } from "@/lib/patient/form";

import { PatientFields } from "./patient-fields";

interface Props {
  client: ApiClient;
  scanId: string;
  onClose: () => void;
  onSaved: () => void;
}

/** Loaded each time it opens, so the server records each view (D209). */
function EditForm({ client, scanId, onClose, onSaved }: Props) {
  const [form, setForm] = useState<PatientForm | null>(null);
  const [problems, setProblems] = useState<PatientProblems>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const leaving = new AbortController();
    scansApi(client)
      .patientDetails(scanId, leaving.signal)
      .then(
        (details) => {
          if (!leaving.signal.aborted) setForm(formFrom(details));
        },
        (error: unknown) => {
          if (leaving.signal.aborted) return;
          setProblem(problemText(error));
          // Damaged for good: only typing them again helps. After any other failure an empty form
          // could overwrite what is stored.
          if (error instanceof ApiError && error.message === DETAILS_UNREADABLE) setForm(EMPTY_FORM);
        },
      );
    return () => leaving.abort();
  }, [client, scanId, attempt]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form || saving) return;
    const wrong = problemsIn(form);
    setProblems(wrong);
    if (Object.keys(wrong).length > 0) return;
    setSaving(true);
    setProblem(null);
    try {
      await scansApi(client).savePatientDetails(scanId, detailsFrom(form));
    } catch (error) {
      setProblem(`The patient details were not saved. ${problemText(error)}`);
      if (error instanceof ApiError) setProblems(error.fieldErrors);
      setSaving(false);
      return;
    }
    onSaved();
  }

  return (
    <form method="post" onSubmit={(event) => void save(event)} noValidate className="grid gap-4">
      {problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{problem}</AlertDescription>
        </Alert>
      ) : null}
      {form ? (
        <PatientFields
          form={form}
          problems={problems}
          disabled={saving}
          onChange={(field, value) => {
            setForm({ ...form, [field]: value });
            setProblems({ ...problems, [field]: undefined });
          }}
        />
      ) : problem ? null : (
        <p role="status" className="text-13 text-muted">
          Loading the patient details
        </p>
      )}
      <DialogFooter className="mt-1">
        <DialogClose asChild>
          <Button variant="soft" size="xl" disabled={saving} onClick={onClose}>
            Cancel
          </Button>
        </DialogClose>
        {form ? (
          <Button type="submit" size="xl" loading={saving}>
            Save
          </Button>
        ) : problem ? (
          <Button
            size="xl"
            onClick={() => {
              setProblem(null);
              setAttempt((n) => n + 1);
            }}
          >
            Try again
          </Button>
        ) : null}
      </DialogFooter>
    </form>
  );
}

/** "Edit patient details" on the report page. The report itself is not written again. */
export function EditPatientDialog({ open, ...props }: Props & { open: boolean }) {
  return (
    <Dialog open={open} onOpenChange={(next) => (next ? undefined : props.onClose())}>
      <DialogContent className="max-h-[90dvh] max-w-xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Edit patient details</DialogTitle>
          <DialogDescription>
            Shown at the top of the report and its PDF. An empty field is shown as not provided. A report can be approved only
            with the patient&apos;s name and ID.
          </DialogDescription>
        </DialogHeader>
        <EditForm {...props} />
      </DialogContent>
    </Dialog>
  );
}
