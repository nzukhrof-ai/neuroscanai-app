// Turns what the user chose (one file, several, or a folder) into one upload, or explains why not.
// Only the first bytes of each file are read. Nothing is sent.

import {
  detectFormat,
  is2dFormat,
  MAX_2D_BYTES,
  MAX_3D_BYTES,
  MAX_SERIES_FILES,
  MB,
  SNIFF_BYTES,
  type ScanFormat,
} from "./formats";
import { zipSize } from "./zip-series";

/** The message can be shown as it is. */
export class SelectionError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "SelectionError";
  }
}

export interface ImageSelection {
  kind: "file";
  file: File;
  format: ScanFormat;
  bytes: number;
  skipped: number;
}

export type Selection =
  | ImageSelection
  /** Several DICOM files: zipped before sending. `skipped` files are not DICOM and are left out. */
  | { kind: "series"; files: File[]; bytes: number; skipped: number };

/** Most files looked at in one choice; a hospital CD has fewer, a whole disk has more. */
export const MAX_CHOSEN_FILES = 10_000;
const READ_AT_ONCE = 32;

export const NO_FILES = "No files were found. Choose a scan file, or the folder of a DICOM series.";
export const TOO_MANY_CHOSEN =
  "The folder holds more than 10,000 files. Choose only the folder of one series.";
const ACCEPTED = "Upload a DICOM series (its files, folder or a .zip) or NIfTI (.nii or .nii.gz).";
const UNREADABLE = "A file could not be read. Check that it is still in place, then choose it again.";

async function formatOf(file: File): Promise<ScanFormat | null> {
  // A DICOMDIR is the index of a disc, not an image, and it lists patient names.
  if (file.name.toUpperCase() === "DICOMDIR") return null;
  return detectFormat(new Uint8Array(await file.slice(0, SNIFF_BYTES).arrayBuffer()));
}

async function formatsOf(files: readonly File[], signal?: AbortSignal): Promise<(ScanFormat | null)[]> {
  const formats: (ScanFormat | null)[] = [];
  for (let start = 0; start < files.length; start += READ_AT_ONCE) {
    signal?.throwIfAborted();
    try {
      formats.push(...(await Promise.all(files.slice(start, start + READ_AT_ONCE).map(formatOf))));
    } catch {
      throw new SelectionError(UNREADABLE);
    }
  }
  return formats;
}

function oneFile(file: File, format: ScanFormat, skipped: number): Selection {
  if (file.size > MAX_3D_BYTES) {
    throw new SelectionError(`File is larger than ${MAX_3D_BYTES / MB} MB. Upload a smaller series.`);
  }
  return { kind: "file", file, format, bytes: file.size, skipped };
}

// The same words as the backend (app/api/scans.py), D192.
export const DICOM_AS_2D = "For 2D, upload a PNG or JPEG. DICOM scans go under 3D study.";
export const NIFTI_AS_2D = "For 2D, upload a PNG or JPEG. NIfTI scans go under 3D study.";
export const ONE_IMAGE = "Choose one PNG or JPEG image. A series of files goes under 3D study.";

/** For a 2D analysis: exactly one PNG or JPEG (D192). */
export async function inspectImage(files: readonly File[], signal?: AbortSignal): Promise<ImageSelection> {
  const [file] = files;
  if (!file) throw new SelectionError("No file was found. Choose a PNG or JPEG image.");
  if (files.length > 1) throw new SelectionError(ONE_IMAGE);
  if (file.size === 0) throw new SelectionError("The file is empty. Choose an image and upload it.");
  const [format] = await formatsOf([file], signal);
  if (format === "dicom" || format === "dicom_zip") throw new SelectionError(DICOM_AS_2D);
  if (format === "nifti" || format === "nifti_gz") throw new SelectionError(NIFTI_AS_2D);
  if (!format) throw new SelectionError("This file type is not supported. For 2D, upload a PNG or JPEG.");
  if (file.size > MAX_2D_BYTES) {
    throw new SelectionError(`Image is larger than ${MAX_2D_BYTES / MB} MB. Upload a smaller image.`);
  }
  return { kind: "file", file, format, bytes: file.size, skipped: 0 };
}

/** For one file of a 3D study: a series, or one file; checkForStudy then refuses images. */
export async function inspectFiles(files: readonly File[], signal?: AbortSignal): Promise<Selection> {
  if (files.length === 0) throw new SelectionError(NO_FILES);
  if (files.length > MAX_CHOSEN_FILES) throw new SelectionError(TOO_MANY_CHOSEN);
  if (files.length === 1 && files[0]!.size === 0) {
    throw new SelectionError("The file is empty. Choose a scan file and upload it.");
  }

  const formats = await formatsOf(files, signal);
  const dicom = files.filter((_, index) => formats[index] === "dicom");

  if (dicom.length > 1) {
    if (dicom.length > MAX_SERIES_FILES) {
      throw new SelectionError(
        `There are ${dicom.length.toLocaleString("en")} DICOM files. The limit is ` +
          `${MAX_SERIES_FILES.toLocaleString("en")}. Choose one series.`,
      );
    }
    const bytes = dicom.reduce((sum, file) => sum + file.size, 0);
    if (zipSize(bytes, dicom.length) > MAX_3D_BYTES) {
      throw new SelectionError(`The series is larger than ${MAX_3D_BYTES / MB} MB. Upload a smaller series.`);
    }
    return { kind: "series", files: dicom, bytes, skipped: files.length - dicom.length };
  }
  if (dicom.length === 1) return oneFile(dicom[0]!, "dicom", files.length - 1);

  const known = files.flatMap((file, index) => {
    const format = formats[index];
    return format ? [{ file, format }] : [];
  });
  if (known.length === 0) {
    throw new SelectionError(
      files.length === 1
        ? `This file type is not supported. ${ACCEPTED}`
        : `None of these files is a supported scan. ${ACCEPTED}`,
    );
  }
  if (known.length > 1) {
    throw new SelectionError("Choose one file, or the DICOM files of one series.");
  }
  return oneFile(known[0]!.file, known[0]!.format, files.length - 1);
}

export const NOT_A_VOLUME =
  "A 3D study takes a DICOM series (its files, folder or a .zip) or a NIfTI file (.nii or .nii.gz).";

/** For one file of a 3D study: something that can hold a volume. One DICOM file is one slice. */
export function checkForStudy(selection: Selection): Selection {
  if (selection.kind === "file" && (is2dFormat(selection.format) || selection.format === "dicom")) {
    throw new SelectionError(NOT_A_VOLUME);
  }
  return selection;
}
