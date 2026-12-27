// One slice for the Report trail (D211): where the measured tumor lies and the place a sentence
// names. Plain functions on arrays, so they are tested without a canvas.

import type { MaskImage } from "./image-2d";
import type { Volume } from "./nifti";
import { CORE, drawGrey, drawMask } from "./render";
import { greySlice, maskSlice, slicePixels, type GreyVolume, type VolumeMask } from "./volume-3d";

/** The named region: the light accent blue of the design system. */
export const REGION_COLOUR = [110, 160, 236] as const;
const REGION_ALPHA = 0.4;

export interface Evidence {
  volume: GreyVolume;
  mask: VolumeMask;
  /** The region map; null when it does not lie on this scan's grid. */
  atlas: (Volume & { data: Uint8Array }) | null;
}

export interface EvidencePicture {
  width: number;
  height: number;
  pixelRatio: number;
  pixels: Uint8ClampedArray<ArrayBuffer>;
  /** 0 is the first. */
  index: number;
  count: number;
  /** Whether any of the measured tumor lies in the region. */
  inside: boolean;
}

/**
 * The axial slice with the most measured tumor inside the region; without any, the one with the most
 * tumor. The tumor core is what is measured, or the whole outline when the mask has no core.
 */
export function evidenceSlice({ mask, atlas }: Evidence, labels: readonly number[]): { index: number; inside: boolean } {
  const { dims, data } = mask.volume;
  const wanted = new Set(labels);
  const perSlice = dims[0] * dims[1];
  let best = { index: 0, count: 0 };
  let bestInside = { index: 0, count: 0 };
  for (let k = 0; k < dims[2]; k += 1) {
    let [count, inside] = [0, 0];
    for (let i = k * perSlice; i < (k + 1) * perSlice; i += 1) {
      if (mask.parts.core ? data[i] !== CORE : !data[i]) continue;
      count += 1;
      if (atlas && wanted.has(atlas.data[i]!)) inside += 1;
    }
    if (count > best.count) best = { index: k, count };
    if (inside > bestInside.count) bestInside = { index: k, count: inside };
  }
  return bestInside.count > 0 ? { index: bestInside.index, inside: true } : { index: best.index, inside: false };
}

export function evidencePicture(evidence: Evidence, labels: readonly number[]): EvidencePicture {
  const { volume, mask, atlas } = evidence;
  const { index, inside } = evidenceSlice(evidence, labels);
  const image = greySlice(volume, "axial", index);
  const { width, height, pixelRatio } = image;
  const pixels = new Uint8ClampedArray(width * height * 4);
  drawGrey(image, image.initial, pixels);

  if (atlas) {
    const wanted = new Set(labels);
    const region = slicePixels(atlas, "axial", index).pixels;
    for (let i = 0; i < region.length; i += 1) {
      if (wanted.has(region[i]!)) blend(pixels, i, REGION_COLOUR, REGION_ALPHA);
    }
  }
  const tumor: MaskImage = maskSlice(mask, "axial", index);
  const layer = new Uint8ClampedArray(pixels.length);
  drawMask(tumor, width, height, layer, mask.parts.core ? { core: true, edema: false } : undefined);
  for (let i = 0; i < width * height; i += 1) {
    // Only the line: the inside must show the region's colour.
    if (layer[i * 4 + 3] === 255) blend(pixels, i, [layer[i * 4]!, layer[i * 4 + 1]!, layer[i * 4 + 2]!], 1);
  }
  return { width, height, pixelRatio, pixels, index, count: volume.dims[2], inside };
}

export function blend(pixels: Uint8ClampedArray, i: number, colour: readonly [number, number, number], alpha: number): void {
  for (let c = 0; c < 3; c += 1) pixels[i * 4 + c] = pixels[i * 4 + c]! * (1 - alpha) + colour[c]! * alpha;
}
