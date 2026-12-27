"use client";

import { useRef, useState, type ChangeEvent, type DragEvent } from "react";

import { Button } from "@/components/ui/button";
import { droppedFiles, droppedImage } from "@/lib/upload/dropped-files";
import { formatBytes, formatLabel } from "@/lib/upload/formats";
import type { Selection } from "@/lib/upload/selection";
import { cn } from "@/lib/utils";

const files = (count: number) => `${count.toLocaleString("en")} ${count === 1 ? "file" : "files"}`;

/** The same in one line, for the bar at the bottom of the page. */
export function chosenLine(selection: Selection): string {
  const what =
    selection.kind === "series"
      ? `${selection.folder ? `${selection.folder}, ` : ""}${files(selection.files.length)}`
      : selection.file.name;
  return `${what}, ${formatBytes(selection.bytes)}`;
}

/** What was chosen. File names are only shown on this page, on the user's own screen. */
export function Chosen({ selection }: { selection: Selection }) {
  const series = selection.kind === "series";
  return (
    <div className="min-w-0">
      <p className="truncate text-sm font-semibold text-text">{series ? "DICOM series" : selection.file.name}</p>
      {series && selection.folder ? (
        <p className="mt-0.5 truncate text-sm text-text">Folder: {selection.folder}</p>
      ) : null}
      <p className="mt-0.5 text-sm text-muted">
        {series ? files(selection.files.length) : formatLabel(selection.format)}, {formatBytes(selection.bytes)}
      </p>
      {selection.skipped > 0 ? (
        <p className="mt-0.5 text-13 text-muted">
          {selection.skipped.toLocaleString("en")} other {selection.skipped === 1 ? "file" : "files"} will not be
          sent.
        </p>
      ) : null}
    </div>
  );
}

/**
 * Where files are dropped or chosen. `name` labels the two hidden inputs ("Scan" gives "Scan files"
 * and "Scan folder"), so each zone on a page can be told apart. `oneImage` is the 2D zone: one PNG or
 * JPEG, no folder (D192), and one input ("Scan file").
 */
export function DropZone({
  name,
  checking,
  onFiles,
  className,
  testId = `drop-zone-${name.toLowerCase()}`,
  oneImage = false,
}: {
  name: string;
  testId?: string;
  oneImage?: boolean;
  checking: boolean;
  onFiles: (files: readonly File[] | Promise<readonly File[]>) => void;
  className?: string;
}) {
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  function onPicked(event: ChangeEvent<HTMLInputElement>) {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = ""; // so the same choice can be made again
    if (picked.length > 0) onFiles(picked);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    onFiles(oneImage ? droppedImage(event.dataTransfer) : droppedFiles(event.dataTransfer));
  }

  return (
    <div
      data-testid={testId}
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
        "grid justify-items-center gap-3 rounded-lg border border-dashed border-border-strong bg-surface px-4 py-10",
        className,
        over && "border-accent bg-surface-hover",
      )}
    >
      <p role="status" className="text-sm text-text">
        {checking
          ? `Checking the ${oneImage ? "file" : "files"}`
          : oneImage
            ? "Drag one image here"
            : "Drag files or a folder here"}
      </p>
      <div className="flex flex-wrap justify-center gap-2">
        <Button variant="soft" size="xl" onClick={() => fileInput.current?.click()}>
          {oneImage ? "Choose file" : "Choose files"}
        </Button>
        {oneImage ? null : (
          <Button variant="soft" size="xl" onClick={() => folderInput.current?.click()}>
            Choose folder
          </Button>
        )}
      </div>
      <input
        ref={fileInput}
        type="file"
        multiple={!oneImage}
        accept={oneImage ? "image/png,image/jpeg,.png,.jpg,.jpeg" : undefined}
        hidden
        aria-label={`${name} ${oneImage ? "file" : "files"}`}
        onChange={onPicked}
      />
      {oneImage ? null : (
        <input
          ref={folderInput}
          type="file"
          webkitdirectory=""
          hidden
          aria-label={`${name} folder`}
          onChange={onPicked}
        />
      )}
    </div>
  );
}
