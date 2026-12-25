"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { LeaveWarning } from "@/components/leave-warning";
import { PatientFields } from "@/components/patient/patient-fields";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Panel } from "@/components/ui/panel";
import { Progress } from "@/components/ui/progress";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ApiError, problemText } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";
import { detailsFrom, FIELD_LABELS, isEmpty } from "@/lib/patient/form";
import { usePatientForm } from "@/lib/patient/use-patient-form";
import { useSession } from "@/lib/session/session-provider";
import { formatBytes } from "@/lib/upload/formats";
import type { Selection } from "@/lib/upload/selection";
import { useUpload } from "@/lib/upload/use-upload";
import type { Zipper } from "@/lib/upload/zip-in-background";

import { Chosen, DropZone } from "./drop-zone";
import { StudyUpload } from "./study-upload";

type Mode = "image" | "study";

const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: "image", label: "2D image", hint: "One image: PNG or JPEG." },
  {
    value: "study",
    label: "3D study (T1C + T2)",
    hint: "The T1C and the T2 of one examination: DICOM series or NIfTI.",
  },
];

/** What the 2D and the 3D upload share with the page around them. */
export interface UploadParts {
  /** The patient details form, shown above the upload button. */
  details: ReactNode;
  /** Whether the form can be sent; if not, it says why. */
  canSend: () => boolean;
  onBusy: (busy: boolean) => void;
  /** The file that says who the patient is, or null. */
  onFile: (selection: Selection | null) => void;
  /** The server accepted everything. */
  onUploaded: (scanId: string) => void;
}

/** After the upload: the patient details are sent on their own, never with the file (D207). */
type After =
  | { step: "nothing" }
  | { step: "saving"; scanId: string }
  | { step: "failed"; scanId: string; problem: string }
  | { step: "opening" };

export function UploadForm({ zipper }: { zipper?: Zipper }) {
  const { client } = useSession();
  const router = useRouter();
  const [mode, setMode] = useState<Mode>("image");
  const [busy, setBusy] = useState(false);
  const [after, setAfter] = useState<After>({ step: "nothing" });
  const patient = usePatientForm();
  const { form, fileChanged, check, showProblems } = patient;

  // A file dropped beside a drop zone would make the browser open it and leave the page.
  useEffect(() => {
    const ignore = (event: Event) => event.preventDefault();
    window.addEventListener("dragover", ignore);
    window.addEventListener("drop", ignore);
    return () => {
      window.removeEventListener("dragover", ignore);
      window.removeEventListener("drop", ignore);
    };
  }, []);

  const left = useRef(false);
  useEffect(() => {
    left.current = false;
    return () => void (left.current = true);
  }, []);

  // The scan's own page shows it waiting, being analysed, and then its result.
  const open = useCallback(
    (scanId: string) => {
      setAfter({ step: "opening" });
      router.push(`/analyses/${scanId}`);
    },
    [router],
  );

  const save = useCallback(
    async (scanId: string) => {
      if (isEmpty(form)) return open(scanId);
      setAfter({ step: "saving", scanId });
      try {
        await scansApi(client).savePatientDetails(scanId, detailsFrom(form));
      } catch (error) {
        if (left.current) return;
        if (error instanceof ApiError) showProblems(error.fieldErrors);
        setAfter({ step: "failed", scanId, problem: problemText(error) });
        return;
      }
      if (!left.current) open(scanId);
    },
    [client, form, open, showProblems],
  );
  const onUploaded = useCallback((scanId: string) => void save(scanId), [save]);

  const filledIn = patient.fromFile.map((field) => FIELD_LABELS[field]).join(", ");
  const locked = busy || after.step === "saving" || after.step === "opening";
  const parts: UploadParts = {
    canSend: check,
    onBusy: setBusy,
    onFile: fileChanged,
    onUploaded,
    details: (
      <Panel title="Patient details (optional)">
        <div className="grid gap-3 p-4">
          <p className="text-13 text-muted">
            For the top of the report. Stored encrypted, apart from the scan, and shown only to you. The AI never gets
            them.
          </p>
          <div role="status" className="grid gap-3 empty:hidden">
            {filledIn ? (
              <Alert tone="info">
                <AlertDescription className="text-text">
                  Filled in from the DICOM file: {filledIn}. Check them before you upload.
                </AlertDescription>
              </Alert>
            ) : null}
            {patient.checkAgain ? (
              <Alert tone="warning">
                <AlertDescription className="text-text">
                  You changed the scan. Check that these patient details belong to it.
                </AlertDescription>
              </Alert>
            ) : null}
          </div>
          <PatientFields form={form} problems={patient.problems} disabled={locked} onChange={patient.change} />
        </div>
      </Panel>
    ),
  };

  return (
    <div className="grid max-w-160 gap-4">
      <div>
        <h1 className="text-xl font-semibold text-text">New analysis</h1>
        <p className="mt-2 text-sm text-muted">Upload one brain MRI image, or the T1C and T2 of one 3D examination.</p>
      </div>

      {/* Switching is blocked during an upload: it would stop it. */}
      <RadioGroup
        aria-label="What to upload"
        value={mode}
        onValueChange={(value) => {
          setMode(value as Mode);
          fileChanged(null);
        }}
        disabled={busy || after.step !== "nothing"}
        className="gap-3 sm:grid-cols-2"
      >
        {MODES.map((option) => (
          <div key={option.value} className="flex gap-2 rounded-md border border-border bg-surface p-3">
            <RadioGroupItem value={option.value} id={`mode-${option.value}`} className="mt-0.5" />
            <div>
              <Label htmlFor={`mode-${option.value}`} className="text-sm font-medium text-text">
                {option.label}
              </Label>
              <p className="mt-0.5 text-13 text-muted">{option.hint}</p>
            </div>
          </div>
        ))}
      </RadioGroup>

      {mode === "image" ? <ImageUpload {...parts} /> : <StudyUpload zipper={zipper} {...parts} />}

      {after.step === "saving" || after.step === "opening" ? (
        <p role="status" className="text-13 text-text">
          {after.step === "saving" ? "Scan uploaded. Saving the patient details." : "Scan uploaded. Opening its page."}
        </p>
      ) : null}

      {after.step === "failed" ? (
        <>
          <Alert tone="error">
            <AlertDescription className="text-text">
              The scan was uploaded, but the patient details were not saved. {after.problem}
            </AlertDescription>
          </Alert>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => (check() ? void save(after.scanId) : undefined)}>Try again</Button>
            <Button variant="secondary" onClick={() => open(after.scanId)}>
              Continue without
            </Button>
          </div>
        </>
      ) : null}

      {after.step === "saving" || after.step === "failed" ? (
        <LeaveWarning
          title="Leave without the patient details?"
          description="The scan was uploaded, but the patient details are not saved yet. You can also add them later, on the report page."
          stay="Stay on this page"
          leave="Leave"
        />
      ) : null}
    </div>
  );
}

