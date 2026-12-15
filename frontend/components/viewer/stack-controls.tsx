import { Crosshair } from "lucide-react";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { LAYOUT, PLANES, type Plane, type TumorSlices } from "@/lib/viewer/volume-3d";

/** What the viewer needs to know about the slices around the one it shows. */
export interface Stack {
  plane: Plane;
  /** 0 is the first slice; shown to people counting from 1. */
  index: number;
  count: number;
  tumor: TumorSlices | null;
  noTumor: boolean;
  /** Whether the directions are known, so the edges can be marked. */
  oriented: boolean;
  onPlane: (plane: Plane) => void;
  onSlice: (change: (now: number) => number) => void;
}

const PLANE_NAMES: Record<Plane, string> = { axial: "Axial", coronal: "Coronal", sagittal: "Sagittal" };

export function sliceLabel({ plane, index, count }: Stack): string {
  return `${PLANE_NAMES[plane]} slice ${index + 1} of ${count}`;
}

export function PlaneBar({ stack }: { stack: Stack }) {
  const { tumor } = stack;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border px-3 py-2">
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
    <div className="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 border-t border-border px-4 py-3 text-13">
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
              className="absolute h-full min-w-1 rounded-sm bg-tumor"
              style={{ left: `${share(tumor.first)}%`, width: `${share(tumor.last) - share(tumor.first)}%` }}
            />
          </div>
        ) : null}
      </div>
    </div>
  );
}
