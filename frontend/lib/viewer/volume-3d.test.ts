import { describe, expect, it } from "vitest";

import { headVolume, TUMOR_3D } from "@/e2e/support/synthetic-images";

import { ImageError, type Volume } from "./nifti";
import { LAYOUT, maskSlice, PLANES, sliceCount, slicePixels, volumeMask } from "./volume-3d";

// 2 x 3 x 4 voxels; each value says where it is: x + 10 y + 100 z (x right, y front, z up).
const dims = [2, 3, 4] as const;
const places = Float32Array.from({ length: 24 }, (_, i) => (i % 2) + 10 * (Math.floor(i / 2) % 3) + 100 * Math.floor(i / 6));
const volume = { dims, spacing: [1, 2, 5] as const, data: places };

describe("slices of a volume", () => {
  it("axial: the patient's right on the left of the screen, the front at the top", () => {
    const slice = slicePixels(volume, "axial", 3);
    expect(slice).toMatchObject({ width: 2, height: 3, pixelRatio: 2 });
    expect([...slice.pixels]).toEqual([321, 320, 311, 310, 301, 300]);
  });

  it("coronal: the patient's right on the left, the head at the top", () => {
    const slice = slicePixels(volume, "coronal", 1);
    expect(slice).toMatchObject({ width: 2, height: 4, pixelRatio: 5 });
    expect([...slice.pixels]).toEqual([311, 310, 211, 210, 111, 110, 11, 10]);
  });

  it("sagittal: the front on the left, the head at the top", () => {
    const slice = slicePixels(volume, "sagittal", 1);
    expect(slice).toMatchObject({ width: 3, height: 4, pixelRatio: 2.5 });
    expect([...slice.pixels]).toEqual([321, 311, 301, 221, 211, 201, 121, 111, 101, 21, 11, 1]);
  });

  it("the letters agree with the voxels at each edge", () => {
    // The voxel axes' far ends are right, front and head (RAS+).
    const ends = [["R", "L"], ["A", "P"], ["S", "I"]] as const;
    for (const plane of PLANES) {
      const { across, down, letters } = LAYOUT[plane];
      const { pixels, width, height } = slicePixels(volume, plane, 0);
      const along = (axis: number, value: number) => Math.floor(value / 10 ** axis) % 10;
      expect(along(across, pixels[0]!) > along(across, pixels[width - 1]!)).toBe(true);
      expect(along(down, pixels[0]!) > along(down, pixels[width * (height - 1)]!)).toBe(true);
      expect([letters.left, letters.right]).toEqual(ends[across]);
      expect([letters.top, letters.bottom]).toEqual(ends[down]);
    }
  });
});

describe("the tumor in a volume", () => {
  const mask = (voxels: number[], size: Volume["dims"] = dims) => {
    const data = new Uint8Array(size[0] * size[1] * size[2]);
    for (const i of voxels) data[i] = 1;
    return { dims: size, spacing: [1, 1, 1] as const, data };
  };

  it("finds its slices and the one where it is largest, in every plane", () => {
    const { tumor } = volumeMask(mask([8, 14, 15, 16, 20]), volume); // z 1 to 3, most on 2
    expect(tumor.axial).toEqual({ first: 1, last: 3, largest: 2 });
    expect(tumor.coronal).toEqual({ first: 1, last: 2, largest: 1 });
    expect(tumor.sagittal).toEqual({ first: 0, last: 1, largest: 0 });
  });

  it("with equal slices it takes the middle one", () => {
    expect(volumeMask(mask([0, 6, 12]), volume).tumor.axial.largest).toBe(1);
  });

  it("refuses an empty mask, another size and another type", () => {
    expect(() => volumeMask(mask([]), volume)).toThrow(/empty/);
    expect(() => volumeMask(mask([0], [3, 2, 4]), volume)).toThrow(/does not fit/);
    expect(() => volumeMask(volume, volume)).toThrow(ImageError);
  });

  it("a tumor on the patient's left is on the right of the screen", () => {
    const size = { dims: [40, 48, 20], spacing: [1, 1, 2.5] } as const;
    const data = headVolume(size).mask;
    const found = volumeMask({ ...size, data }, size);
    for (const plane of PLANES) {
      const index = found.tumor[plane].largest;
      const { through, across, down } = LAYOUT[plane];
      const pixels = maskSlice(found, plane, index);
      const width = size.dims[across];
      let [x, y, count] = [0, 0, 0];
      pixels.forEach((value, i) => {
        if (value === 0) return;
        x += ((i % width) + 0.5) / width;
        y += (Math.floor(i / width) + 0.5) / size.dims[down];
        count += 1;
      });
      expect(x / count).toBeCloseTo(TUMOR_3D[across], 1);
      expect(y / count).toBeCloseTo(TUMOR_3D[down], 1);
      expect(1 - (index + 0.5) / sliceCount(size.dims, plane)).toBeCloseTo(TUMOR_3D[through], 1);
    }
  });
});
