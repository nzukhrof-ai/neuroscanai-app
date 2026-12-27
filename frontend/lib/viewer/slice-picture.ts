// One slice or image with the tumor outline, ready to put on a canvas (the dashboard, D231; the key
// image of a report, D234). Plain functions on arrays, so they are tested without a canvas.

import { blend } from "./evidence";
import type { GreyImage, MaskImage } from "./image-2d";
import { CORE, drawGrey, drawMask, EDEMA, type MaskParts } from "./render";
import { greySlice, maskSlice, sliceCount, type GreyVolume, type Plane, type VolumeMask } from "./volume-3d";

export interface OutlinedPicture {
  width: number;
  height: number;
  pixelRatio: number;
  pixels: Uint8ClampedArray<ArrayBuffer>;
  /** Which outline is in this very picture. An outline that is not divided into parts is `core`. */
  shown: MaskParts;
}

export interface SlicePicture extends OutlinedPicture {
  /** 0 is the first. */
  index: number;
  count: number;
}

/** `filled` false: only the line, so that what is inside it can be seen in a small picture. */
function outlined(image: GreyImage, mask: MaskImage | null, parts: MaskParts | undefined, filled: boolean): OutlinedPicture {
  const { width, height, pixelRatio } = image;
  const pixels = new Uint8ClampedArray(width * height * 4);
  drawGrey(image, image.initial, pixels);
  if (!mask) return { width, height, pixelRatio, pixels, shown: { core: false, edema: false } };
  const layer = new Uint8ClampedArray(pixels.length);
  drawMask(mask, width, height, layer, parts);
  for (let i = 0; i < width * height; i += 1) {
    const alpha = layer[i * 4 + 3]! / 255;
    if (alpha === 1 || (filled && alpha > 0)) {
      blend(pixels, i, [layer[i * 4]!, layer[i * 4 + 1]!, layer[i * 4 + 2]!], alpha);
    }
  }
  const shown = parts
    ? { core: parts.core && mask.includes(CORE), edema: parts.edema && mask.includes(EDEMA) }
    : { core: mask.some((label) => label !== 0), edema: false };
  return { width, height, pixelRatio, pixels, shown };
}

/** The slice where the tumor is largest, as the result page opens it; the middle one without an outline. */
export function slicePicture(
  volume: GreyVolume,
  mask: VolumeMask | null,
  plane: Plane,
  divided: boolean,
  filled = true,
): SlicePicture {
  const count = sliceCount(volume.dims, plane);
  const index = mask ? mask.tumor[plane].largest : Math.floor(count / 2);
  const slice = mask ? maskSlice(mask, plane, index) : null;
  return { ...outlined(greySlice(volume, plane, index), slice, divided ? mask?.parts : undefined, filled), index, count };
}

/** A 2D image with the line of its outline. */
export function imagePicture(image: GreyImage, mask: MaskImage | null): OutlinedPicture {
  return outlined(image, mask, undefined, false);
}
