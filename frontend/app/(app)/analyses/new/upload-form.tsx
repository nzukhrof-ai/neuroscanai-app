"use client";

import { useEffect, useRef, useState, type ChangeEvent, type DragEvent } from "react";

import { LeaveWarning } from "@/components/leave-warning";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { useSession } from "@/lib/session/session-provider";
import { droppedFiles } from "@/lib/upload/dropped-files";
import { formatBytes, formatLabel } from "@/lib/upload/formats";
import type { Selection } from "@/lib/upload/selection";
import { useUpload, type Zipper } from "@/lib/upload/use-upload";
import { cn } from "@/lib/utils";

const files = (count: number) => `${count.toLocaleString("en")} ${count === 1 ? "file" : "files"}`;

/** What was chosen. File names are only shown here, on the user's own screen. */
function Chosen({ selection }: { selection: Selection }) {
  const series = selection.kind === "series";
  return (
    <div className="min-w-0">
      <p className="truncate text-sm font-medium text-text">
        {series ? "DICOM series" : selection.file.name}
      </p>
      <p className="mt-0.5 text-13 text-muted">
        {series ? files(selection.files.length) : formatLabel(selection.format)}, {formatBytes(selection.bytes)}
      </p>
      {selection.skipped > 0 ? (
        <p className="mt-0.5 text-13 text-muted">
          {selection.skipped.toLocaleString("en")} other {selection.skipped === 1 ? "file" : "files"} will
          not be sent.
        </p>
      ) : null}
    </div>
  );
}

export function UploadForm({ zipper }: { zipper?: Zipper }) {
  const { client } = useSession();
  const { state, choose, send, cancel, clear } = useUpload(client, zipper);
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const result = useRef<HTMLDivElement>(null);
  const [over, setOver] = useState(false);

  const busy = state.step === "preparing" || state.step === "sending" || state.step === "finishing";
  const choosing = state.step === "empty" || state.step === "checking";

  // A file dropped beside the box would make the browser open it and leave the page.
  useEffect(() => {
    const ignore = (event: Event) => event.preventDefault();
    window.addEventListener("dragover", ignore);
    window.addEventListener("drop", ignore);
    return () => {
      window.removeEventListener("dragover", ignore);
      window.removeEventListener("drop", ignore);
    };
  }, []);

  // The Cancel button is gone by then; keep keyboard users where the news is.
  useEffect(() => {
    if (state.step === "done") result.current?.focus();
  }, [state.step]);

  function onPicked(event: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = ""; // so the same choice can be made again
    if (picked.length > 0) void choose(picked);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    void choose(droppedFiles(event.dataTransfer));
  }

  return (
    <div className="grid max-w-160 gap-4">
      <div>
        <h1 className="text-xl font-semibold text-text">New analysis</h1>
        <p className="mt-2 text-sm text-muted">
          Upload one brain MRI: a DICOM series, a single DICOM file, NIfTI, PNG or JPEG.
        </p>
      </div>

      {(state.step === "empty" || state.step === "ready") && state.problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{state.problem}</AlertDescription>
        </Alert>
      ) : null}

      {choosing ? (
        <div
          data-testid="drop-zone"
          onDragOver={(event) => {
            event.preventDefault();
            setOver(true);
          }}
          onDragLeave={(event) => {
            const inside = event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget);
            if (!inside) setOver(false);
          }}
          onDrop={onDrop}
          className={cn(
            "grid justify-items-center gap-3 rounded-md border border-dashed border-border-strong bg-surface px-4 py-10",
            over && "border-accent bg-surface-hover",
          )}
        >
          <p role="status" className="text-sm text-text">
            {state.step === "checking" ? "Checking the files" : "Drag files or a folder here"}
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            <Button variant="secondary" onClick={() => fileInput.current?.click()}>
              Choose files
            </Button>
            <Button variant="secondary" onClick={() => folderInput.current?.click()}>
              Choose folder
            </Button>
          </div>
          <input ref={fileInput} type="file" multiple hidden aria-label="Scan files" onChange={onPicked} />
          <input
            ref={folderInput}
            type="file"
            webkitdirectory=""
            hidden
            aria-label="Scan folder"
            onChange={onPicked}
          />
        </div>
      ) : null}

      {choosing ? (
        <ul className="grid list-disc gap-1 pl-5 text-13 text-muted">
          <li>DICOM series: choose all its files, its folder, or a .zip. One series at a time.</li>
          <li>Size limit: 500 MB, or 20 MB for PNG and JPEG.</li>
          <li>The scan is encrypted as it arrives, and patient details in it are removed before it is analysed.</li>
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
            {state.step === "preparing"
              ? "Step 1 of 2: preparing the files on this computer"
              : state.step === "sending"
                ? state.selection.kind === "series"
                  ? "Step 2 of 2: uploading"
                  : "Uploading"
                : state.step === "finishing"
                  ? "Upload sent. Waiting for the server to confirm it."
                  : state.step === "ready" && state.cancelled
                    ? "Upload cancelled."
                    : ""}
          </p>

          {state.step === "preparing" || state.step === "sending" ? (
            <div className="grid gap-2">
              <Progress
                value={state.total > 0 ? state.done / state.total : 0}
                label={state.step === "preparing" ? "Preparing the files" : "Uploading"}
              />
              <p className="text-13 text-muted">
                {formatBytes(state.done)} of {formatBytes(state.total)}
              </p>
            </div>
          ) : null}

          {state.step === "preparing" || state.step === "sending" ? (
            <div>
              <Button variant="secondary" onClick={() => cancel(state.selection)}>
                Cancel upload
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}

      {state.step === "done" ? (
        <div ref={result} tabIndex={-1} className="grid gap-4 outline-none">
          <Alert tone="success">
            <AlertTitle>Scan uploaded</AlertTitle>
            <AlertDescription className="text-text">It is now waiting to be analysed.</AlertDescription>
          </Alert>
          <div>
            <Button variant="secondary" onClick={clear}>
              Upload another scan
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
    </div>
  );
}
