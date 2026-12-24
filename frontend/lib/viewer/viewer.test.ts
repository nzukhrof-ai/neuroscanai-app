import { gzipSync } from "node:zlib";

import { describe, expect, it } from "vitest";

import { nifti, niftiGz, pngMask } from "@/e2e/support/synthetic-images";

import { greyImage, maskPixels, singleSlice } from "./image-2d";
import { ImageError, parseNifti, readNiftiGz, type Volume } from "./nifti";
import { drawGrey, drawMask, EDEMA_COLOUR, fitSize, limitView, limitWindow, MASK_COLOUR, windowLimits, zoomAt } from "./render";

const buffer = (bytes: Buffer): ArrayBuffer => new Uint8Array(bytes).buffer;
const volume = (data: number[], dims: Volume["dims"], spacing: Volume["spacing"] = [1, 1, 1]) => ({
  dims,
  spacing,
  data: new Uint8Array(data),
});

describe("reading the API's NIfTI files", () => {
  it("unpacks an image and a mask", async () => {
    const image = await readNiftiGz(buffer(niftiGz(new Float32Array([1.5, -2, 3, 4, 5, 6]), [3, 2, 1], [0.5, 2, 5])));
    expect(image.dims).toEqual([3, 2, 1]);
    expect(image.spacing).toEqual([0.5, 2, 5]);
    expect([...image.data]).toEqual([1.5, -2, 3, 4, 5, 6]);
    const mask = await readNiftiGz(buffer(niftiGz(new Uint8Array([0, 1]), [2, 1, 1])));
    expect([...mask.data]).toEqual([0, 1]);
  });

  it("refuses anything damaged: cut off, too long, another type, not a NIfTI", async () => {
    const good = nifti(new Uint8Array([0, 1, 1, 0]), [2, 2, 1]);
    const changed = (change: (file: Buffer) => void) => {
      const file = Buffer.from(good);
      change(file);
      return file;
    };
    const bad = [
      good.subarray(0, good.length - 1),
      Buffer.concat([good, Buffer.alloc(1)]),
      good.subarray(0, 100),
      changed((file) => file.writeInt16LE(4, 70)), // int16 voxels
      changed((file) => file.writeInt16LE(-2, 42)), // a negative size
      changed((file) => file.writeFloatLE(Number.NaN, 80)), // no pixel size
      changed((file) => file.write("ni1\0", 344, "latin1")),
    ];
    for (const file of bad) expect(() => parseNifti(buffer(file))).toThrow(ImageError);
    const packed = niftiGz(new Uint8Array(1000), [10, 100, 1]);
    await expect(readNiftiGz(buffer(packed.subarray(0, packed.length - 12)))).rejects.toThrow(ImageError);
    await expect(readNiftiGz(buffer(Buffer.from("not gzip")))).rejects.toThrow(ImageError);
    // More or fewer voxels than the header says, found while unpacking.
    for (const file of bad) await expect(readNiftiGz(buffer(gzipSync(file)))).rejects.toThrow(ImageError);
  });
});

describe("a slice as radiology shows it", () => {
  // Voxel values say where they are; x runs to the patient's right, y to the front, z up.
  it("axial: the patient's right on the left of the screen, front at the top", () => {
    const picture = singleSlice(volume([1, 2, 3, 4, 5, 6], [3, 2, 1], [2, 3, 9]));
    expect(picture).toMatchObject({ width: 3, height: 2, pixelRatio: 1.5 });
    expect([...picture.pixels]).toEqual([6, 5, 4, 3, 2, 1]);
  });

  it("coronal: head at the top; sagittal: face to the left", () => {
    expect(singleSlice(volume([1, 2, 3, 4], [2, 1, 2])).pixels).toEqual(new Uint8Array([4, 3, 2, 1]));
    const sagittal = singleSlice(volume([1, 2, 3, 4, 5, 6], [1, 3, 2], [9, 1, 2]));
    expect(sagittal).toMatchObject({ width: 3, height: 2, pixelRatio: 2 });
    expect([...sagittal.pixels]).toEqual([6, 5, 4, 3, 2, 1]);
  });

  it("refuses a volume with more than one slice", () => {
    expect(() => singleSlice(volume([1, 2, 3, 4, 5, 6, 7, 8], [2, 2, 2]))).toThrow(ImageError);
  });
});

describe("the mask lies on the image", () => {
  const image = { width: 3, height: 2 };
  const drawn = new Uint8Array([0, 0, 1, 1, 0, 0]); // top right, bottom left

  it("for a PNG, whose mask has rows and columns swapped (D72)", async () => {
    const mask = await readNiftiGz(buffer(pngMask(drawn, 3, 2)));
    expect([...maskPixels(mask, true, image)]).toEqual([...drawn]);
  });

  it("for a DICOM slice, turned the same way as its image", () => {
    expect([...maskPixels(volume([0, 0, 1, 1, 0, 0], [3, 2, 1]), false, image)]).toEqual([...drawn]);
  });

  it("is refused when its size is another one", () => {
    expect(() => maskPixels(volume([0, 1, 0, 1, 0, 1], [3, 2, 1]), true, image)).toThrow(/does not fit/);
    expect(() => maskPixels(volume([0, 1, 0, 1], [2, 2, 1]), false, image)).toThrow(/does not fit/);
  });
});

