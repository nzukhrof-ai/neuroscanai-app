// One slice with the tumor outline, ready to put on a canvas (the dashboard, D231). Plain functions
// on arrays, so they are tested without a canvas.

import { blend } from "./evidence";
import { drawGrey, drawMask } from "./render";
import { greySlice, maskSlice, sliceCount, type GreyVolume, type Plane, type VolumeMask } from "./volume-3d";

export interface SlicePicture {
  width: number;
  height: number;
  pixelRatio: number;
  pixels: Uint8ClampedArray<ArrayBuffer>;
  /** 0 is the first. */
  index: number;
  count: number;
}

/** The slice where the tumor is largest, as the result page opens it; the middle one without an outline. */
export function slicePicture(volume: GreyVolume, mask: VolumeMask | null, plane: Plane, divided: boolean): SlicePicture {
  const count = sliceCount(volume.dims, plane);
  const index = mask ? mask.tumor[plane].largest : Math.floor(count / 2);
  const image = greySlice(volume, plane, index);
  const { width, height, pixelRatio } = image;
  const pixels = new Uint8ClampedArray(width * height * 4);
  drawGrey(image, image.initial, pixels);
  if (mask) {
    const layer = new Uint8ClampedArray(pixels.length);
    drawMask(maskSlice(mask, plane, index), width, height, layer, divided ? mask.parts : undefined);
    for (let i = 0; i < width * height; i += 1) {
      const alpha = layer[i * 4 + 3]! / 255;
      if (alpha > 0) blend(pixels, i, [layer[i * 4]!, layer[i * 4 + 1]!, layer[i * 4 + 2]!], alpha);
    }
  }
  return { width, height, pixelRatio, pixels, index, count };
}
