// From grey values to screen pixels. Plain functions on arrays, so they are tested without a canvas.

import type { GreyImage, GreyWindow, MaskImage } from "./image-2d";

/** The tumor colour: cyan, which no status uses and no MRI contains. */
export const MASK_COLOUR = [34, 211, 238] as const;
/** The inside is fainter than the edge, so the tissue stays visible. Times the user's opacity. */
const INSIDE_ALPHA = 56;

/** Writes the image, as seen through the window, into RGBA pixels. */
export function drawGrey(image: GreyImage, window: GreyWindow, out: Uint8ClampedArray): void {
  const scale = 255 / window.width;
  const black = window.level - window.width / 2;
  const { pixels } = image;
  for (let i = 0, at = 0; i < pixels.length; i += 1, at += 4) {
    const grey = (pixels[i]! - black) * scale; // the clamped array rounds and limits to 0..255
    out[at] = grey;
    out[at + 1] = grey;
    out[at + 2] = grey;
    out[at + 3] = 255;
  }
}

/** The tumor: a solid edge and a fainter inside. Everything else stays transparent. */
export function drawMask(mask: MaskImage, width: number, height: number, out: Uint8ClampedArray): void {
  const edge = Math.max(1, Math.round(Math.max(width, height) / 256)); // as thick on screen for any size
  for (let row = 0; row < height; row += 1) {
    for (let column = 0; column < width; column += 1) {
      const i = row * width + column;
      if (!mask[i]) continue;
      const inside =
        row >= edge &&
        row < height - edge &&
        column >= edge &&
        column < width - edge &&
        mask[i - edge] &&
        mask[i + edge] &&
        mask[i - edge * width] &&
        mask[i + edge * width];
      out.set(MASK_COLOUR, i * 4);
      out[i * 4 + 3] = inside ? INSIDE_ALPHA : 255;
    }
  }
}

export const MIN_ZOOM = 1;
export const MAX_ZOOM = 16;

/** zoom 1 = the whole image fits. x and y: how far its centre is from the middle of the viewer. */
export interface View {
  zoom: number;
  x: number;
  y: number;
}

export const FIT: View = { zoom: 1, x: 0, y: 0 };

export interface Size {
  width: number;
  height: number;
}

/** The image's size on screen at zoom 1, in CSS pixels. */
export function fitSize(image: Pick<GreyImage, "width" | "height" | "pixelRatio">, viewport: Size): Size {
  const tall = image.height * image.pixelRatio;
  const scale = Math.min(viewport.width / image.width, viewport.height / tall);
  return { width: image.width * scale, height: tall * scale };
}

/** Keeps the zoom in range and the image on screen: it moves only as far as it sticks out. */
export function limitView(view: View, fit: Size, viewport: Size): View {
  const zoom = Math.min(Math.max(view.zoom, MIN_ZOOM), MAX_ZOOM);
  const limit = (offset: number, size: number, room: number) => {
    const most = Math.max(0, (size * zoom - room) / 2);
    return Math.min(Math.max(offset, -most), most);
  };
  return {
    zoom,
    x: limit(view.x, fit.width, viewport.width),
    y: limit(view.y, fit.height, viewport.height),
  };
}

/** Zooms by a factor; the spot under `at` (measured from the viewer's middle) stays where it is. */
export function zoomAt(view: View, factor: number, at: { x: number; y: number }, fit: Size, viewport: Size): View {
  const zoom = Math.min(Math.max(view.zoom * factor, MIN_ZOOM), MAX_ZOOM);
  const change = zoom / view.zoom;
  return limitView(
    { zoom, x: at.x - (at.x - view.x) * change, y: at.y - (at.y - view.y) * change },
    fit,
    viewport,
  );
}

/** The widest range the sliders offer, and the smallest step. */
export function windowLimits(image: Pick<GreyImage, "min" | "max" | "initial">) {
  // The first window may reach past the values (a PNG shows 0 to 255), so both count.
  const low = Math.min(image.min, image.initial.level - image.initial.width / 2);
  const high = Math.max(image.max, image.initial.level + image.initial.width / 2);
  const range = high - low;
  return { low, high, range, step: range >= 100 ? 1 : range / 200 };
}

export function limitWindow(window: GreyWindow, image: Pick<GreyImage, "min" | "max" | "initial">): GreyWindow {
  const { low, high, range, step } = windowLimits(image);
  return {
    width: Math.min(Math.max(window.width, step), range),
    level: Math.min(Math.max(window.level, low), high),
  };
}
