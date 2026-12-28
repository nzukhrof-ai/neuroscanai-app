"use client";

import { Contrast, Move, RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { cn } from "@/lib/utils";
import type { GreyImage, GreyWindow, MaskImage } from "@/lib/viewer/image-2d";
import {
  drawGrey,
  drawMask,
  CORE,
  EDEMA,
  FIT,
  fitSize,
  limitView,
  limitWindow,
  MAX_ZOOM,
  MIN_ZOOM,
  windowLimits,
  zoomAt,
  zoomText,
  type MaskParts,
  type Size,
  type View,
} from "@/lib/viewer/render";

import { OrientationLetters, PlaneBar, SEQUENCE_NAMES, sliceLabel, SliceSlider, TumorPlace, type Stack } from "./stack-controls";
import { useBesideTabs, VIEWPORT, ViewerFrame } from "./viewer-frame";

const ZOOM_STEP = 1.25;
const MOVE_KEY_PIXELS = 40;
const SLICES_PER_PAGE = 10;
/** A mouse wheel sends 50 or more per notch: one slice. A touchpad sends less, which adds up. */
const WHEEL_PER_SLICE = 50;
/** Dragging this far takes the window or level through the image's whole range. */
const DRAG_FULL_RANGE = 500;

type Tool = "window" | "move";

interface SliderProps {
  label: string;
  value: number;
  /** The value as shown, and read out by screen readers. */
  text: string;
  min: number;
  max: number;
  step: number;
  disabled?: boolean;
  onChange: (value: number) => void;
}

function Slider({ label, text, onChange, ...range }: SliderProps) {
  const id = useId();
  return (
    <div className="grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1 text-13">
      <label htmlFor={id} className="text-muted">
        {label}
      </label>
      <span className="text-text">{text}</span>
      <input
        id={id}
        type="range"
        className="viewer-slider col-span-2 disabled:opacity-50"
        style={{ "--fill": `${range.max > range.min ? ((range.value - range.min) / (range.max - range.min)) * 100 : 0}%` } as CSSProperties}
        aria-valuetext={text}
        onChange={(event) => onChange(Number(event.target.value))}
        {...range}
      />
    </div>
  );
}

/** Draws once per change, into a canvas with exactly the image's pixels; CSS scales it. */
function usePainted({ width, height }: Size, paint: (pixels: Uint8ClampedArray) => void) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const buffer = useRef<ImageData | null>(null);
  useEffect(() => {
    const context = canvas.current?.getContext("2d");
    if (!context) return;
    if (buffer.current?.width !== width || buffer.current.height !== height) {
      buffer.current = context.createImageData(width, height);
    }
    paint(buffer.current.data);
    context.putImageData(buffer.current, 0, 0);
  }, [width, height, paint]);
  return canvas;
}

function MaskLayer({
  image,
  mask,
  opacity,
  core,
  edema,
}: {
  image: GreyImage;
  mask: MaskImage;
  opacity: number;
  /** Which parts to draw; both undefined for a mask that is not divided into parts. */
  core?: boolean;
  edema?: boolean;
}) {
  const { width, height } = image;
  const paint = useCallback(
    (pixels: Uint8ClampedArray) => {
      pixels.fill(0);
      const parts = core === undefined || edema === undefined ? undefined : { core, edema };
      drawMask(mask, width, height, pixels, parts);
    },
    [mask, width, height, core, edema],
  );
  const canvas = usePainted(image, paint);
  return (
    <canvas
      ref={canvas}
      data-testid="mask-layer"
      width={width}
      height={height}
      aria-hidden="true"
      className="absolute inset-0 size-full"
      style={{ opacity }}
    />
  );
}

/** A part of the outline: its switch, which is also the legend for its colour. */
function PartToggle({
  name,
  colour,
  present,
  checked,
  onChange,
}: {
  name: string;
  colour: string;
  present: boolean;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    <div className="flex items-center gap-2 text-13">
      <Checkbox
        id={id}
        checked={present && checked}
        disabled={!present}
        onCheckedChange={(value) => onChange(value === true)}
      />
      <label htmlFor={id} className="flex items-center gap-1.5">
        <span aria-hidden="true" className={cn("size-2.5 rounded-xs", colour, !present && "opacity-40")} />
        {present ? name : `${name}: none found`}
      </label>
    </div>
  );
}

