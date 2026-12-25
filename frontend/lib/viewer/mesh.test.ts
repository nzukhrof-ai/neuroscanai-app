import { gunzipSync } from "node:zlib";

import { describe, expect, it } from "vitest";

import { headMesh } from "@/e2e/support/synthetic-mesh";

import { parseMesh, readMesh } from "./mesh";
import { ImageError } from "./nifti";

const buffer = (bytes: Uint8Array): ArrayBuffer => new Uint8Array(bytes).buffer;
const SIZE = { dims: [40, 48, 20], spacing: [1, 1, 2.5] } as const;

describe("reading the 3D view's model", () => {
  it("gives the parts in millimetres, with the tumor on the patient's left", async () => {
    const mesh = await readMesh(buffer(headMesh(SIZE, "brain")));
    expect(mesh.outlineKind).toBe("brain");
    expect(Object.keys(mesh)).toEqual(["outlineKind", "core", "edema", "outline"]);
    const across = [...mesh.core!.points].filter((_, i) => i % 3 === 0);
    // The middle at (0.5 - 0.65) x 40 mm: x runs to the patient's right, so below 0 is left.
    expect((Math.min(...across) + Math.max(...across)) / 2).toBeCloseTo(-6, 1);
    expect(Math.max(...across) - Math.min(...across)).toBeCloseTo(2 * 0.085 * 40, 1);
  });

  it("refuses anything that does not fit exactly", async () => {
    const good = gunzipSync(headMesh(SIZE, "head"));
    expect(parseMesh(buffer(good)).outlineKind).toBe("head");
    const wrongPoint = Buffer.from(good);
    wrongPoint.writeUInt32LE(0xffffff, good.length - 4);
    for (const bad of [good.subarray(0, -4), Buffer.concat([good, Buffer.alloc(4)]), wrongPoint]) {
      expect(() => parseMesh(buffer(bad))).toThrow();
    }
    await expect(readMesh(buffer(good))).rejects.toThrow(ImageError); // not gzip
  });
});
