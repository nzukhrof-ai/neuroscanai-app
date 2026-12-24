// A 3D scan cut into slices, in the three planes radiology uses. Every stored volume is in the
// closest RAS+ orientation (D51): x runs to the patient's right, y to the front, z to the head.
// Screen convention (owner's answer, M5): the patient's left is on the right of the screen.

import { greyRange, type GreyImage, type GreyWindow, type MaskImage } from "./image-2d";
import { ImageError, readNiftiGz, type Volume } from "./nifti";
import { CORE, EDEMA, type MaskParts } from "./render";

export const PLANES = ["axial", "coronal", "sagittal"] as const;
export type Plane = (typeof PLANES)[number];

interface PlaneLayout {
  /** The axis the slices are stacked along, and those shown left to right and top to bottom. */
  through: 0 | 1 | 2;
  across: 0 | 1 | 2;
  down: 0 | 1 | 2;
  /** What lies at each edge of the screen. */
  letters: { left: string; right: string; top: string; bottom: string };
}

// Both screen axes run against the voxel axes: the first column shows the highest x (the patient's
// right) or y (the front), the first row the highest y (the front) or z (the head).
export const LAYOUT: Record<Plane, PlaneLayout> = {
  axial: { through: 2, across: 0, down: 1, letters: { left: "R", right: "L", top: "A", bottom: "P" } },
  coronal: { through: 1, across: 0, down: 2, letters: { left: "R", right: "L", top: "S", bottom: "I" } },
  sagittal: { through: 0, across: 1, down: 2, letters: { left: "A", right: "P", top: "S", bottom: "I" } },
};

export function sliceCount(dims: Volume["dims"], plane: Plane): number {
  return dims[LAYOUT[plane].through];
}

/** One slice, row by row from the top left of the screen. */
export function slicePixels<T extends Float32Array | Uint8Array>(
  { dims, spacing, data }: Omit<Volume, "data"> & { data: T },
  plane: Plane,
  index: number,
) {
  const { through, across, down } = LAYOUT[plane];
  const stride = [1, dims[0], dims[0] * dims[1]] as const;
  const width = dims[across];
  const height = dims[down];
  const start = index * stride[through];
  const size = width * height;
  const pixels = (data instanceof Float32Array ? new Float32Array(size) : new Uint8Array(size)) as T;
  let next = 0;
  for (let row = height - 1; row >= 0; row -= 1) {
    let at = start + row * stride[down] + (width - 1) * stride[across];
    for (let column = 0; column < width; column += 1) {
      pixels[next] = data[at]!;
      next += 1;
      at -= stride[across];
    }
  }
  return { width, height, pixels, pixelRatio: spacing[down] / spacing[across] };
}

/** A volume with one range of greys for all its slices, so they can be compared. */
export interface GreyVolume extends Volume {
  min: number;
  max: number;
  initial: GreyWindow;
}

export async function readVolume(file: ArrayBuffer): Promise<GreyVolume> {
  const volume = await readNiftiGz(file);
  return { ...volume, ...greyRange(volume.data) };
}

/** The T2 of a study. It must lie on the T1C's grid, or the outline would be in the wrong place. */
export async function readSecondVolume(file: ArrayBuffer, first: Pick<Volume, "dims">): Promise<GreyVolume> {
  const volume = await readVolume(file);
  if (volume.dims.some((n, i) => n !== first.dims[i])) throw new ImageError("The T2 does not fit the T1C.");
  return volume;
}

export function greySlice(volume: GreyVolume, plane: Plane, index: number): GreyImage {
  const { min, max, initial } = volume;
  return { ...slicePixels(volume, plane, index), min, max, initial };
}

/** Which slices of a plane hold the tumor (0 is the first), and the one where it is largest. */
export interface TumorSlices {
  first: number;
  last: number;
  largest: number;
}

export interface VolumeMask {
  volume: Volume & { data: Uint8Array };
  tumor: Record<Plane, TumorSlices>;
  /** Which labels occur anywhere: 1 (tumor core) and 2 (edema). */
  parts: MaskParts;
}

function tumorSlices(areas: Float64Array): TumorSlices {
  const first = areas.findIndex((area) => area > 0);
  const last = areas.findLastIndex((area) => area > 0);
  const most = areas.reduce((a, b) => Math.max(a, b), 0);
  // Several slices can tie; the middle one of those is closest to the centre.
  const ties = [...areas.keys()].filter((i) => areas[i] === most);
  return { first, last, largest: ties[Math.floor(ties.length / 2)]! };
}

export function volumeMask(volume: Volume, image: Pick<Volume, "dims">): VolumeMask {
  const { dims, data } = volume;
  if (!(data instanceof Uint8Array) || dims.some((n, i) => n !== image.dims[i])) {
    throw new ImageError("The tumor outline does not fit the image.");
  }
  const [x, y, z] = dims.map((n) => new Float64Array(n)) as [Float64Array, Float64Array, Float64Array];
  const parts: MaskParts = { core: false, edema: false };
  let i = 0;
  for (let k = 0; k < dims[2]; k += 1) {
    for (let j = 0; j < dims[1]; j += 1) {
      for (let h = 0; h < dims[0]; h += 1, i += 1) {
        if (data[i] === 0) continue;
        if (data[i] === CORE) parts.core = true;
        else if (data[i] === EDEMA) parts.edema = true;
        x[h]! += 1;
        y[j]! += 1;
        z[k]! += 1;
      }
    }
  }
  if (z.every((area) => area === 0)) throw new ImageError("The tumor outline is empty.");
  return {
    volume: { ...volume, data },
    tumor: { axial: tumorSlices(z), coronal: tumorSlices(y), sagittal: tumorSlices(x) },
    parts,
  };
}

export async function readVolumeMask(file: ArrayBuffer, image: Volume): Promise<VolumeMask> {
  return volumeMask(await readNiftiGz(file), image);
}

export function maskSlice(mask: VolumeMask, plane: Plane, index: number): MaskImage {
  return slicePixels(mask.volume, plane, index).pixels;
}
