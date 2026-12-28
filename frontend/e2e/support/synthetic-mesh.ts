import { gzipSync } from "node:zlib";

import { TUMOR_3D, type HeadSize } from "./synthetic-images";

// The 3D view's model of the drawn head, in the worker's format (backend/app/services/mesh.py): the
// tumor core, the whole tumor and the head as smooth ellipsoids.

interface Solid {
  name: "core" | "edema" | "outline";
  points: number[];
  triangles: number[];
}

/**
 * An ellipsoid; everything in mm from the middle of the scan. A cube blown up to a ball: closed and with
 * even triangles, like the worker's surfaces (a globe's poles are neither, and smoothing tears them open).
 */
function ellipsoid(name: Solid["name"], centre: number[], radii: number[]): Solid {
  const cells = 16;
  const points: number[] = [];
  const triangles: number[] = [];
  const known = new Map<string, number>(); // the sides of the cube share the points on their edges
  const pointAt = (cube: number[]) => {
    const key = cube.join();
    const found = known.get(key);
    if (found !== undefined) return found;
    const ball = cube.map((n) => Math.tan((n / cells - 0.5) * (Math.PI / 2)));
    const length = Math.hypot(...ball);
    points.push(...ball.map((n, axis) => centre[axis]! + (n / length) * radii[axis]!));
    known.set(key, known.size);
    return known.size - 1;
  };
  for (let axis = 0; axis < 3; axis += 1) {
    for (const side of [0, cells]) {
      const corner = (u: number, v: number) => {
        const cube = [0, 0, 0];
        cube[axis] = side;
        cube[(axis + 1) % 3] = u;
        cube[(axis + 2) % 3] = v;
        return pointAt(cube);
      };
      for (let u = 0; u < cells; u += 1) {
        for (let v = 0; v < cells; v += 1) {
          const [a, b, c, d] = [corner(u, v), corner(u + 1, v), corner(u + 1, v + 1), corner(u, v + 1)];
          // Counter-clockwise seen from outside, on both sides of the cube.
          triangles.push(...(side ? [a, b, c, a, c, d] : [a, c, b, a, d, c]));
        }
      }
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
