// A 2D scan ready to draw: rows of grey values from the top left, and the tumor mask on the same
// grid. From a PNG (PNG and JPEG uploads) or from a NIfTI with one slice (a single DICOM slice).

import { ImageError, readNiftiGz, type Volume } from "./nifti";

export interface GreyImage {
  width: number;
  height: number;
  /** width x height values, row by row from the top. */
  pixels: Float32Array | Uint8Array;
  /** How tall a pixel is compared with its width (1 = square). */
  pixelRatio: number;
  min: number;
  max: number;
  /** The grey range shown at first. */
  initial: GreyWindow;
}

/** Values from level - width/2 (black) to level + width/2 (white). */
export interface GreyWindow {
  width: number;
  level: number;
}

/** 1 inside the tumor, 0 outside; row by row like the image. */
export type MaskImage = Uint8Array;

const MASK_MISMATCH = "The tumor outline does not fit the image.";

/**
 * The picture of a volume with one slice, as radiology shows it: for axial and coronal slices the
 * patient's left on the right of the screen, front or head at the top; for sagittal ones the face
 * to the left. This gives a DICOM slice back exactly as its own viewer shows it.
 */
export function slicePixels<T extends Float32Array | Uint8Array>(volume: Volume & { data: T }) {
  const { dims, spacing } = volume;
  const through = dims[2] === 1 ? 2 : dims[1] === 1 ? 1 : 0;
  if (dims[through] !== 1) throw new ImageError("This scan is not a 2D image.");
  const [across, down] = through === 2 ? ([0, 1] as const) : through === 1 ? ([0, 2] as const) : ([1, 2] as const);
  const stride = [1, dims[0], dims[0] * dims[1]] as const;
  const width = dims[across];
  const height = dims[down];
  // Both screen axes run against the voxel axes, so this is the array read backwards.
  const pixels = volume.data.slice() as T;
  let next = 0;
  for (let row = height - 1; row >= 0; row -= 1) {
    for (let column = width - 1; column >= 0; column -= 1) {
      pixels[next] = volume.data[column * stride[across] + row * stride[down]]!;
      next += 1;
    }
  }
  return { width, height, pixels, pixelRatio: spacing[down] / spacing[across] };
}

/** The range from the 1st to the 99th percentile: a few very bright pixels do not darken the rest. */
function usefulRange(pixels: Float32Array | Uint8Array): [number, number] {
  const step = Math.max(1, Math.floor(pixels.length / 100_000));
  const sample = new Float32Array(Math.ceil(pixels.length / step));
  for (let i = 0; i < sample.length; i += 1) sample[i] = pixels[i * step]!;
  sample.sort();
  const at = (share: number) => sample[Math.round((sample.length - 1) * share)]!;
  return [at(0.01), at(0.99)];
}

export function greyImage(
  picture: Pick<GreyImage, "width" | "height" | "pixels" | "pixelRatio">,
  shown?: readonly [number, number],
): GreyImage {
  let min = Infinity;
  let max = -Infinity;
  for (const value of picture.pixels) {
    if (value < min) min = value;
    if (value > max) max = value;
  }
  let [low, high] = shown ?? usefulRange(picture.pixels);
  if (high <= low) [low, high] = [min, max];
  if (high <= low) high = low + 1;
  return { ...picture, min, max, initial: { width: high - low, level: (low + high) / 2 } };
}

/** PNG pixels through the browser's own decoder. The stored PNG is 8-bit grey, so R = G = B. */
async function pngPixels(file: ArrayBuffer) {
  let bitmap: ImageBitmap;
  try {
    bitmap = await createImageBitmap(new Blob([file], { type: "image/png" }), { colorSpaceConversion: "none" });
  } catch {
    throw new ImageError("The image could not be read. Upload the scan again.");
  }
  const { width, height } = bitmap;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) throw new ImageError("This browser cannot show the image.");
  context.drawImage(bitmap, 0, 0);
  bitmap.close();
  const { data } = context.getImageData(0, 0, width, height);
  const pixels = new Uint8Array(width * height);
  for (let i = 0; i < pixels.length; i += 1) pixels[i] = data[i * 4]!;
  return { width, height, pixels, pixelRatio: 1 };
}

export async function readImage(file: ArrayBuffer, isPng: boolean): Promise<GreyImage> {
  // An exported PNG or JPEG already has its greys chosen: show all of them.
  if (isPng) return greyImage(await pngPixels(file), [0, 255]);
  return greyImage(slicePixels(await readNiftiGz(file)));
}

/** A PNG's mask has its axes as (row, column, 1) of the PNG (D72); any other lies like its image. */
export function maskPixels(volume: Volume, isPng: boolean, image: Pick<GreyImage, "width" | "height">): MaskImage {
  if (!(volume.data instanceof Uint8Array)) throw new ImageError(MASK_MISMATCH);
  const { width, height } = image;
  if (!isPng) {
    const picture = slicePixels({ ...volume, data: volume.data });
    if (picture.width !== width || picture.height !== height) throw new ImageError(MASK_MISMATCH);
    return picture.pixels;
  }
  const [rows, columns, slices] = volume.dims;
  if (rows !== height || columns !== width || slices !== 1) throw new ImageError(MASK_MISMATCH);
  const pixels = new Uint8Array(width * height);
  for (let row = 0; row < rows; row += 1) {
    for (let column = 0; column < columns; column += 1) {
      pixels[row * width + column] = volume.data[row + column * rows]!;
    }
  }
  return pixels;
}

export async function readMask(file: ArrayBuffer, isPng: boolean, image: GreyImage): Promise<MaskImage> {
  return maskPixels(await readNiftiGz(file), isPng, image);
}