describe("window and level", () => {
  const picture = { width: 4, height: 1, pixels: new Float32Array([0, 100, 200, 300]), pixelRatio: 1 };

  it("turns values into greys, black below and white above the window", () => {
    const out = new Uint8ClampedArray(16);
    drawGrey(greyImage(picture), { width: 200, level: 150 }, out);
    expect([out[0], out[4], out[8], out[12]]).toEqual([0, 64, 191, 255]);
    expect(out[3]).toBe(255);
  });

  it("starts without the brightest 1 % (or with the range asked for)", () => {
    const pixels = new Float32Array(1000).map((_, i) => i % 100);
    pixels[0] = 50_000; // one bright dot must not make the rest black
    const { initial, max } = greyImage({ width: 1000, height: 1, pixels, pixelRatio: 1 });
    expect(max).toBe(50_000);
    expect(initial.width).toBeLessThan(110);
    expect(greyImage(picture, [0, 255]).initial).toEqual({ width: 255, level: 127.5 });
  });

  it("an image without contrast still has a usable window", () => {
    const flat = greyImage({ ...picture, pixels: new Float32Array(4) });
    expect(flat.initial.width).toBe(1);
  });

  it("stays within the image's range", () => {
    const image = greyImage(picture, [0, 300]);
    expect(windowLimits(image)).toEqual({ low: 0, high: 300, range: 300, step: 1 });
    expect(limitWindow({ width: -5, level: 900 }, image)).toEqual({ width: 1, level: 300 });
  });
});

it("draws the tumor with a solid edge and a fainter inside, and nothing elsewhere", () => {
  const mask = new Uint8Array(25);
  for (const row of [1, 2, 3]) for (const column of [1, 2, 3]) mask[row * 5 + column] = 1;
  const out = new Uint8ClampedArray(100);
  drawMask(mask, 5, 5, out);
  const alpha = (row: number, column: number) => out[(row * 5 + column) * 4 + 3]!;
  expect([alpha(0, 0), alpha(1, 1), alpha(3, 2)]).toEqual([0, 255, 255]);
  expect(alpha(2, 2)).toBeGreaterThan(0);
  expect(alpha(2, 2)).toBeLessThan(255);
  expect([...out.slice(24, 27)]).toEqual([...MASK_COLOUR]);
});

it("draws tumor core and edema in two colours, with one line between them, and each alone", () => {
  // 7 x 7: a 5 x 5 tumor, its middle 3 x 3 the core (1), the rest edema (2).
  const mask = new Uint8Array(49);
  for (let row = 1; row <= 5; row += 1)
    for (let column = 1; column <= 5; column += 1)
      mask[row * 7 + column] = row >= 2 && row <= 4 && column >= 2 && column <= 4 ? 1 : 2;
  const draw = (core: boolean, edema: boolean) => {
    const out = new Uint8ClampedArray(196);
    drawMask(mask, 7, 7, out, { core, edema });
    return (row: number, column: number) => [...out.slice((row * 7 + column) * 4, (row * 7 + column) * 4 + 4)];
  };
  const both = draw(true, true);
  expect(both(1, 1)).toEqual([...EDEMA_COLOUR, 255]);
  expect(both(2, 3)).toEqual([...MASK_COLOUR, 255]); // the line between the two is the core's
  expect(both(3, 3).slice(0, 3)).toEqual([...MASK_COLOUR]);
  expect(both(3, 3)[3]).toBeLessThan(255);
  expect(both(0, 0)[3]).toBe(0);
  expect(draw(true, false)(1, 3)[3]).toBe(0);
  expect(draw(true, false)(2, 2)).toEqual([...MASK_COLOUR, 255]);
  expect(draw(false, true)(3, 3)[3]).toBe(0);
  expect(draw(false, true)(1, 3)).toEqual([...EDEMA_COLOUR, 255]);
  expect(draw(false, false)(2, 2)[3]).toBe(0);
});

describe("zoom and position", () => {
  const room = { width: 400, height: 200 };
  const fit = fitSize({ width: 100, height: 50, pixelRatio: 2 }, room); // square on screen

  it("fits the whole image, with its real proportions", () => {
    expect(fit).toEqual({ width: 200, height: 200 });
  });

  it("keeps the spot under the pointer in place", () => {
    const at = { x: 40, y: -30 };
    const before = { zoom: 4, x: 10, y: 20 };
    const after = zoomAt(before, 1.5, at, fit, room);
    expect(after.zoom).toBe(6);
    expect((at.x - after.x) / after.zoom).toBeCloseTo((at.x - before.x) / before.zoom);
    expect((at.y - after.y) / after.zoom).toBeCloseTo((at.y - before.y) / before.zoom);
  });

  it("limits the zoom and never lets the image leave the viewer", () => {
    expect(limitView({ zoom: 0.1, x: 50, y: 50 }, fit, room)).toEqual({ zoom: 1, x: 0, y: 0 });
    expect(limitView({ zoom: 99, x: 0, y: 0 }, fit, room).zoom).toBe(16);
    expect(limitView({ zoom: 3, x: 9999, y: -9999 }, fit, room)).toEqual({ zoom: 3, x: 100, y: -200 });
  });
});
