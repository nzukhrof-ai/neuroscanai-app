import { crc32, deflateSync, gzipSync } from "node:zlib";

// Synthetic pictures for the viewer: a drawn head (a few ellipses, no patient data, ever), and the
// files the API would serve for it: an 8-bit grey PNG, and NIfTI as our worker writes it.

/** True inside an ellipse; everything as a share of the image (0 to 1). */
function inside(x: number, y: number, cx: number, cy: number, rx: number, ry: number): boolean {
  return ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1;
}

/** The tumor of the drawn head: what the mask covers. */
const TUMOR = [0.36, 0.4, 0.075, 0.085] as const;

/** A head seen from below, in grey values 0 to 255, row by row. */
export function headPixels(size: number): Uint8Array {
  const pixels = new Uint8Array(size * size);
  for (let row = 0; row < size; row += 1) {
    for (let column = 0; column < size; column += 1) {
      const x = column / size;
      const y = row / size;
      let grey = 4;
      if (inside(x, y, 0.5, 0.5, 0.37, 0.46)) grey = 205; // scalp
      if (inside(x, y, 0.5, 0.5, 0.345, 0.435)) grey = 28; // skull
      if (inside(x, y, 0.5, 0.5, 0.315, 0.405)) {
        // Brain: folds near the edge, smoother inside.
        const depth = ((x - 0.5) / 0.315) ** 2 + ((y - 0.5) / 0.405) ** 2;
        const angle = Math.atan2(y - 0.5, x - 0.5);
        grey = depth > 0.62 ? 98 + 16 * Math.sin(angle * 26 + depth * 14) : 132 + 5 * Math.sin(x * 40) * Math.cos(y * 34);
        if (Math.abs(x - 0.5) < 0.004) grey = 62; // between the halves
      }
      if (inside(x, y, 0.455, 0.47, 0.03, 0.1) || inside(x, y, 0.545, 0.47, 0.03, 0.1)) grey = 38; // ventricles
      if (inside(x, y, ...TUMOR)) grey = 184;
      if (inside(x, y, TUMOR[0], TUMOR[1], 0.03, 0.034)) grey = 92;
      pixels[row * size + column] = grey + ((row * 7 + column * 13) % 5); // a little grain
    }
  }
  return pixels;
}

/** 1 in the tumor, row by row like the image. */
export function tumorPixels(size: number): Uint8Array {
  return Uint8Array.from({ length: size * size }, (_, i) =>
    inside((i % size) / size, Math.floor(i / size) / size, ...TUMOR) ? 1 : 0,
  );
}

/** Size and voxel size of the drawn 3D head: thick slices, so wrong proportions would show. */
export interface HeadSize {
  dims: readonly [number, number, number];
  spacing: readonly [number, number, number];
}

/** Where the 3D head's tumor is, as shares from the patient's right, the front and the top. */
export const TUMOR_3D = [0.65, 0.38, 0.4] as const;

/** A head in 3D, stored as the worker stores it (x to the right, y to the front, z up), and its mask. */
export function headVolume({ dims: [nx, ny, nz] }: HeadSize): { image: Float32Array; mask: Uint8Array } {
  const image = new Float32Array(nx * ny * nz);
  const mask = new Uint8Array(image.length);
  const ball = (x: number, y: number, z: number, at: readonly number[], r: readonly number[]) =>
    ((x - at[0]!) / r[0]!) ** 2 + ((y - at[1]!) / r[1]!) ** 2 + ((z - at[2]!) / r[2]!) ** 2;
  const middle = [0.5, 0.5, 0.52];
  let i = 0;
  for (let k = 0; k < nz; k += 1) {
    for (let j = 0; j < ny; j += 1) {
      for (let h = 0; h < nx; h += 1, i += 1) {
        const [x, y, z] = [1 - (h + 0.5) / nx, 1 - (j + 0.5) / ny, 1 - (k + 0.5) / nz];
        let grey = 8;
        if (ball(x, y, z, middle, [0.42, 0.46, 0.47]) <= 1) grey = 820; // scalp
        if (ball(x, y, z, middle, [0.395, 0.437, 0.445]) <= 1) grey = 110; // skull
        const depth = ball(x, y, z, middle, [0.36, 0.405, 0.41]);
        if (depth <= 1) {
          const folds = Math.sin(x * 46 + 3 * Math.sin(z * 17)) * Math.cos(y * 42 + 3 * Math.sin(x * 15)) * Math.cos(z * 38);
          grey = depth > 0.62 ? 400 + 110 * folds : 530 + 22 * folds;
          if (Math.abs(x - 0.5) < 0.006 && z < 0.5) grey = 240; // between the halves
        }
        const side = Math.abs(x - 0.5);
        if (ball(side, y, z, [0.045, 0.48, 0.47], [0.03, 0.13, 0.07]) <= 1) grey = 150; // ventricles
        const tumor = ball(x, y, z, TUMOR_3D, [0.085, 0.085, 0.095]);
        if (tumor <= 1) {
          grey = tumor < 0.2 ? 360 : 730;
          mask[i] = 1;
        }
        image[i] = grey + ((h * 13 + j * 7 + k * 5) % 11) * 2;
      }
    }
  }
  return { image, mask };
}

