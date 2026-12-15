// Packs a DICOM series into one zip, because POST /scans takes exactly one file (D58).
//
// - Files are stored, not compressed: quick, and the result's size is known beforehand.
// - Every file is renamed 000001.dcm, 000002.dcm, ...: names and folders often hold the patient's
//   name, so they never leave the computer.
// - Files are read one at a time, and each finished piece is handed to a Blob, which the browser
//   can keep outside this thread's memory. A large series is never held twice.
//
// Runs in a background thread (zip.worker.ts).

import { Zip, ZipPassThrough } from "fflate";

/** One fixed date for every entry, so the zip says nothing about the original files. */
const ENTRY_DATE = new Date(2000, 0, 1);

export function entryName(index: number): string {
  return `${String(index + 1).padStart(6, "0")}.dcm`;
}

/**
 * The exact size of the zip. Per file: local header 30, data descriptor 16, central header 46 and
 * the 10-character name twice; 22 at the end. A test compares this with a real zip.
 */
export function zipSize(contentBytes: number, files: number): number {
  return contentBytes + files * (30 + 16 + 46 + 2 * 10) + 22;
}

export async function zipSeries(
  files: readonly Blob[],
  onProgress: (bytesDone: number) => void = () => undefined,
): Promise<Blob> {
  const finished: Blob[] = [];
  let pieces: Uint8Array<ArrayBuffer>[] = [];
  let failure: Error | null = null;
  let bytesDone = 0;

  const zip = new Zip((error, piece) => {
    if (error) failure = error;
    else pieces.push(piece as Uint8Array<ArrayBuffer>);
  });
  const flush = () => {
    if (failure) throw failure;
    finished.push(new Blob(pieces));
    pieces = [];
  };

  for (const [index, file] of files.entries()) {
    const entry = new ZipPassThrough(entryName(index));
    entry.mtime = ENTRY_DATE;
    zip.add(entry);
    entry.push(new Uint8Array(await file.arrayBuffer()), true);
    flush();
    bytesDone += file.size;
    onProgress(bytesDone);
  }
  zip.end();
  flush();
  return new Blob(finished, { type: "application/zip" });
}