/**
 * One image with the tumor outline over it. Dragging changes window and level (or moves the
 * image), the wheel zooms where the pointer is, and everything also works from the keyboard.
 * Left and right are never marked on a 2D image: a side cannot be verified there (D74).
 *
 * With `stack` the image is one slice of a 3D scan (SliceViewer): the wheel and the arrow keys go
 * through the slices instead, Ctrl and the wheel zoom, and the edges are marked if the file records
 * its orientation (D104). With `parts` the outline has two colours, tumor core and edema, each with
 * its own switch.
 */
export function ImageViewer({
  image,
  mask,
  parts,
  stack,
}: {
  image: GreyImage;
  mask: MaskImage | null;
  /** The parts found anywhere in the scan; left out when the mask is not divided into parts. */
  parts?: MaskParts;
  stack?: Stack;
}) {
  const besideTabs = useBesideTabs();
  const viewport = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState<Size>({ width: 0, height: 0 });
  const [wanted, setWanted] = useState<View>(FIT);
  // One window per sequence: the greys of a T1C and a T2 have nothing to do with each other.
  const greyOf = stack?.sequences?.shown ?? "only";
  const [greys, setGreys] = useState<Record<string, GreyWindow>>({});
  const grey = greys[greyOf] ?? image.initial;
  const [tool, setTool] = useState<Tool>("window");
  const [showMask, setShowMask] = useState(true);
  const [shownParts, setShownParts] = useState<MaskParts>({ core: true, edema: true });
  const [opacity, setOpacity] = useState(0.8);
  const drag = useRef<{ x: number; y: number; moves: boolean } | null>(null);
  const maskToggle = useId();

  const fit = useMemo(() => fitSize(image, room), [image, room]);
  const onSlice = useRef(stack?.onSlice);
  const turned = useRef(0);
  const isStack = stack !== undefined;
  useEffect(() => {
    onSlice.current = stack?.onSlice;
  });
  const view = limitView(wanted, fit, room);
  const range = windowLimits(image);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const observer = new ResizeObserver(() =>
      setRoom({ width: element.clientWidth, height: element.clientHeight }),
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const zoom = useCallback(
    (factor: number, at = { x: 0, y: 0 }) =>
      setWanted((now) => zoomAt(limitView(now, fit, room), factor, at, fit, room)),
    [fit, room],
  );
  const move = (x: number, y: number) =>
    setWanted((now) => {
      const from = limitView(now, fit, room);
      return limitView({ ...from, x: from.x + x, y: from.y + y }, fit, room);
    });
  const changeGrey = (change: (now: GreyWindow) => GreyWindow) =>
    setGreys((now) => ({ ...now, [greyOf]: limitWindow(change(now[greyOf] ?? image.initial), image) }));
  const reset = () => {
    setWanted(FIT);
    setGreys((now) => ({ ...now, [greyOf]: image.initial }));
  };

  // React's own wheel handler cannot stop the page from scrolling, so this one is added by hand.
  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey && !isStack) return; // the browser's own page zoom
      event.preventDefault();
      if (isStack && !event.ctrlKey) {
        if (Math.sign(event.deltaY) !== Math.sign(turned.current)) turned.current = 0;
        turned.current += event.deltaMode === WheelEvent.DOM_DELTA_PIXEL ? event.deltaY : event.deltaY * 40;
        if (Math.abs(turned.current) < WHEEL_PER_SLICE) return;
        const step = turned.current < 0 ? 1 : -1; // up: towards the head, the front, the right
        turned.current = 0;
        onSlice.current?.((now) => now + step);
        return;
      }
      const box = element.getBoundingClientRect();
      zoom(Math.exp(-event.deltaY * 0.0015), {
        x: event.clientX - box.left - box.width / 2,
        y: event.clientY - box.top - box.height / 2,
      });
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  }, [zoom, isStack]);

  const paint = useCallback((pixels: Uint8ClampedArray) => drawGrey(image, grey, pixels), [image, grey]);
  const canvas = usePainted(image, paint);

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button > 1) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const moves = tool === "move" || event.button === 1 || event.shiftKey;
    drag.current = { x: event.clientX, y: event.clientY, moves };
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const from = drag.current;
    if (!from) return;
    const x = event.clientX - from.x;
    const y = event.clientY - from.y;
    drag.current = { ...from, x: event.clientX, y: event.clientY };
    if (from.moves) {
      move(x, y);
    } else {
      // Right: wider window, less contrast. Up: lower level, a brighter image.
      const perPixel = range.range / DRAG_FULL_RANGE;
      changeGrey((now) => ({ width: now.width + x * perPixel, level: now.level + y * perPixel }));
    }
  }

  function endDrag() {
    drag.current = null;
  }

  function onKeyDown(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const keys: Record<string, () => void> = {
      "+": () => zoom(ZOOM_STEP),
      "=": () => zoom(ZOOM_STEP),
      "-": () => zoom(1 / ZOOM_STEP),
      "0": reset,
      ArrowLeft: () => move(MOVE_KEY_PIXELS, 0),
      ArrowRight: () => move(-MOVE_KEY_PIXELS, 0),
      ArrowUp: () => move(0, MOVE_KEY_PIXELS),
      ArrowDown: () => move(0, -MOVE_KEY_PIXELS),
    };
    if (stack && !event.shiftKey) {
      const go = (change: (now: number) => number) => () => stack.onSlice(change);
      Object.assign(keys, {
        ArrowUp: go((now) => now + 1),
        ArrowRight: go((now) => now + 1),
        ArrowDown: go((now) => now - 1),
        ArrowLeft: go((now) => now - 1),
        PageUp: go((now) => now + SLICES_PER_PAGE),
        PageDown: go((now) => now - SLICES_PER_PAGE),
        Home: go(() => 0),
        End: go(() => stack.count - 1),
        " ": stack.onPlay,
      });
    }
    const act = keys[event.key];
    if (!act) return;
    event.preventDefault();
    act();
  }

  const number = (value: number) => value.toLocaleString("en", { maximumFractionDigits: range.step >= 1 ? 0 : 2 });
  const anyShown = parts ? (parts.core && shownParts.core) || (parts.edema && shownParts.edema) : showMask;
  let outline = "";
  if (mask && parts) {
    const here = [
      shownParts.core && mask.includes(CORE) ? "tumor core" : null,
      shownParts.edema && mask.includes(EDEMA) ? "edema" : null,
    ].filter(Boolean);
    if (here.length > 0) outline = `, with the outline of the ${here.join(" and the ")}`;
  } else if (mask && showMask && (!stack?.tumor || mask.some((label) => label !== 0))) {
    outline = stack ? ", with the tumor outline" : " with the tumor outline";
  }
  const sequence = stack?.sequences ? `${SEQUENCE_NAMES[stack.sequences.shown]}, ` : "";
  const picture = `${sequence}${stack ? sliceLabel(stack) : "The uploaded scan"}${outline}`;
  const width = fit.width * view.zoom;
  const height = fit.height * view.zoom;

  return (
    <ViewerFrame>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3.5">
        <div className={cn("flex flex-wrap items-center gap-1.5", besideTabs && "w-full xl:min-h-12.5 xl:justify-end short:xl:min-h-10.5")}>
          <div role="group" aria-label="What dragging does" className="flex flex-wrap gap-1.5">
            {(
              [
                ["window", "Window/level", Contrast],
                ["move", "Move", Move],
              ] as const
            ).map(([value, label, Icon]) => (
              <Button
                key={value}
                size="xl"
                variant="ghost"
                aria-pressed={tool === value}
                className="font-normal text-muted aria-pressed:bg-control aria-pressed:font-medium aria-pressed:text-control-text"
                onClick={() => setTool(value)}
              >
                <Icon aria-hidden="true" />
                {label}
              </Button>
            ))}
          </div>
          <div role="group" aria-label="Zoom" className="flex items-center gap-1">
            <Button
              size="xl"
              variant="ghost"
              className="px-3"
              aria-label="Zoom out"
              disabled={view.zoom <= MIN_ZOOM}
              onClick={() => zoom(1 / ZOOM_STEP)}
            >
              <ZoomOut aria-hidden="true" />
            </Button>
            <span className="w-9 text-center text-13" data-testid="zoom">
              {zoomText(view.zoom)}
            </span>
            <Button
              size="xl"
              variant="ghost"
              className="px-3"
              aria-label="Zoom in"
              disabled={view.zoom >= MAX_ZOOM}
              onClick={() => zoom(ZOOM_STEP)}
            >
              <ZoomIn aria-hidden="true" />
            </Button>
          </div>
          <Button size="xl" variant="ghost" className="font-normal text-muted" onClick={reset}>
            <RotateCcw aria-hidden="true" />
            Reset view
          </Button>
        </div>
        {stack ? (
          <PlaneBar
            stack={{
              ...stack,
              onPlane: (plane) => {
                setWanted(FIT); // another shape: the old position means nothing there
                stack.onPlane(plane);
              },
            }}
          />
        ) : null}
        {mask && parts ? (
          <div role="group" aria-label="Outline" className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-1">
            <PartToggle
              name="Tumor core"
              colour="bg-tumor"
              present={parts.core}
              checked={shownParts.core}
              onChange={(core) => setShownParts((now) => ({ ...now, core }))}
            />
            <PartToggle
              name="Edema"
              colour="bg-edema"
              present={parts.edema}
              checked={shownParts.edema}
              onChange={(edema) => setShownParts((now) => ({ ...now, edema }))}
            />
          </div>
        ) : mask ? (
          <div className="ml-auto flex items-center gap-2 text-13">
            <Checkbox
              id={maskToggle}
              checked={showMask}
              onCheckedChange={(checked) => setShowMask(checked === true)}
            />
            <label htmlFor={maskToggle}>Show tumor outline</label>
          </div>
        ) : null}
      </div>

      <div className="relative flex min-w-0 flex-1 flex-col gap-2">
        <div className={VIEWPORT}>
          <div
            ref={viewport}
            data-testid="viewport"
            tabIndex={0}
            role="group"
            aria-label={
              stack
                ? "Image. Arrow keys change the slice, Space plays the slices, Shift and the arrow keys move the image, plus and minus zoom, 0 resets the view."
                : "Image. Plus and minus zoom, the arrow keys move it, 0 resets the view."
            }
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
            onKeyDown={onKeyDown}
            className={cn(
              "relative min-w-0 flex-1 touch-none overflow-hidden rounded-xl select-none focus-visible:-outline-offset-2",
              tool === "move" ? "cursor-move" : "cursor-crosshair",
            )}
          >
            <div
              className="absolute"
              style={{
                width,
                height,
                left: (room.width - width) / 2 + view.x,
                top: (room.height - height) / 2 + view.y,
              }}
            >
              <canvas
                ref={canvas}
                data-testid="image-layer"
                width={image.width}
                height={image.height}
                role="img"
                aria-label={picture}
                className="absolute inset-0 size-full"
              />
              {mask && anyShown ? (
                <MaskLayer
                  image={image}
                  mask={mask}
                  opacity={opacity}
                  core={parts && shownParts.core}
                  edema={parts && shownParts.edema}
                />
              ) : null}
            </div>
            {stack?.oriented ? <OrientationLetters plane={stack.plane} /> : null}
          </div>
        </div>
        {stack ? <TumorPlace stack={stack} /> : null}
      </div>
      {stack ? <SliceSlider stack={stack} /> : null}

      <div className="grid gap-x-6 gap-y-3 sm:auto-cols-fr sm:grid-flow-col">
        <Slider
          label="Window"
          value={grey.width}
          text={number(grey.width)}
          min={range.step}
          max={range.range}
          step={range.step}
          onChange={(value) => changeGrey((now) => ({ ...now, width: value }))}
        />
        <Slider
          label="Level"
          value={grey.level}
          text={number(grey.level)}
          min={range.low}
          max={range.high}
          step={range.step}
          onChange={(value) => changeGrey((now) => ({ ...now, level: value }))}
        />
        {mask ? (
          <Slider
            label="Outline opacity"
            value={Math.round(opacity * 100)}
            text={`${Math.round(opacity * 100)}%`}
            min={0}
            max={100}
            step={5}
            disabled={!anyShown}
            onChange={(value) => setOpacity(value / 100)}
          />
        ) : null}
      </div>
      <p className="text-13 text-subtle">
        {stack
          ? stack.oriented
            ? "L and R: the patient's left and right, with left on the right of the screen. A front, P back, S head, I feet."
            : "Directions are not marked and the plane names are assumed: this file does not record its orientation."
          : "Left and right are not marked: they cannot be verified on a 2D image."}
      </p>
    </ViewerFrame>
  );
}
