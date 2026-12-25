import { gzipSync } from "node:zlib";

import { TUMOR_3D, type HeadSize } from "./synthetic-images";

// The 3D view's model of the drawn head, in the worker's format (backend/app/services/mesh.py): the
// tumor core, the whole tumor and the head as smooth ellipsoids.

interface Solid {
  name: "core" | "edema" | "outline";
  points: number[];
  triangles: number[];
}

/** An ellipsoid; everything in mm from the middle of the scan. */
function ellipsoid(name: Solid["name"], centre: number[], radii: number[]): Solid {
  const [rings, around] = [24, 48];
  const points: number[] = [];
  const triangles: number[] = [];
  for (let ring = 0; ring <= rings; ring += 1) {
    for (let step = 0; step < around; step += 1) {
      const down = (ring / rings) * Math.PI;
      const turn = (step / around) * 2 * Math.PI;
      const unit = [Math.sin(down) * Math.cos(turn), Math.sin(down) * Math.sin(turn), Math.cos(down)];
      points.push(...unit.map((n, axis) => centre[axis]! + n * radii[axis]!));
      if (ring === rings) continue;
      const next = (step + 1) % around;
      const [a, b] = [ring * around + step, ring * around + next];
      if (ring > 0) triangles.push(a, a + around, b);
      if (ring < rings - 1) triangles.push(b, a + around, b + around);
    }
  }
  return { name, points, triangles };
}

export function packMesh(parts: Solid[], outline: "brain" | "head" | null): Buffer {
  const scale = Math.max(...parts.flatMap((part) => part.points.map(Math.abs))) / 32767;
  const head = JSON.stringify({
    scale,
    outline,
    parts: parts.map(({ name, points, triangles }) => ({
      name,
      points: points.length / 3,
      triangles: triangles.length / 3,
    })),
  });
  const text = Buffer.from(head.padEnd(Math.ceil(head.length / 4) * 4));
  const length = Buffer.alloc(4);
  length.writeUInt32LE(text.length);
  const body = parts.flatMap(({ points, triangles }) => {
    const places = Buffer.alloc(Math.ceil((points.length * 2) / 4) * 4);
    points.forEach((mm, i) => places.writeInt16LE(Math.round(mm / scale), i * 2));
    return [places, Buffer.from(Uint32Array.from(triangles).buffer)];
  });
  return gzipSync(Buffer.concat([Buffer.from("NSM1"), length, text, ...body]));
}

/** The model of `headStudy`: its tumor is on the patient's left, in front, a little above the middle. */
export function headMesh({ dims, spacing }: HeadSize, outline: "brain" | "head"): Buffer {
  const size = dims.map((n, i) => n * spacing[i]!);
  const at = TUMOR_3D.map((share, i) => (0.5 - share) * size[i]!);
  const radii = (...shares: number[]) => shares.map((share, i) => share * size[i]!);
  return packMesh(
    [
      ellipsoid("core", at, radii(0.085, 0.085, 0.095)),
      ellipsoid("edema", at, radii(0.13, 0.15, 0.13)),
      ellipsoid("outline", [0, 0, -0.02 * size[2]!], radii(0.42, 0.46, 0.47)),
    ],
    outline,
  );
}