/** One 2D image, PNG or JPEG (D192). DICOM and NIfTI are pointed to the 3D study (D171). */
function ImageUpload({ details, canSend, onBusy, onFile, onUploaded }: UploadParts) {
  const { client } = useSession();
  const { state, choose, send, cancel, clear } = useUpload(client);

  const busy = state.step === "sending" || state.step === "finishing";
  const choosing = state.step === "empty" || state.step === "checking";
  useEffect(() => onBusy(busy), [busy, onBusy]);

  // An image has no patient tags, but typed details must be checked when it is exchanged.
  const selection = "selection" in state ? state.selection : null;
  const uploaded = state.step === "done";
  useEffect(() => (uploaded ? undefined : onFile(selection)), [uploaded, selection, onFile]);

  const scanId = state.step === "done" ? state.scanId : null;
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!scanId || opened.current === scanId) return; // once, also if the page renders again
    opened.current = scanId;
    onUploaded(scanId);
  }, [scanId, onUploaded]);

  return (
    <>
      {(state.step === "empty" || state.step === "ready") && state.problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{state.problem}</AlertDescription>
        </Alert>
      ) : null}

      {choosing ? (
        <DropZone
          name="Scan"
          testId="drop-zone"
          oneImage
          checking={state.step === "checking"}
          onFiles={(files) => void choose(files)}
        />
      ) : null}

      {choosing ? (
        <ul className="grid list-disc gap-1 pl-5 text-13 text-muted">
          <li>One PNG or JPEG image, up to 20 MB.</li>
          <li>Files are encrypted on arrival.</li>
        </ul>
      ) : null}

      {selection ? (
        <div className="grid gap-4 rounded-md border border-border bg-surface p-4">
          <Chosen selection={selection} />
          {state.step === "ready" ? (
            <div>
              <Button variant="secondary" onClick={clear}>
                Choose something else
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {details}

      {state.step === "ready" ? (
        <div>
          <Button onClick={() => (canSend() ? void send(state.selection) : undefined)}>Upload scan</Button>
        </div>
      ) : null}

      {/* Only the step is announced; the numbers would be read out many times a second. */}
      <p role="status" className="text-13 text-text empty:sr-only">
        {state.step === "sending"
          ? "Uploading"
          : state.step === "finishing"
            ? "Upload sent. Waiting for the server to confirm it."
            : state.step === "ready" && state.cancelled
              ? "Upload cancelled."
              : ""}
      </p>

      {state.step === "sending" ? (
        <div className="grid gap-2 rounded-md border border-border bg-surface p-4">
          <Progress value={state.total > 0 ? state.done / state.total : 0} label="Uploading" />
          <p className="text-13 text-muted">
            {formatBytes(state.done)} of {formatBytes(state.total)}
          </p>
          <div>
            <Button variant="secondary" onClick={() => cancel(state.selection)}>
              Cancel upload
            </Button>
          </div>
        </div>
      ) : null}

      {busy ? (
        <LeaveWarning
          title="Leave and stop the upload?"
          description="The upload has not finished. If you leave this page, you may need to start again."
          stay="Stay on this page"
          leave="Leave"
        />
      ) : null}
    </>
  );
}
