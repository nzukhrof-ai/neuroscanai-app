import { expect, it } from "vitest";

import { headStudy, headVolume } from "@/e2e/support/synthetic-images";

import { greyImage, greyRange } from "./image-2d";
import { EDEMA_COLOUR, MASK_COLOUR } from "./render";
import { imagePicture, slicePicture } from "./slice-picture";
import { volumeMask, type GreyVolume } from "./volume-3d";

const size = { dims: [40, 48, 26], spacing: [4.5, 4.5, 7] } as const;
const { image } = headVolume(size);
const volume: GreyVolume = { ...size, data: image, ...greyRange(image) };
const labels = headStudy(size).labels;
const mask = volumeMask({ ...size, data: labels }, volume);

const holds = (pixels: Uint8ClampedArray, colour: readonly number[]) => {
  for (let i = 0; i < pixels.length; i += 4) if (colour.every((value, c) => pixels[i + c] === value)) return true;
  return false;
};

it("shows the slice where the tumor is largest, with the core and the edema in their colours", () => {
  for (const plane of ["axial", "sagittal"] as const) {
    const picture = slicePicture(volume, mask, plane, true);
    expect(picture.index).toBe(mask.tumor[plane].largest);
    expect(holds(picture.pixels, MASK_COLOUR), plane).toBe(true);
    expect(holds(picture.pixels, EDEMA_COLOUR), plane).toBe(true);
  }
  expect(slicePicture(volume, mask, "axial", true)).toMatchObject({ width: 40, height: 48, count: 26 });
  expect(slicePicture(volume, mask, "sagittal", true)).toMatchObject({ width: 48, height: 26, count: 40 });
});

it("shows the middle slice in greys only when there is no outline", () => {
  const picture = slicePicture(volume, null, "axial", true);
  expect(picture.index).toBe(13);
  for (let i = 0; i < picture.pixels.length; i += 4) {
    expect(picture.pixels[i]).toBe(picture.pixels[i + 1]);
    expect(picture.pixels[i]).toBe(picture.pixels[i + 2]);
  }
});

it("draws only the line for a small picture, and says which parts are in it", () => {
  const plain = slicePicture(volume, null, "axial", true);
  const line = slicePicture(volume, mask, "axial", true, false);
  const filled = slicePicture(volume, mask, "axial", true);
  expect(line.shown).toEqual({ core: true, edema: true });
  expect(plain.shown).toEqual({ core: false, edema: false });
  const coloured = (pixels: Uint8ClampedArray) => {
    let count = 0;
    for (let i = 0; i < pixels.length; i += 4) if (pixels[i] !== pixels[i + 2]) count += 1;
    return count;
  };
  expect(coloured(line.pixels)).toBeGreaterThan(0);
  expect(coloured(line.pixels)).toBeLessThan(coloured(filled.pixels));
});

it("draws a 2D image with and without its outline", () => {
  const picture = greyImage({ width: 6, height: 6, pixelRatio: 1, pixels: Float32Array.from({ length: 36 }, (_, i) => i) });
  const outline = Uint8Array.from({ length: 36 }, (_, i) => (i === 14 ? 1 : 0));
  expect(holds(imagePicture(picture, outline).pixels, MASK_COLOUR)).toBe(true);
  expect(imagePicture(picture, outline).shown).toEqual({ core: true, edema: false });
  expect(holds(imagePicture(picture, null).pixels, MASK_COLOUR)).toBe(false);
});