/**
 * The same head as a 3D study: a T2 (fluid bright, white matter dark) and the two-part mask of the
 * real 3D models: 1 tumor core, 2 a rim of edema round it.
 */
export function headStudy({ dims: [nx, ny, nz] }: HeadSize): { t2: Float32Array; labels: Uint8Array } {
  const { image, mask } = headVolume({ dims: [nx, ny, nz], spacing: [1, 1, 1] });
  const t2 = image.map((grey) => (grey > 780 ? 300 : grey > 200 ? 900 - grey : grey < 60 ? grey : 850));
  const labels = Uint8Array.from(mask);
  let i = 0;
  for (let k = 0; k < nz; k += 1) {
    for (let j = 0; j < ny; j += 1) {
      for (let h = 0; h < nx; h += 1, i += 1) {
        const [x, y, z] = [1 - (h + 0.5) / nx, 1 - (j + 0.5) / ny, 1 - (k + 0.5) / nz];
        const rim =
          ((x - TUMOR_3D[0]) / 0.13) ** 2 + ((y - TUMOR_3D[1] - 0.02) / 0.15) ** 2 + ((z - TUMOR_3D[2]) / 0.13) ** 2;
        if (mask[i]) t2[i] = image[i]! < 500 ? 820 : 560;
        else if (rim <= 1 && image[i]! > 380 && image[i]! < 700) {
          labels[i] = 2;
          t2[i] = 700;
        }
      }
    }
  }
  return { t2, labels };
}

/**
 * A made-up region map for that head (label = region code x 10 + side, as the backend stores it):
 * frontal lobe (1) in front, parietal lobe (2) behind; side 1 is the patient's left.
 */
export function headRegions({ dims: [nx, ny, nz] }: HeadSize): Uint8Array {
  const { image } = headVolume({ dims: [nx, ny, nz], spacing: [1, 1, 1] });
  const labels = new Uint8Array(image.length);
  let i = 0;
  for (let k = 0; k < nz; k += 1) {
    for (let j = 0; j < ny; j += 1) {
      for (let h = 0; h < nx; h += 1, i += 1) {
        const [x, y, z] = [1 - (h + 0.5) / nx, 1 - (j + 0.5) / ny, 1 - (k + 0.5) / nz];
        const depth = ((x - 0.5) / 0.36) ** 2 + ((y - 0.5) / 0.405) ** 2 + ((z - 0.52) / 0.41) ** 2;
        if (depth <= 1) labels[i] = (y < 0.5 ? 10 : 20) + (x > 0.5 ? 1 : 2);
      }
    }
  }
  return labels;
}

export function greyPng(pixels: Uint8Array, width: number, height: number): Buffer {
  const chunk = (type: string, data: Buffer) => {
    const body = Buffer.concat([Buffer.from(type, "latin1"), data]);
    const length = Buffer.alloc(4);
    length.writeUInt32BE(data.length);
    const check = Buffer.alloc(4);
    check.writeUInt32BE(crc32(body));
    return Buffer.concat([length, body, check]);
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.writeUInt8(8, 8); // 8 bits, colour type 0 (grey)
  const rows = Buffer.alloc((width + 1) * height); // each row starts with filter type 0
  for (let row = 0; row < height; row += 1) {
    rows.set(pixels.subarray(row * width, (row + 1) * width), row * (width + 1) + 1);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(rows)),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

/** A NIfTI-1 file like the worker's: 348-byte header, 4 empty bytes, voxels with x fastest. */
export function nifti(
  data: Float32Array | Uint8Array,
  dims: readonly [number, number, number],
  spacing: readonly [number, number, number] = [1, 1, 1],
): Buffer {
  const header = Buffer.alloc(352);
  const float = data instanceof Float32Array;
  header.writeInt32LE(348, 0);
  [3, ...dims, 1, 1, 1, 1].forEach((n, i) => header.writeInt16LE(n, 40 + i * 2));
  header.writeInt16LE(float ? 16 : 2, 70);
  header.writeInt16LE(float ? 32 : 8, 72);
  [1, ...spacing].forEach((mm, i) => header.writeFloatLE(mm, 76 + i * 4));
  header.writeFloatLE(352, 108);
  header.write("n+1\0", 344, "latin1");
  return Buffer.concat([header, Buffer.from(data.buffer, data.byteOffset, data.byteLength)]);
}

export function niftiGz(...file: Parameters<typeof nifti>): Buffer {
  return gzipSync(nifti(...file));
}

/** The mask of a PNG: axes (row, column, 1), so the rows run fastest (D72). */
export function pngMask(pixels: Uint8Array, width: number, height: number): Buffer {
  const voxels = new Uint8Array(width * height);
  for (let row = 0; row < height; row += 1) {
    for (let column = 0; column < width; column += 1) {
      voxels[row + column * height] = pixels[row * width + column]!;
    }
  }
  return niftiGz(voxels, [height, width, 1]);
}
