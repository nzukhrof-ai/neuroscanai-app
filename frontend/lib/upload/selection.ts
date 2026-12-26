// Turns what the user chose (one file, several, or a folder) into one upload, or explains why not.
// Only the first bytes of each file are read. Nothing is sent.

import {
  commonTop,
  fromFolder,
  matchFiles,
  matchFolders,
  neverAScan,
  pathOf,
  type Sequence,
} from "./case-files";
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
  | { kind: "series"; files: File[]; bytes: number; skipped: number; folder?: string };

/** The files of a folder, when their names do not settle which one to use: the user picks one. */
export interface Choice {
  message: string;
  files: File[];
}

/** What a choice of files gave for one box: exactly one of the three. */
export interface Found {
  selection: Selection | null;
  choice: Choice | null;
  problem: string | null;
}
const NOTHING: Found = { selection: null, choice: null, problem: null };
const LABEL: Record<Sequence, string> = { t1c: "T1C", t2: "T2" };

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

const NOT_SUPPORTED = `This file type is not supported. ${ACCEPTED}`;
const NONE_SUPPORTED = `None of these files is a supported scan. ${ACCEPTED}`;

function seriesOf(files: File[], skipped: number, folder?: string): Selection {
  if (files.length > MAX_SERIES_FILES) {
    throw new SelectionError(
      `There are ${files.length.toLocaleString("en")} DICOM files. The limit is ` +
        `${MAX_SERIES_FILES.toLocaleString("en")}. Choose one series.`,
    );
  }
  const bytes = files.reduce((sum, file) => sum + file.size, 0);
  if (zipSize(bytes, files.length) > MAX_3D_BYTES) {
    throw new SelectionError(`The series is larger than ${MAX_3D_BYTES / MB} MB. Upload a smaller series.`);
  }
  return { kind: "series", files, bytes, skipped, folder };
}

/** The DICOM slices, and the files that can each hold a volume (NIfTI, or a zip of a series). */
async function sortFiles(files: readonly File[], signal?: AbortSignal) {
  if (files.length === 0) throw new SelectionError(NO_FILES);
  if (files.length > MAX_CHOSEN_FILES) throw new SelectionError(TOO_MANY_CHOSEN);
  const possible = files.filter((file) => !neverAScan(file));
  const formats = await formatsOf(possible, signal);
  const dicom = possible.filter((_, index) => formats[index] === "dicom");
  const volumes = possible.flatMap((file, index) => {
    const format = formats[index];
    return format && format !== "dicom" && !is2dFormat(format) ? [{ file, format }] : [];
  });
  return { dicom, volumes };
}

/** One file the user pointed at: used whatever its name says. */
export async function inspectOne(file: File, signal?: AbortSignal): Promise<Selection> {
  if (file.size === 0) throw new SelectionError("The file is empty. Choose a scan file and upload it.");
  const [format] = await formatsOf([file], signal);
  if (!format) throw new SelectionError(NOT_SUPPORTED);
  if (is2dFormat(format) || format === "dicom") throw new SelectionError(NOT_A_VOLUME); // one DICOM file is one slice
  return oneFile(file, format, 0);
}

/**
 * For the T1C or the T2 box: one file, the DICOM files of one series, or a folder. In a folder the
 * NIfTI file is found by its name; when none or several fit, the user picks from a list (D194).
 */
