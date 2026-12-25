"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { LeaveWarning } from "@/components/leave-warning";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useSession } from "@/lib/session/session-provider";
import { formatBytes } from "@/lib/upload/formats";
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

export function UploadForm({ zipper }: { zipper?: Zipper }) {
  const [mode, setMode] = useState<Mode>("image");
  const [busy, setBusy] = useState(false);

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
        onValueChange={(value) => setMode(value as Mode)}
        disabled={busy}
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

      {mode === "image" ? (
        <ImageUpload onBusy={setBusy} />
      ) : (
        <StudyUpload zipper={zipper} onBusy={setBusy} />
      )}
    </div>
  );
}

/** One 2D image, PNG or JPEG (D192). DICOM and NIfTI are pointed to the 3D study (D171). */
function ImageUpload({ onBusy }: { onBusy: (busy: boolean) => void }) {
  const { client } = useSession();
  const { state, choose, send, cancel, clear } = useUpload(client);
  const router = useRouter();

  const busy = state.step === "sending" || state.step === "finishing";
  const choosing = state.step === "empty" || state.step === "checking";
  useEffect(() => onBusy(busy), [busy, onBusy]);

  // The scan's own page shows it waiting, being analysed, and then its result.
  const scanId = state.step === "done" ? state.scanId : null;
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!scanId || opened.current === scanId) return; // once, also if the page renders again
    opened.current = scanId;
    router.push(`/analyses/${scanId}`);
  }, [scanId, router]);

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
          <li>Size limit: 20 MB.</li>
          <li>DICOM and NIfTI scans go under 3D study.</li>
          <li>
            The image is encrypted as it arrives, and details stored with it are removed before it is analysed. Names or
            dates written in the picture itself stay.
          </li>
        </ul>
      ) : null}

      {state.step === "ready" || busy ? (
        <div className="grid gap-4 rounded-md border border-border bg-surface p-4">
          <Chosen selection={state.selection} />

          {state.step === "ready" ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button onClick={() => void send(state.selection)}>Upload scan</Button>
              <Button variant="secondary" onClick={clear}>
                Choose something else
              </Button>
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
            <div className="grid gap-2">
              <Progress value={state.total > 0 ? state.done / state.total : 0} label="Uploading" />
              <p className="text-13 text-muted">
                {formatBytes(state.done)} of {formatBytes(state.total)}
              </p>
            </div>
          ) : null}

          {state.step === "sending" ? (
            <div>
              <Button variant="secondary" onClick={() => cancel(state.selection)}>
                Cancel upload
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {state.step === "done" ? (
        <p role="status" className="text-13 text-text">
          Scan uploaded. Opening its page.
        </p>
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
