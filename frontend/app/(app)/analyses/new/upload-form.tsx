"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { SectionCard } from "@/components/analysis/section-card";
import { StepBar } from "@/components/analysis/step-bar";
import { PageHeader } from "@/components/app-shell/page-header";
import { LeaveWarning } from "@/components/leave-warning";
import { PatientFields } from "@/components/patient/patient-fields";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { ApiError, problemText } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";
import { detailsFrom, FIELD_LABELS, isEmpty } from "@/lib/patient/form";
import { usePatientForm } from "@/lib/patient/use-patient-form";
import { wantReport } from "@/lib/results/auto-report";
import { useHoldSession } from "@/lib/session/idle-watch";
import { useSession } from "@/lib/session/session-provider";
import type { Selection } from "@/lib/upload/selection";
import { useUpload } from "@/lib/upload/use-upload";
import type { Zipper } from "@/lib/upload/zip-in-background";

import { AnalyseBar } from "./analyse-bar";
import { Chosen, chosenLine, DropZone } from "./drop-zone";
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
  /** Where the bar goes: at the bottom of the page, after the patient details. */
  barPlace: HTMLElement | null;
  /** After the upload, in place of the button. */
  outcome: ReactNode;
  /** Whether the form can be sent; if not, it says why. */
  canSend: () => boolean;
  onBusy: (busy: boolean) => void;
  /** Whether everything that is needed is chosen. */
  onReady: (ready: boolean) => void;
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
  const [ready, setReady] = useState(false);
  const page = useRef<HTMLDivElement>(null);
  const [barPlace, setBarPlace] = useState<HTMLElement | null>(null);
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
      wantReport(scanId); // the report follows the analysis by itself (D229)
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
  useHoldSession(locked); // signing out for no activity would cancel the upload (D251)
  /** The button is always in view and a wrong field may not be, so the page goes there. */
  function canSend(): boolean {
    if (check()) return true;
    setTimeout(() => page.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus());
    return false;
  }

  let outcome: ReactNode = null;
  if (after.step === "saving" || after.step === "opening") {
    outcome = (
      <p role="status" className="text-sm text-send-text">
        {after.step === "saving" ? "Scan uploaded. Saving the patient details." : "Scan uploaded. Opening its page."}
      </p>
    );
  } else if (after.step === "failed") {
    outcome = (
      <>
        <Alert tone="error" className="w-full">
          <AlertDescription className="text-text">
            The scan was uploaded, but the patient details were not saved. {after.problem}
          </AlertDescription>
        </Alert>
        <div className="flex flex-wrap gap-2">
          <Button variant="soft" size="xl" onClick={() => open(after.scanId)}>
            Continue without
          </Button>
          <Button size="xl" onClick={() => (canSend() ? void save(after.scanId) : undefined)}>Try again</Button>
        </div>
      </>
    );
  }

  const parts: UploadParts = {
    barPlace,
    outcome,
    canSend,
    onBusy: setBusy,
    onReady: setReady,
    onFile: fileChanged,
    onUploaded,
  };

  const details = (
    <SectionCard title="Patient details (optional now)">
      <div className="mt-2 grid gap-4 [&_input]:h-11.5 [&_select]:h-11.5 dark:[&_:is(input,select,textarea)]:bg-page">
        <p className="text-sm text-muted">
          For the top of the report. The patient&apos;s name and ID are needed before the report can be approved; you can
          also add them later. Stored encrypted, apart from the scan, and shown only to you. The AI never gets them.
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
    </SectionCard>
  );

  return (
    <div ref={page} className="flex flex-1 flex-col gap-6">
      <PageHeader title="New analysis" large />
      <StepBar current={busy || after.step !== "nothing" ? "Analyse" : ready ? "Patient details" : "Upload"} />

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <div className="min-w-0 rounded-lg border border-border bg-surface p-5.5">
          <h2 id="scan-type" className="text-title font-semibold text-text">
            Scan type
          </h2>
          {/* Switching is blocked during an upload: it would stop it. */}
          <RadioGroup
            aria-labelledby="scan-type"
            value={mode}
            onValueChange={(value) => {
              setMode(value as Mode);
              fileChanged(null);
            }}
            disabled={busy || after.step !== "nothing"}
            className="mt-3.5 mb-6 gap-3 sm:grid-cols-2"
          >
            {MODES.map((option) => (
              <div
                key={option.value}
                className="relative flex gap-3 rounded-lg border border-transparent bg-surface-muted p-4.5 has-data-[state=checked]:border-accent has-data-[state=checked]:bg-selected"
              >
                <RadioGroupItem value={option.value} id={`mode-${option.value}`} className="relative z-10 mt-0.5" />
                <div>
                  {/* The label covers the whole card, so a click anywhere on it chooses it. */}
                  <Label
                    htmlFor={`mode-${option.value}`}
                    className="text-sm font-semibold text-text after:absolute after:inset-0 after:cursor-pointer"
                  >
                    {option.label}
                  </Label>
                  <p className="mt-0.5 text-sm text-muted">{option.hint}</p>
                </div>
              </div>
            ))}
          </RadioGroup>
          {mode === "image" ? <ImageUpload {...parts} /> : <StudyUpload zipper={zipper} {...parts} />}
        </div>
        {details}
      </div>
      {/* The bar comes after both cards, also for the Tab key; the upload fills it from inside its card. */}
      <div ref={setBarPlace} className="contents" />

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
function ImageUpload({ barPlace, outcome, canSend, onBusy, onReady, onFile, onUploaded }: UploadParts) {
  const { client } = useSession();
  const { state, choose, send, cancel, clear } = useUpload(client);

  const busy = state.step === "sending" || state.step === "finishing";
  const choosing = state.step === "empty" || state.step === "checking";
  useEffect(() => onBusy(busy), [busy, onBusy]);
  const ready = state.step === "ready";
  useEffect(() => onReady(ready), [ready, onReady]);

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
      <div className="grid gap-3.5">
        <h2 className="text-title font-semibold text-text">Upload</h2>
        {state.step === "empty" && state.problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{state.problem}</AlertDescription>
          </Alert>
        ) : null}

        {choosing ? (
          <>
            <DropZone
              name="Scan"
              testId="drop-zone"
              oneImage
              checking={state.step === "checking"}
              onFiles={(files) => void choose(files)}
            />
            <ul aria-label="What to upload" className="grid list-disc gap-1 pl-4.5 text-13 text-muted">
              <li>One PNG or JPEG image, up to 20 MB.</li>
              <li>Files are encrypted on arrival.</li>
              <li>Nothing is uploaded until you press &ldquo;Analyse scan&rdquo;.</li>
            </ul>
          </>
        ) : null}

        {selection ? (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-dashed border-border-strong p-4.5">
            <Chosen selection={selection} />
            {ready ? (
              <Button variant="soft" size="xl" onClick={clear}>
                Change file
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>

      <AnalyseBar
        place={barPlace}
        chosen={selection ? chosenLine(selection) : uploaded ? "Uploaded" : null}
        messages={
          state.step === "ready" && state.problem ? (
            <Alert tone="error">
              <AlertDescription className="text-text">{state.problem}</AlertDescription>
            </Alert>
          ) : null
        }
        status={
          state.step === "sending"
            ? "Uploading"
            : state.step === "finishing"
              ? "Upload sent. Waiting for the server to confirm it."
              : state.step === "ready" && state.cancelled
                ? "Upload cancelled."
                : ""
        }
        progress={state.step === "sending" ? { label: "Uploading", done: state.done, total: state.total } : null}
      >
        {outcome ??
          (state.step === "sending" ? (
            <Button variant="soft" size="xl" onClick={() => cancel(state.selection)}>
              Cancel upload
            </Button>
          ) : busy || uploaded ? null : (
            <Button
              size="xl"
              disabled={!ready}
              onClick={() => (state.step === "ready" && canSend() ? void send(state.selection) : undefined)}
            >
              Analyse scan
            </Button>
          ))}
      </AnalyseBar>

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
