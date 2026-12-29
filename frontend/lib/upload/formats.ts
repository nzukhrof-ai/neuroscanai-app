// What kind of file this is, from its first bytes, never from its name. The same checks as the
// backend (backend/app/core/file_types.py), done here first so a wrong or too large file is
// refused before anything is sent. The backend checks everything again and has the last word.

export type ScanFormat = "png" | "jpeg" | "dicom" | "dicom_zip" | "nifti" | "nifti_gz";

export const MB = 1024 * 1024;
// docs/SECURITY.md section 8; the same numbers as the backend.
export const MAX_2D_BYTES = 20 * MB;
const MOST_3D_MB = 500;

/** The limit in MB; a proxy in front of the server may allow less (NEXT_PUBLIC_MAX_3D_UPLOAD_MB, D256). */
export function max3dMb(setting: string | undefined): number {
  const wanted = Number(setting?.trim() || MOST_3D_MB);
  return Number.isInteger(wanted) && wanted >= 1 && wanted <= MOST_3D_MB ? wanted : MOST_3D_MB;
}
export const MAX_3D_BYTES = max3dMb(process.env.NEXT_PUBLIC_MAX_3D_UPLOAD_MB) * MB;
export const MAX_SERIES_FILES = 2000;

/** Enough for every check below: DICOM's marker is at 128, NIfTI-1's at 344. */
export const SNIFF_BYTES = 352;

function hasBytes(head: Uint8Array, offset: number, expected: readonly number[]): boolean {
  return expected.every((value, index) => head[offset + index] === value);
}

/** NIfTI starts with the size of its header, in either byte order. */
function startsWithInt32(head: Uint8Array, value: number): boolean {
  if (head.byteLength < 4) return false;
  const view = new DataView(head.buffer, head.byteOffset, head.byteLength);
  return view.getInt32(0, true) === value || view.getInt32(0, false) === value;
}

export function detectFormat(head: Uint8Array): ScanFormat | null {
  if (hasBytes(head, 0, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])) return "png";
  if (hasBytes(head, 0, [0xff, 0xd8, 0xff])) return "jpeg";
  if (hasBytes(head, 0, [0x50, 0x4b, 0x03, 0x04])) return "dicom_zip";
  if (hasBytes(head, 0, [0x1f, 0x8b, 0x08])) return "nifti_gz";
  if (hasBytes(head, 128, [0x44, 0x49, 0x43, 0x4d])) return "dicom"; // "DICM"
  if (startsWithInt32(head, 348) && hasBytes(head, 344, [0x6e, 0x2b, 0x31, 0x00])) return "nifti"; // "n+1"
  if (startsWithInt32(head, 540) && hasBytes(head, 4, [0x6e, 0x2b, 0x32, 0x00])) return "nifti"; // "n+2"
  return null;
}

export function is2dFormat(format: ScanFormat): boolean {
  return format === "png" || format === "jpeg";
}

const LABELS: Record<ScanFormat, string> = {
  png: "PNG image",
  jpeg: "JPEG image",
  dicom: "DICOM file",
  dicom_zip: "Zip of a DICOM series",
  nifti: "NIfTI volume",
  nifti_gz: "NIfTI volume",
};

export function formatLabel(format: ScanFormat): string {
  return LABELS[format];
}

/** "63.4 MB", with the same megabyte (1024 x 1024 bytes) as the limits. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} ${bytes === 1 ? "byte" : "bytes"}`;
  if (bytes < MB) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / MB).toFixed(1)} MB`;
}
