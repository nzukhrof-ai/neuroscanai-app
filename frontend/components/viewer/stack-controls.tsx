import { Crosshair, Pause, Play } from "lucide-react";
import { useId, type CSSProperties } from "react";

import { Button } from "@/components/ui/button";
import { SEGMENT_GROUP, SEGMENT_ITEM } from "@/components/ui/segment";
import { cn } from "@/lib/utils";
import { LAYOUT, PLANES, type Plane, type TumorSlices } from "@/lib/viewer/volume-3d";

export type Sequence = "t1c" | "t2";
export const SEQUENCE_NAMES: Record<Sequence, string> = { t1c: "T1C", t2: "T2" };

/** What the viewer needs to know about the slices around the one it shows. */
export interface Stack {
  plane: Plane;
  /** 0 is the first slice; shown to people counting from 1. */
  index: number;
  count: number;
  tumor: TumorSlices | null;
  noTumor: boolean;
  /** The outline has parts with their own colours, so the bar of the whole tumor is grey. */
  divided: boolean;
  /** Whether the directions are known, so the edges can be marked. */
  oriented: boolean;
  onPlane: (plane: Plane) => void;
  onSlice: (change: (now: number) => number) => void;
  /** The slices are being played. */
  playing: boolean;
  onPlay: () => void;
  /** A 3D study's two sequences; left out for a scan with one. */
  sequences?: {
    /** The one on the screen, also while the other is loading. */
    shown: Sequence;
    loading: boolean;
    problem: string | null;
    onSequence: (sequence: Sequence) => void;
  };
}

const PLANE_NAMES: Record<Plane, string> = { axial: "Axial", coronal: "Coronal", sagittal: "Sagittal" };

export function sliceLabel({ plane, index, count }: Stack): string {
  return `${PLANE_NAMES[plane]} slice ${index + 1} of ${count}`;
}

export function PlaneBar({ stack }: { stack: Stack }) {
  const { sequences } = stack;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      {sequences ? (
        <div role="group" aria-label="Sequence" className={SEGMENT_GROUP}>
          {(["t1c", "t2"] as const).map((sequence) => (
            <button
              key={sequence}
              type="button"
              aria-pressed={sequences.shown === sequence}
              className={SEGMENT_ITEM}
              onClick={() => sequences.onSequence(sequence)}
            >
              {SEQUENCE_NAMES[sequence]}
            </button>
          ))}
        </div>
      ) : null}
      <div role="group" aria-label="Plane" className={SEGMENT_GROUP}>
        {PLANES.map((plane) => (
          <button
            key={plane}
            type="button"
            aria-pressed={stack.plane === plane}
            className={SEGMENT_ITEM}
            onClick={() => stack.onPlane(plane)}
          >
            {PLANE_NAMES[plane]}
          </button>
        ))}
      </div>
      {sequences ? (
        <p role="status" className="w-full text-13 text-muted empty:hidden">
          {sequences.loading ? "Loading the T2" : ""}
        </p>
      ) : null}
      {sequences?.problem ? (
        <p role="alert" className="w-full text-13 text-text">
          The T2 could not be shown. {sequences.problem} Choose T2 to try again.
        </p>
      ) : null}
    </div>
  );
}

/** Which slices hold the tumor, over the lower edge of the picture; on a phone under it. Beside the picture's own element, so its keys and dragging stay apart. */
export function TumorPlace({ stack }: { stack: Stack }) {
  const { tumor } = stack;
  if (!tumor && !stack.noTumor) return null;
  return (
    <div className="pointer-events-none inset-x-3 bottom-2.5 flex flex-wrap items-center justify-between gap-2 text-13 text-muted sm:absolute">
      <p className="rounded-sm sm:bg-viewer/75 sm:px-1.5 sm:py-0.5">
        {!tumor
          ? "No tumor found, so there is no outline."
          : tumor.first === tumor.last
            ? `Tumor on slice ${tumor.first + 1}`
            : `Tumor on slices ${tumor.first + 1} to ${tumor.last + 1}`}
      </p>
      {tumor ? (
        <Button variant="soft" size="xl" className="pointer-events-auto" onClick={() => stack.onSlice(() => tumor.largest)}>
          <Crosshair aria-hidden="true" />
          Jump to tumor
        </Button>
      ) : null}
    </div>
  );
}

/** Where front, back, head, feet, left and right are. Fixed to the viewer, not to the image. */
export function OrientationLetters({ plane }: { plane: Plane }) {
  const { left, right, top, bottom } = LAYOUT[plane].letters;
  const places = [
    ["left", left, "left-2 top-1/2 -translate-y-1/2"],
    ["right", right, "right-2 top-1/2 -translate-y-1/2"],
    ["top", top, "top-2 left-1/2 -translate-x-1/2"],
    ["bottom", bottom, "bottom-2 left-1/2 -translate-x-1/2"],
  ] as const;
  return (
    <div aria-hidden="true" className="pointer-events-none">
      {places.map(([edge, letter, place]) => (
        <span
          key={edge}
          data-testid={`letter-${edge}`}
          className={`absolute rounded-sm bg-viewer/75 px-1.5 text-sm font-medium text-text ${place}`}
        >
          {letter}
        </span>
      ))}
    </div>
  );
}

export function SliceSlider({ stack }: { stack: Stack }) {
  const id = useId();
  const { index, count, tumor } = stack;
  const share = (slice: number) => (count > 1 ? (slice / (count - 1)) * 100 : 0);
  return (
    <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-4.5 gap-y-1 text-13">
      <Button
        size="xl"
        variant="soft"
        className="row-span-2 w-26"
        aria-label={stack.playing ? "Pause slices" : "Play slices"}
        disabled={count < 2}
        onClick={stack.onPlay}
      >
        {stack.playing ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
        {stack.playing ? "Pause" : "Play"}
      </Button>
      <label htmlFor={id} className="text-muted">
        Slice
      </label>
      <span className="text-text" data-testid="slice">
        {index + 1} of {count}
      </span>
      <div className="col-span-2">
        <input
          id={id}
          type="range"
          className="viewer-slider block"
          style={{ "--fill": `${share(index)}%` } as CSSProperties}
          min={1}
          max={count}
          step={1}
          value={index + 1}
          aria-valuetext={sliceLabel(stack)}
          onChange={(event) => {
            const slice = Number(event.target.value) - 1;
            stack.onSlice(() => slice);
          }}
        />
        {/* The slices with tumor, under the slider. Inset by half the thumb, like its travel. */}
        {tumor ? (
          <div aria-hidden="true" className="relative mx-[7px] h-1">
            <div
              className={cn("absolute h-full min-w-1 rounded-sm", stack.divided ? "bg-muted" : "bg-tumor")}
              style={{ left: `${share(tumor.first)}%`, width: `${share(tumor.last) - share(tumor.first)}%` }}
            />
          </div>
        ) : null}
      </div>
    </div>
  );
}
