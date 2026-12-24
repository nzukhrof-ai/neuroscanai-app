import { Crosshair, Pause, Play } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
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
  const { tumor, sequences } = stack;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border px-3 py-2">
      {sequences ? (
        <div role="group" aria-label="Sequence" className="flex gap-1">
          {(["t1c", "t2"] as const).map((sequence) => (
            <Button
              key={sequence}
              size="sm"
              variant="ghost"
              aria-pressed={sequences.shown === sequence}
              className="text-muted aria-pressed:bg-surface-hover aria-pressed:text-text"
              onClick={() => sequences.onSequence(sequence)}
            >
              {SEQUENCE_NAMES[sequence]}
            </Button>
          ))}
        </div>
      ) : null}
      <div role="group" aria-label="Plane" className="flex gap-1">
        {PLANES.map((plane) => (
          <Button
            key={plane}
            size="sm"
            variant="ghost"
            aria-pressed={stack.plane === plane}
            className="text-muted aria-pressed:bg-surface-hover aria-pressed:text-text"
            onClick={() => stack.onPlane(plane)}
          >
            {PLANE_NAMES[plane]}
          </Button>
        ))}
      </div>
      {tumor ? (
        <div className="ml-auto flex items-center gap-3">
          <span className="text-13 text-muted">
            {tumor.first === tumor.last
              ? `Tumor on slice ${tumor.first + 1}`
              : `Tumor on slices ${tumor.first + 1} to ${tumor.last + 1}`}
          </span>
          <Button size="sm" variant="secondary" onClick={() => stack.onSlice(() => tumor.largest)}>
            <Crosshair aria-hidden="true" />
            Jump to tumor
          </Button>
        </div>
      ) : stack.noTumor ? (
        <p className="ml-auto text-13 text-muted">No tumor found, so there is no outline.</p>
      ) : null}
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
    <div className="grid grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-1 border-t border-border px-4 py-3 text-13">
      <Button
        size="sm"
        variant="secondary"
        className="row-span-2 w-24"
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