export async function inspectFiles(
  which: Sequence,
  files: readonly File[],
  signal?: AbortSignal,
): Promise<Found> {
  const folder = fromFolder(files);
  if (files.length === 1 && !folder) return { ...NOTHING, selection: await inspectOne(files[0]!, signal) };

  const { dicom, volumes } = await sortFiles(files, signal);
  if (dicom.length > 1) {
    // A folder of a whole examination: only the series in the folder named after this box.
    const named = [...matchFolders(which, dicom).values()];
    const series = named.length === 1 && named[0]!.length > 1 ? named[0]! : dicom;
    return { ...NOTHING, selection: seriesOf(series, files.length - series.length) };
  }
  if (volumes.length === 0) throw new SelectionError(dicom.length === 1 ? NOT_A_VOLUME : NONE_SUPPORTED);

  const formatOfFile = new Map(volumes.map(({ file, format }) => [file, format]));
  const all = [...formatOfFile.keys()];
  const fitting = !folder && all.length === 1 ? all : matchFiles(all)[which];
  if (fitting.length === 1) {
    const [file] = fitting;
    return { ...NOTHING, selection: oneFile(file!, formatOfFile.get(file!)!, files.length - 1) };
  }
  const name = LABEL[which];
  const message =
    fitting.length > 1
      ? `Several files here are named ${name}. Pick the one to use.`
      : `No file name here says ${name}. Pick the ${name} file.`;
  return { ...NOTHING, choice: { message, files: all } };
}

/** For a whole case folder: the T1C and the T2, each found by name, or why it was not (D194). */
export async function inspectCase(
  files: readonly File[],
  signal?: AbortSignal,
): Promise<Record<Sequence, Found>> {
  const { dicom, volumes } = await sortFiles(files, signal);
  const formatOfFile = new Map(volumes.map(({ file, format }) => [file, format]));
  const matched = matchFiles([...formatOfFile.keys()]);

  function find(which: Sequence): Found {
    const name = LABEL[which];
    const fitting = matched[which];
    const folders = [...matchFolders(which, dicom)].filter(([, slices]) => slices.length > 1);
    const count = fitting.length + folders.length;
    if (count === 0) {
      return { ...NOTHING, problem: `This folder has no ${name} file. Choose the ${name} file yourself.` };
    }
    try {
      if (count === 1) {
        const [file] = fitting;
        if (file) return { ...NOTHING, selection: oneFile(file, formatOfFile.get(file)!, 0) };
        const [folder, slices] = folders[0]!;
        return { ...NOTHING, selection: seriesOf(slices, 0, folder.slice(folder.lastIndexOf("/") + 1)) };
      }
    } catch (error) {
      if (error instanceof SelectionError) return { ...NOTHING, problem: error.message };
      throw error;
    }
    // Several in one folder are versions of one examination. In several folders they may be several patients.
    const places = new Set(fitting.map((file) => pathOf(file).slice(0, -file.name.length)));
    if (folders.length === 0 && places.size === 1) {
      return { ...NOTHING, choice: { message: `Several files here are named ${name}. Pick the one to use.`, files: fitting } };
    }
    return { ...NOTHING, problem: `This folder has more than one ${name}. Choose the folder of one case.` };
  }
  return { t1c: find("t1c"), t2: find("t2") };
}

/**
 * For a case folder or one zip: the T1C and the T2 when their names say which they are. DICOM files
 * whose names do not are sent as one examination, and the user picks from the list the server makes
 * of its series (D227).
 */
export async function inspectExamination(
  files: readonly File[],
  signal?: AbortSignal,
): Promise<{ whole: Selection } | Record<Sequence, Found>> {
  const { dicom, volumes } = await sortFiles(files, signal);
  const [only] = volumes;
  if (volumes.length === 1 && dicom.length === 0 && only!.format === "dicom_zip") {
    return { whole: oneFile(only!.file, only!.format, files.length - 1) };
  }
  const found = await inspectCase(files, signal);
  const settled = found.t1c.selection !== null && found.t2.selection !== null;
  if (settled || volumes.length > 0 || dicom.length < 2) return found;
  return { whole: seriesOf(dicom, files.length - dicom.length) };
}

/** How the files of a list are told apart: their place in the folder, without the folder's own name. */
export function namesInFolder(files: readonly File[]): string[] {
  const top = commonTop(files);
  return files.map((file) => pathOf(file).slice(top.length));
}

export const NOT_A_VOLUME =
  "A 3D study takes a DICOM series (its files, folder or a .zip) or a NIfTI file (.nii or .nii.gz).";
