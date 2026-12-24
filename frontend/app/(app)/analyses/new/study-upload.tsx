"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";

import { LeaveWarning } from "@/components/leave-warning";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useSession } from "@/lib/session/session-provider";
import { formatBytes } from "@/lib/upload/formats";
import type { Zipper } from "@/lib/upload/use-upload";
import { useStudyUpload, type Sequence, type Slot, type StudyRun } from "@/lib/upload/use-study-upload";

import { Chosen, DropZone } from "./drop-zone";

const NAMES: Record<Sequence, { short: string; title: string }> = {
  t1c: { short: "T1C", title: "T1C (T1 with contrast)" },
  t2: { short: "T2", title: "T2" },
};
const WAIT_MINUTES = 30; // backend STUDY_WAIT

function stepText(run: StudyRun, cancelled: boolean): string {
  if (run.step === "preparing" || run.step === "sending") {
    const step = run.which === "t1c" ? "Step 1 of 2" : "Step 2 of 2";
    const name = NAMES[run.which].short;
    return run.step === "preparing"
      ? `${step}: preparing the ${name} files on this computer`
      : `${step}: uploading the ${name}`;
  }
  if (run.step === "finishing") return `${NAMES[run.which].short} sent. Waiting for the server to confirm it.`;
  return cancelled ? "Upload cancelled." : "";
}

function SlotPanel({
  which,
  slot,
  busy,
  onFiles,
  onClear,
}: {
  which: Sequence;
  slot: Slot;
  busy: boolean;
  onFiles: (files: readonly File[] | Promise<readonly File[]>) => void;
  onClear: () => void;
}) {
  const name = NAMES[which];
  return (
    <section aria-label={name.title} className="grid content-start gap-2">
      <h2 className="text-sm font-medium text-text">{name.title}</h2>
      {slot.problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{slot.problem}</AlertDescription>
        </Alert>
      ) : null}
      {slot.selection ? (
        <div className="grid gap-3 rounded-md border border-border bg-surface p-4">
          <Chosen selection={slot.selection} />
          <div>
            <Button variant="secondary" onClick={onClear} disabled={busy}>
              Choose another {name.short}
            </Button>
          </div>
        </div>
      ) : (
        <DropZone name={name.short} checking={slot.checking} onFiles={onFiles} className="py-8" />
      )}
    </section>
  );
}

/** A 3D study: the T1C and the T2 of one examination, sent one after the other (D177). */
export function StudyUpload({ zipper, onBusy }: { zipper?: Zipper; onBusy: (busy: boolean) => void }) {
  const { client } = useSession();
  const { slots, run, waitingId, choose, send, cancel, clear } = useStudyUpload(client, zipper);
  const router = useRouter();

  const busy = run.step === "preparing" || run.step === "sending" || run.step === "finishing";
  const ready = slots.t1c.selection !== null && slots.t2.selection !== null;
  useEffect(() => onBusy(busy), [busy, onBusy]);

  const scanId = run.step === "done" ? run.scanId : null;
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!scanId || opened.current === scanId) return; // once, also if the page renders again
    opened.current = scanId;
    router.push(`/analyses/${scanId}`);
  }, [scanId, router]);

  const idle = run.step === "idle" ? run : null;
  const status = stepText(run, idle?.cancelled ?? false);

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        {(["t1c", "t2"] as const).map((which) => (
          <SlotPanel
            key={which}
            which={which}
            slot={slots[which]}
            busy={busy}
            onFiles={(files) => void choose(which, files)}
            onClear={() => clear(which)}
          />
        ))}
      </div>

      <ul className="grid list-disc gap-1 pl-5 text-13 text-muted">
        <li>
          Both files must be on the same voxel grid (co-registered), for example BraTS-preprocessed NIfTI. Files on
          different grids are refused.
        </li>
        <li>A DICOM series: choose all its files, its folder, or a .zip. Size limit: 500 MB for each file.</li>
        <li>Where the files record the patient and examination, they must match. NIfTI files do not record them.</li>
        <li>The files are encrypted as they arrive, and patient details in them are removed before analysis.</li>
      </ul>

      {idle?.problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{idle.problem}</AlertDescription>
        </Alert>
      ) : null}

      {waitingId && !busy && run.step !== "done" ? (
        <p className="text-13 text-text">
          The T1C has arrived. The study waits {WAIT_MINUTES} minutes from its upload for the T2; sending again
          sends only the T2.
        </p>
      ) : null}

      {!busy && run.step !== "done" ? (
        <div>
          <Button onClick={() => void send()} disabled={!ready}>
            {waitingId ? "Upload T2 again" : "Upload study"}
          </Button>
        </div>
      ) : null}

      <p role="status" className="text-13 text-text empty:sr-only">
        {status}
      </p>

      {run.step === "preparing" || run.step === "sending" ? (
        <div className="grid gap-2 rounded-md border border-border bg-surface p-4">
          <Progress
            value={run.total > 0 ? run.done / run.total : 0}
            label={`${run.step === "preparing" ? "Preparing" : "Uploading"} the ${NAMES[run.which].short}`}
          />
          <p className="text-13 text-muted">
            {formatBytes(run.done)} of {formatBytes(run.total)}
          </p>
          <div>
            <Button variant="secondary" onClick={cancel}>
              Cancel upload
            </Button>
          </div>
        </div>
      ) : null}

      {run.step === "done" ? (
        <p role="status" className="text-13 text-text">
          Study uploaded. Opening its page.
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
