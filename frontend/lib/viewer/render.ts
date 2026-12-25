// From grey values to screen pixels. Plain functions on arrays, so they are tested without a canvas.

import type { GreyImage, GreyWindow, MaskImage } from "./image-2d";

/** The tumor (3D: the tumor core): cyan, which no status uses and no MRI contains. */
export const MASK_COLOUR = [34, 211, 238] as const;
/** The edema round the core: yellow, which stays apart from cyan for colour-blind people too. */
export const EDEMA_COLOUR = [250, 204, 21] as const;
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

/** The real 3D models' mask has two parts (D145): 1 tumor core, 2 edema. */
export interface MaskParts {
  core: boolean;
  edema: boolean;
}
export const CORE = 1;
export const EDEMA = 2;

/**
 * The tumor: a solid edge and a fainter inside. Everything else stays transparent. With `parts` the
 * core and the edema get their own colour, and only the parts asked for are drawn.
 */
export function drawMask(
  mask: MaskImage,
  width: number,
  height: number,
  out: Uint8ClampedArray,
  parts?: MaskParts,
): void {
  const part = (i: number): number => {
    const label = mask[i]!;
    if (!parts) return label ? CORE : 0;
    return (label === CORE && parts.core) || (label === EDEMA && parts.edema) ? label : 0;
  };
  const edge = Math.max(1, Math.round(Math.max(width, height) / 256)); // as thick on screen for any size
  for (let row = 0; row < height; row += 1) {
    for (let column = 0; column < width; column += 1) {
      const i = row * width + column;
      const own = part(i);
      if (!own) continue;
      // The core draws the line between the two, so there is one line there and not two.
      const same = (at: number) => (own === CORE ? part(at) === CORE : part(at) !== 0);
      const inside =
        row >= edge &&
        row < height - edge &&
        column >= edge &&
        column < width - edge &&
        same(i - edge) &&
        same(i + edge) &&
        same(i - edge * width) &&
        same(i + edge * width);
      out.set(own === CORE ? MASK_COLOUR : EDEMA_COLOUR, i * 4);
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

/**
 * "1x", "1.25x", with a multiplication sign. Not a percentage: every percentage on a result page
 * is about the result, and "100%" beside it could be read as a confidence (D191). Written without
 * the computer's language, so it is the same everywhere.
 */
export function zoomText(zoom: number): string {
  return `${Number(zoom.toFixed(2))}\u00d7`;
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
