"use client";

import { useEffect, useRef, type ChangeEvent } from "react";

import { LeaveWarning } from "@/components/leave-warning";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/session/session-provider";
import { droppedFiles, hasFolder } from "@/lib/upload/dropped-files";
import { formatBytes, MAX_3D_BYTES, MB } from "@/lib/upload/formats";
import { namesInFolder, type Choice } from "@/lib/upload/selection";
import { useStudyUpload, type Part, type Sequence, type Slot, type StudyRun } from "@/lib/upload/use-study-upload";
import type { Zipper } from "@/lib/upload/zip-in-background";

import { AnalyseBar } from "./analyse-bar";
import { Chosen, chosenLine, DropZone } from "./drop-zone";
import type { UploadParts } from "./upload-form";

const NAMES: Record<Sequence, { short: string; title: string }> = {
  t1c: { short: "T1C", title: "T1C (T1 with contrast)" },
  t2: { short: "T2", title: "T2" },
};
const partName = (part: Part) => (part === "whole" ? "examination" : NAMES[part].short);
const WAIT_MINUTES = 30; // backend STUDY_WAIT

function stepText(run: StudyRun, cancelled: boolean): string {
  if (run.step === "preparing" || run.step === "sending") {
    if (run.which === "whole") {
      return run.step === "preparing" ? "Preparing the files on this computer" : "Uploading the examination";
    }
    const step = run.which === "t1c" ? "Step 1 of 2" : "Step 2 of 2";
    const name = NAMES[run.which].short;
    return run.step === "preparing"
      ? `${step}: preparing the ${name} files on this computer`
      : `${step}: uploading the ${name}`;
  }
  if (run.step === "finishing") return `${run.which === "whole" ? "Examination" : partName(run.which)} sent. Waiting for the server to confirm it.`;
  return cancelled ? "Upload cancelled." : "";
}

/** The files of a folder whose names did not settle which one to use. */
function PickList({ name, choice, onPick }: { name: string; choice: Choice; onPick: (file: File) => void }) {
  const names = namesInFolder(choice.files);
  return (
    <ul aria-label={`Files to pick the ${name} from`} className="grid max-h-60 gap-1 overflow-y-auto">
      {choice.files.map((file, index) => (
        <li key={names[index]}>
          <Button
            variant="secondary"
            className="h-auto min-h-8 w-full justify-between gap-3 py-1.5 text-left whitespace-normal"
            onClick={() => onPick(file)}
          >
            <span className="min-w-0 break-all">{names[index]}</span>
            <span className="shrink-0 text-13 font-normal text-muted">{formatBytes(file.size)}</span>
          </Button>
        </li>
      ))}
    </ul>
  );
}

function SlotPanel({
  which,
  slot,
  busy,
  onFiles,
  onPick,
  onClear,
}: {
  which: Sequence;
  slot: Slot;
  busy: boolean;
  onFiles: (files: readonly File[] | Promise<readonly File[]>) => void;
  onPick: (file: File) => void;
  onClear: () => void;
}) {
  const name = NAMES[which];
  return (
    <section aria-label={name.title} data-box={which} className="grid min-w-0 content-start gap-2 rounded-lg border border-dashed border-border-strong p-4.5">
      <h3 className="text-sm text-muted">{name.title}</h3>
      {slot.problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{slot.problem}</AlertDescription>
        </Alert>
      ) : null}
      {slot.selection ? (
        <div className="grid gap-3.5">
          <Chosen selection={slot.selection} />
          <div>
            <Button variant="soft" size="xl" onClick={onClear} disabled={busy} aria-label={`Change file: ${name.short}`}>
              Change file
            </Button>
          </div>
        </div>
      ) : slot.choice ? (
        <div className="grid gap-3">
          <p role="status" className="text-13 text-text">
            {slot.choice.message}
          </p>
          <PickList name={name.short} choice={slot.choice} onPick={onPick} />
          <div>
            <Button variant="soft" size="xl" onClick={onClear}>
              Choose something else
            </Button>
          </div>
        </div>
      ) : (
        <DropZone name={name.short} checking={slot.checking} onFiles={onFiles} className="border-transparent px-0 py-4" />
      )}
    </section>
  );
}

/**
 * The folder or zip of one examination. Files found by name are shown in the two boxes; from DICOM
 * files without such names, the T1C and the T2 are picked after the upload (D227).
 */
function CaseFolder({ busy, onFiles }: { busy: boolean; onFiles: (files: readonly File[]) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);
  function onPicked(event: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = ""; // so the same folder can be chosen again
    if (picked.length > 0) onFiles(picked);
  }
  return (
    <div className="flex flex-wrap gap-2">
      <Button variant="soft" size="xl" onClick={() => input.current?.click()} disabled={busy}>
        Choose case folder
      </Button>
      <Button variant="soft" size="xl" onClick={() => zipInput.current?.click()} disabled={busy}>
        Choose examination .zip
      </Button>
      <input
        ref={zipInput}
        type="file"
        accept=".zip,application/zip"
        hidden
        aria-label="Examination zip"
        onChange={onPicked}
      />
      <input ref={input} type="file" webkitdirectory="" hidden aria-label="Case folder" onChange={onPicked} />
    </div>
  );
}

