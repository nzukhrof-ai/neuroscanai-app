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
const HEADER_BYTES = 348;
const UINT8 = 2;
const FLOAT32 = 16;

async function gunzip(file: ArrayBuffer): Promise<ArrayBuffer> {
  const unpacker = new DecompressionStream("gzip");
  const writer = unpacker.writable.getWriter();
  // Errors surface on the reading side; without these they would also be "unhandled".
  writer.write(new Uint8Array(file)).catch(() => undefined);
  writer.close().catch(() => undefined);
  return new Response(unpacker.readable).arrayBuffer();
}

export async function readNiftiGz(file: ArrayBuffer): Promise<Volume> {
  let bytes: ArrayBuffer;
  try {
    bytes = await gunzip(file);
  } catch {
    throw new ImageError(UNREADABLE);
  }
  return parseNifti(bytes);
}

export function parseNifti(bytes: ArrayBuffer): Volume {
  if (bytes.byteLength < HEADER_BYTES) throw new ImageError(UNREADABLE);
  const header = new DataView(bytes, 0, HEADER_BYTES);
  const magic = header.getUint32(344); // "n+1\0"
  if (header.getInt32(0, true) !== HEADER_BYTES || magic !== 0x6e2b3100) throw new ImageError(UNREADABLE);

  const axis = [0, 1, 2] as const;
  const rank = header.getInt16(40, true);
  const size = (i: number) => (i < rank ? header.getInt16(42 + i * 2, true) : 1);
  const dims = axis.map(size) as [number, number, number];
  const spacing = axis.map((i) => Math.abs(header.getFloat32(80 + i * 4, true))) as [number, number, number];
  const type = header.getInt16(70, true);
  const offset = header.getFloat32(108, true);
  const count = dims[0] * dims[1] * dims[2];
  const voxelBytes = type === FLOAT32 ? 4 : 1;

  const valid =
    (rank === 2 || rank === 3) &&
    dims.every((n) => n >= 1) &&
    spacing.every((mm, i) => i >= rank || (Number.isFinite(mm) && mm > 0)) &&
    (type === FLOAT32 || type === UINT8) &&
    Number.isInteger(offset) &&
    offset >= HEADER_BYTES &&
    offset % 4 === 0 &&
    bytes.byteLength === offset + count * voxelBytes;
  if (!valid) throw new ImageError(UNREADABLE);

  return {
    dims,
    spacing,
    data: type === FLOAT32 ? new Float32Array(bytes, offset, count) : new Uint8Array(bytes, offset, count),
  };
}
