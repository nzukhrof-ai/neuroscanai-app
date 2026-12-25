import { describe, expect, it } from "vitest";

import { evidencePicture, evidenceSlice, REGION_COLOUR, type Evidence } from "./evidence";
import { volumeMask } from "./volume-3d";

const dims = [4, 4, 3] as const;
const spacing = [1, 1, 2] as const;
const at = (x: number, y: number, z: number) => x + 4 * (y + 4 * z);

function evidence(tumor: [number, number][], regions: [number, number][]): Evidence {
  const mask = new Uint8Array(48);
  const atlas = new Uint8Array(48);
  for (const [i, label] of tumor) mask[i] = label;
  for (const [i, label] of regions) atlas[i] = label;
  return {
    volume: { dims, spacing, data: new Float32Array(48).fill(50), min: 0, max: 100, initial: { width: 100, level: 50 } },
    mask: volumeMask({ dims, spacing, data: mask }, { dims }),
    atlas: { dims, spacing, data: atlas },
  };
}

describe("the evidence slice", () => {
  const core: [number, number][] = [
    [at(1, 1, 0), 1],
    [at(2, 1, 0), 1],
    [at(1, 1, 1), 1],
    [at(3, 3, 2), 2], // edema only
    [at(2, 3, 2), 2],
    [at(1, 3, 2), 2],
  ];

  it("is the one with the most measured tumor in the named region", () => {
    const one = evidence(core, [[at(1, 1, 1), 11]]);
    expect(evidenceSlice(one, [11])).toEqual({ index: 1, inside: true });
  });

  it("is where the tumor core is largest when none of it is in the region", () => {
    const one = evidence(core, [[at(0, 0, 2), 12]]);
    expect(evidenceSlice(one, [12])).toEqual({ index: 0, inside: false }); // not the edema's slice
    expect(evidencePicture(one, [12])).toMatchObject({ width: 4, height: 4, index: 0, count: 3, inside: false });
  });

  it("colours the region and draws the outline over it, the patient's left on the right", () => {
    const one = evidence([[at(0, 3, 0), 1]], [[at(3, 3, 0), 12]]);
    const { pixels } = evidencePicture(one, [12]);
    const pixel = (i: number) => [...pixels.slice(i * 4, i * 4 + 3)];
    expect(pixel(3)).toEqual([34, 211, 238]); // x = 0, the patient's left, is the last column
    const [red, , blue] = pixel(0);
    expect(blue! - red!).toBeCloseTo((REGION_COLOUR[2] - REGION_COLOUR[0]) * 0.4, -1);
    expect(new Set(pixel(5)).size).toBe(1); // grey everywhere else
  });

  it("shows the outline alone when the map does not fit the scan", () => {
    const one = { ...evidence(core, []), atlas: null };
    expect(evidenceSlice(one, [11])).toEqual({ index: 0, inside: false });
  });
});
