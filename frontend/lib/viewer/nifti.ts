// Reads the two NIfTI files the API serves: the cleaned image (float32) and the mask (uint8).
// Not a general NIfTI reader: our own worker writes these files from scratch (D51, D72), so
// anything else is damage and refused. Both are little-endian, in RAS+ orientation.

export interface Volume {
  /** Voxels along x (to the patient's right), y (to the front) and z (up). x runs fastest. */
  dims: readonly [number, number, number];
  /** Voxel size in mm along the same axes. */
  spacing: readonly [number, number, number];
  data: Float32Array | Uint8Array;
}

/** The text is for the user. */
export class ImageError extends Error {}

const UNREADABLE = "The image could not be read. Upload the scan again.";
const TOO_LARGE = "The scan is too large for the memory this browser has free. Close other tabs and try again.";
const HEADER_BYTES = 348;
const UINT8 = 2;
const FLOAT32 = 16;

interface Header {
  dims: Volume["dims"];
  spacing: Volume["spacing"];
  float: boolean;
  /** Where the voxels start, and how long the whole file must be. */
  offset: number;
  fileBytes: number;
}

function parseHeader(bytes: Uint8Array): Header {
  if (bytes.byteLength < HEADER_BYTES) throw new ImageError(UNREADABLE);
  const header = new DataView(bytes.buffer, bytes.byteOffset, HEADER_BYTES);
  const magic = header.getUint32(344); // "n+1\0"
  if (header.getInt32(0, true) !== HEADER_BYTES || magic !== 0x6e2b3100) throw new ImageError(UNREADABLE);

  const axis = [0, 1, 2] as const;
  const rank = header.getInt16(40, true);
  const size = (i: number) => (i < rank ? header.getInt16(42 + i * 2, true) : 1);
  const dims = axis.map(size) as [number, number, number];
  const spacing = axis.map((i) => Math.abs(header.getFloat32(80 + i * 4, true))) as [number, number, number];
  const type = header.getInt16(70, true);
  const offset = header.getFloat32(108, true);

  const valid =
    (rank === 2 || rank === 3) &&
    dims.every((n) => n >= 1) &&
    spacing.every((mm, i) => i >= rank || (Number.isFinite(mm) && mm > 0)) &&
    (type === FLOAT32 || type === UINT8) &&
    Number.isInteger(offset) &&
    offset >= HEADER_BYTES &&
    offset <= 4096 && // the worker writes no extensions, so the voxels start right away
    offset % 4 === 0;
  if (!valid) throw new ImageError(UNREADABLE);

  const float = type === FLOAT32;
  const fileBytes = offset + dims[0] * dims[1] * dims[2] * (float ? 4 : 1);
  return { dims, spacing, float, offset, fileBytes };
}

function toVolume({ dims, spacing, float, offset, fileBytes }: Header, file: ArrayBuffer): Volume {
  if (file.byteLength !== fileBytes) throw new ImageError(UNREADABLE);
  const count = dims[0] * dims[1] * dims[2];
  const data = float ? new Float32Array(file, offset, count) : new Uint8Array(file, offset, count);
  return { dims, spacing, data };
}

export function parseNifti(file: ArrayBuffer): Volume {
  return toVolume(parseHeader(new Uint8Array(file)), file);
}

/**
 * Unpacks into one buffer of exactly the size the header announces. A volume can be 640 MB, so it
 * is never held twice, and a damaged file cannot unpack to more than it says.
 */
export async function readNiftiGz(file: ArrayBuffer): Promise<Volume> {
  const unpacker = new DecompressionStream("gzip");
  const writer = unpacker.writable.getWriter();
  // Errors surface on the reading side; without these they would also be "unhandled".
  writer.write(new Uint8Array(file)).catch(() => undefined);
  writer.close().catch(() => undefined);
  const reader = unpacker.readable.getReader();

  try {
    let start = new Uint8Array(0);
    while (start.byteLength < HEADER_BYTES) {
      const { done, value } = await reader.read();
      if (done) throw new ImageError(UNREADABLE);
      const longer = new Uint8Array(start.byteLength + value.byteLength);
      longer.set(start);
      longer.set(value, start.byteLength);
      start = longer;
    }
    const header = parseHeader(start);
    let bytes: Uint8Array<ArrayBuffer>;
    try {
      bytes = new Uint8Array(header.fileBytes);
    } catch {
      throw new ImageError(TOO_LARGE);
    }
    let filled = 0;
    const add = (part: Uint8Array) => {
      if (filled + part.byteLength > bytes.byteLength) throw new ImageError(UNREADABLE);
      bytes.set(part, filled);
      filled += part.byteLength;
    };
    add(start);
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      add(value);
    }
    if (filled !== bytes.byteLength) throw new ImageError(UNREADABLE);
    return toVolume(header, bytes.buffer);
  } catch (error) {
    reader.cancel().catch(() => undefined);
    throw error instanceof ImageError ? error : new ImageError(UNREADABLE);
  }
}
