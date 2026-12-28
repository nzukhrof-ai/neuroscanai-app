// Reads the 3D view's model as the worker writes it (backend/app/services/mesh.py): the tumor and
// the head as surfaces. Points are millimetres from the middle of the scan: x to the patient's
// right, y to the front, z to the head. Anything that does not fit exactly is damage and refused.

import { ImageError } from "./nifti";

export type PartName = "core" | "edema" | "outline";

export interface MeshPart {
  /** x, y, z of each point, in mm. */
  points: Float32Array;
  /** Three points for each triangle, counter-clockwise seen from outside. */
  triangles: Uint32Array;
}

export interface ScanMesh {
  /** The tumor core (or the whole tumor when the outline has one part only). */
  core?: MeshPart;
  /** The surface of the whole tumor, there when the outline has an edema part. */
  edema?: MeshPart;
  outline?: MeshPart;
  /** What `outline` is: the brain only on the atlas grid; otherwise it can be the scalp. */
  outlineKind: "brain" | "head" | null;
}

const UNREADABLE = "The 3D model could not be read.";
const MAGIC = 0x4e534d31; // "NSM1"
const NAMES: readonly string[] = ["core", "edema", "outline"];

interface Head {
  scale: number;
  outline: "brain" | "head" | null;
  parts: { name: PartName; points: number; triangles: number }[];
}

function isCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) > 0;
}

function parseHead(text: string): Head {
  const head = JSON.parse(text) as Head;
  const valid =
    Number.isFinite(head.scale) &&
    head.scale > 0 &&
    (head.outline === null || head.outline === "brain" || head.outline === "head") &&
    head.parts.length > 0 &&
    head.parts.every((part) => NAMES.includes(part.name) && isCount(part.points) && isCount(part.triangles));
  if (!valid) throw new ImageError(UNREADABLE);
  return head;
}

export function parseMesh(file: ArrayBuffer): ScanMesh {
  const view = new DataView(file);
  if (view.getUint32(0) !== MAGIC) throw new ImageError(UNREADABLE);
  const headBytes = view.getUint32(4, true);
  const head = parseHead(new TextDecoder().decode(new Uint8Array(file, 8, headBytes)));
  const mesh: ScanMesh = { outlineKind: head.outline };
  let at = 8 + headBytes;
  for (const { name, points: count, triangles: faces } of head.parts) {
    const points = Float32Array.from(new Int16Array(file, at, count * 3), (n) => n * head.scale);
    at += Math.ceil((count * 6) / 4) * 4;
    const triangles = new Uint32Array(file, at, faces * 3);
    at += faces * 12;
    if (triangles.some((point) => point >= count)) throw new ImageError(UNREADABLE);
    mesh[name] = { points, triangles };
  }
  if (at !== file.byteLength || !(mesh.core ?? mesh.edema)) throw new ImageError(UNREADABLE);
  return mesh;
}

export async function readMesh(file: ArrayBuffer): Promise<ScanMesh> {
  try {
    const unpacked = new Response(file).body!.pipeThrough(new DecompressionStream("gzip"));
    return parseMesh(await new Response(unpacked).arrayBuffer());
  } catch {
    throw new ImageError(UNREADABLE); // cut off, not gzip, or counts that do not fit the file
  }
}

/**
 * The same surface without the steps of its grid (Taubin: each round shrinks a little, then grows
 * back, so its size stays). Only for the brain or head round the tumor, never for the tumor (D236).
 */
export function smoothed({ points, triangles }: MeshPart, rounds = 12): MeshPart {
  const now = Float32Array.from(points);
  const sum = new Float32Array(points.length);
  const count = new Uint32Array(points.length / 3);
  for (let at = 0; at < triangles.length; at += 1) count[triangles[at]!]! += 2;
  const step = (share: number) => {
    sum.fill(0);
    for (let at = 0; at < triangles.length; at += 3) {
      const [a, b, c] = [triangles[at]! * 3, triangles[at + 1]! * 3, triangles[at + 2]! * 3];
      for (let axis = 0; axis < 3; axis += 1) {
        const [p, q, r] = [now[a + axis]!, now[b + axis]!, now[c + axis]!];
        sum[a + axis]! += q + r;
        sum[b + axis]! += p + r;
        sum[c + axis]! += p + q;
      }
    }
    for (let i = 0; i < now.length; i += 1) {
      const neighbours = count[Math.floor(i / 3)]!;
      if (neighbours > 0) now[i]! += share * (sum[i]! / neighbours - now[i]!);
    }
  };
  for (let round = 0; round < rounds; round += 1) {
    step(0.5);
    step(-0.53);
  }
  return { points: now, triangles };
}