/** A 3D study: the T1C and the T2 of one examination, sent one after the other (D177). */
export function StudyUpload({
  zipper,
  barPlace,
  outcome,
  canSend,
  onBusy,
  onReady,
  onFile,
  onUploaded,
}: UploadParts & { zipper?: Zipper }) {
  const { client } = useSession();
  const { slots, whole, run, waitingId, choose, pick, chooseCase, send, cancel, clear, clearWhole } = useStudyUpload(
    client,
    zipper,
  );

  const busy = run.step === "preparing" || run.step === "sending" || run.step === "finishing";
  const ready = whole !== null || (slots.t1c.selection !== null && slots.t2.selection !== null);
  useEffect(() => onBusy(busy), [busy, onBusy]);
  useEffect(() => onReady(ready), [ready, onReady]);
  // The T1C says who the patient is; the server checks that the T2 belongs to the same one.
  const patientFile = whole ?? slots.t1c.selection;
  useEffect(() => onFile(patientFile), [patientFile, onFile]);

  // A folder dropped beside the boxes is a case folder. A drop on a box is for
  // that box alone. Single files beside the boxes are ignored, because nothing says which box they are for.
  const blocked = busy || run.step === "done";
  useEffect(() => {
    if (blocked) return;
    const onDrop = (event: DragEvent) => {
      const onBox = event.target instanceof Element && event.target.closest("[data-box]");
      if (onBox || !event.dataTransfer || !hasFolder(event.dataTransfer)) return;
      event.preventDefault();
      void chooseCase(droppedFiles(event.dataTransfer));
    };
    window.addEventListener("drop", onDrop);
    return () => window.removeEventListener("drop", onDrop);
  }, [blocked, chooseCase]);

  const scanId = run.step === "done" ? run.scanId : null;
  const opened = useRef<string | null>(null);
  useEffect(() => {
    if (!scanId || opened.current === scanId) return; // once, also if the page renders again
    opened.current = scanId;
    onUploaded(scanId);
  }, [scanId, onUploaded]);

  const idle = run.step === "idle" ? run : null;
  const status = stepText(run, idle?.cancelled ?? false);

  const chosen = whole
    ? `Whole examination: ${chosenLine(whole)}`
    : (["t1c", "t2"] as const)
        .flatMap((which) => {
          const { selection } = slots[which];
          return selection ? [`${NAMES[which].short}: ${chosenLine(selection)}`] : [];
        })
        .join("; ") || null;
  const moving = run.step === "preparing" || run.step === "sending" ? run : null;

  return (
    <>
      <div className="grid gap-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <h2 className="text-title font-semibold text-text">Upload</h2>
          <CaseFolder busy={blocked} onFiles={(files) => void chooseCase(files)} />
        </div>

        {whole ? (
          <section
            aria-label="Whole examination"
            className="grid gap-3 rounded-lg border border-dashed border-border-strong p-4.5"
          >
            <h3 className="text-sm text-muted">Whole examination</h3>
            <Chosen selection={whole} />
            <p className="text-13 text-text">After the upload you pick the T1C and the T2 from a list of its series.</p>
            <div>
              <Button variant="soft" size="xl" onClick={clearWhole} disabled={blocked}>
                Change file
              </Button>
            </div>
          </section>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            <SlotPanel
              which="t1c"
              slot={slots.t1c}
              busy={blocked}
              onFiles={(files) => void choose("t1c", files)}
              onPick={(file) => void pick("t1c", file)}
              onClear={() => clear("t1c")}
            />
            <SlotPanel
              which="t2"
              slot={slots.t2}
              busy={blocked}
              onFiles={(files) => void choose("t2", files)}
              onPick={(file) => void pick("t2", file)}
              onClear={() => clear("t2")}
            />
          </div>
        )}

        <ul aria-label="What to upload" className="grid list-disc gap-1 pl-4.5 text-13 text-muted">
          <li>Upload the T1C and T2 of the same examination, preprocessed (BraTS-style NIfTI or DICOM series).</li>
          <li>You can drop one case folder: the T1C and T2 files are found by name.</li>
          <li>
            Several DICOM series in one folder or .zip: after the upload you pick the T1C and the T2 from a list. The
            others are deleted.
          </li>
          <li>DICOM series: choose the files, the folder or a .zip (up to {MAX_3D_BYTES / MB} MB per file).</li>
          <li>Files are encrypted on arrival, and patient details are removed from them before analysis.</li>
          <li>Nothing is uploaded until you press &ldquo;Analyse scan&rdquo;.</li>
        </ul>
      </div>

      <AnalyseBar
        place={barPlace}
        chosen={chosen}
        messages={
          <>
            {idle?.problem ? (
              <Alert tone="error">
                <AlertDescription className="text-text">{idle.problem}</AlertDescription>
              </Alert>
            ) : null}
            {waitingId && !blocked ? (
              <p className="text-sm text-send-text">
                The T1C has arrived. The study waits {WAIT_MINUTES} minutes from its upload for the T2; sending again
                sends only the T2.
              </p>
            ) : null}
          </>
        }
        status={status}
        progress={
          moving
            ? {
                label: `${moving.step === "preparing" ? "Preparing" : "Uploading"} the ${partName(moving.which)}`,
                done: moving.done,
                total: moving.total,
              }
            : null
        }
      >
        {outcome ??
          (moving ? (
            <Button variant="soft" size="xl" onClick={cancel}>
              Cancel upload
            </Button>
          ) : blocked ? null : (
            <Button size="xl" onClick={() => (canSend() ? void send() : undefined)} disabled={!ready}>
              {waitingId ? "Upload T2 again" : "Analyse scan"}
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
