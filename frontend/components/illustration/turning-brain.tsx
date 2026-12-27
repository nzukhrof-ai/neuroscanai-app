"use client";

import { Pause, Play } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent, type PointerEvent } from "react";
import { createPortal } from "react-dom";

import { cn } from "@/lib/utils";

import brain from "./brain-turn.webp";

// An illustration, the same for every patient (credits: brain_credits.txt). One picture holds all 72
// views, 5 degrees apart, in 9 columns and 8 rows; turning it moves the picture behind a window.

/** The one file with all views, for a page that loads it itself before it shows the brain. */
export const TURNING_PICTURE = brain.src;
/** The ring round the brain, also for a still picture in its place. */
export const BRAIN_RING = "stage-ring relative flex aspect-square w-full max-w-78 items-center justify-center rounded-full";

const COLUMNS = 9;
const ROWS = 8;
export const FRAMES = COLUMNS * ROWS;
/** One turn in about 8 seconds. */
export const FRAME_MS = 110;
/** So many pixels of dragging turn it by one frame. */
const DRAG_PIXELS = 6;

function frameStyle(frame: number, picture: string = brain.src) {
  const column = frame % COLUMNS;
  const row = Math.floor(frame / COLUMNS);
  return {
    backgroundImage: `url("${picture}")`,
    backgroundSize: `${COLUMNS * 100}% ${ROWS * 100}%`,
    backgroundPosition: `${(column * 100) / (COLUMNS - 1)}% ${(row * 100) / (ROWS - 1)}%`,
  };
}

/** The first view, for the button that leads back to the brain. */
export function BrainThumbnail() {
  return <span aria-hidden="true" className="block size-full" style={frameStyle(0)} />;
}

const REDUCED = "(prefers-reduced-motion: reduce)";
function watchReduced(changed: () => void) {
  const query = window.matchMedia?.(REDUCED);
  query?.addEventListener("change", changed);
  return () => query?.removeEventListener("change", changed);
}
const isReduced = () => window.matchMedia?.(REDUCED).matches ?? false;

/**
 * Turns by itself until it is paused, dragged with the pointer or moved with the arrow keys. For people
 * who asked for reduced motion it stands still until they press the button themselves.
 */
export function TurningBrain({
  controls,
  className,
  caption = "Illustration, not this patient's scan",
  picture,
}: {
  controls: HTMLElement | null;
  className?: string;
  /** null where there is no patient (the pages before sign-in). */
  caption?: string | null;
  /** The address of the file, where the page has loaded it itself. */
  picture?: string;
}) {
  const reduced = useSyncExternalStore(watchReduced, isReduced, () => true);
  const [chosen, setChosen] = useState<boolean | null>(null);
  const [frame, setFrame] = useState(0);
  const [held, setHeld] = useState(false);
  const from = useRef(0);
  const turning = chosen ?? !reduced;
  const moving = turning && !held;

  const turn = (by: number) => setFrame((now) => (((now + by) % FRAMES) + FRAMES) % FRAMES);

  useEffect(() => {
    if (!moving) return;
    const timer = setInterval(() => setFrame((now) => (now + 1) % FRAMES), FRAME_MS);
    return () => clearInterval(timer);
  }, [moving]);

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    from.current = event.clientX;
    setHeld(true);
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove = (event: PointerEvent) => {
    if (!held) return;
    const frames = Math.trunc((event.clientX - from.current) / DRAG_PIXELS);
    if (frames === 0) return;
    from.current += frames * DRAG_PIXELS;
    turn(frames);
  };
  const letGo = () => setHeld(false);

  const onKeyDown = (event: KeyboardEvent) => {
    const by = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[event.key];
    if (!by) return;
    event.preventDefault();
    setChosen(false); // or it would turn away again at once
    turn(by);
  };

  const button = (
    <button
      type="button"
      onClick={() => setChosen(!turning)}
      className="flex size-11 shrink-0 items-center justify-center rounded-full bg-stage-control text-stage-text hover:bg-stage-control-hover"
      aria-label={turning ? "Pause the turning brain" : "Turn the brain"}
    >
      {turning ? <Pause className="size-4 fill-current" aria-hidden="true" /> : <Play className="size-4 fill-current" aria-hidden="true" />}
    </button>
  );

  return (
    <>
      {controls ? createPortal(button, controls) : null}
      <div className={cn(BRAIN_RING, className)}>
        <svg
          aria-hidden="true"
          viewBox="0 0 400 400"
          fill="none"
          strokeLinecap="round"
          className="pointer-events-none absolute inset-0 size-full animate-[spin_9s_linear_infinite] text-stage-arc"
          style={{ animationPlayState: moving ? "running" : "paused" }}
        >
          <path d="M378 168A181 181 0 0 1 341 313" stroke="currentColor" strokeWidth="4" />
          <path d="M342 314A181 181 0 0 1 318 338" stroke="currentColor" strokeOpacity="0.35" strokeWidth="4" />
          <path d="M20 219A181 181 0 0 1 29 141" stroke="#8b9098" strokeWidth="3" />
          <path d="M160 23A181 181 0 0 1 200 19" stroke="#5b8cff" strokeWidth="3" />
        </svg>
        <div
          role="slider"
          tabIndex={0}
          aria-label="Turn the brain illustration"
          aria-valuemin={0}
          aria-valuemax={355}
          // While it turns by itself, a screen reader must not read every step.
          aria-valuenow={moving ? 0 : frame * 5}
          aria-valuetext={moving ? "Turning" : `${frame * 5} degrees`}
          data-frame={frame}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={letGo}
          onPointerCancel={letGo}
          onKeyDown={onKeyDown}
          className="aspect-square w-[84%] cursor-grab touch-pan-y rounded-full select-none active:cursor-grabbing"
          style={frameStyle(frame, picture)}
        />
      </div>
      {caption ? <p className="text-center text-13 text-stage-muted">{caption}</p> : null}
    </>
  );
}
