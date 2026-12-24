"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import {
  greySlice,
  maskSlice,
  PLANES,
  sliceCount,
  type GreyVolume,
  type Plane,
  type VolumeMask,
} from "@/lib/viewer/volume-3d";

import { ImageViewer } from "./image-viewer";
import type { Sequence } from "./stack-controls";

/** Playing the slices: 10 a second, so a 155-slice scan takes about 15 seconds. */
export const CINE_STEP_MS = 100;

type SecondVolume =
  | { state: "none" | "loading" }
  | { state: "ready"; volume: GreyVolume }
  | { state: "failed"; message: string };

/**
 * A 3D scan, one slice at a time, in three planes. Opens where the tumor is largest, or in the
 * middle without one. Zoom, window and level, and the outline come from the 2D viewer. "Play" goes
 * through the slices at a steady speed and stops at the last one; any other way of choosing a slice
 * stops it. A 3D study can show its T2 instead of the T1C, on the same slice with the same outline.
 */
export function SliceViewer({
  volume,
  mask,
  noTumor,
  oriented,
  divided = false,
  loadT2,
}: {
  volume: GreyVolume;
  mask: VolumeMask | null;
  /** The analysis found none (and not: the outline could not be loaded). */
  noTumor: boolean;
  /** The file records its orientation; otherwise no edge is marked (D104). */
  oriented: boolean;
  /** The mask tells tumor core and edema apart (the real 3D models, D145). */
  divided?: boolean;
  /** Fetches the T2 of a 3D study, only when it is asked for. Fails with a text to show. */
  loadT2?: (t1c: GreyVolume, signal: AbortSignal) => Promise<GreyVolume>;
}) {
  const [plane, setPlane] = useState<Plane>("axial");
  const [playing, setPlaying] = useState(false);
  const [wanted, setWanted] = useState<Sequence>("t1c");
  const [t2, setT2] = useState<SecondVolume>({ state: "none" });
  const loading = useRef<AbortController | null>(null);
  useEffect(() => () => loading.current?.abort(), []);
  const [slices, setSlices] = useState(
    () =>
      Object.fromEntries(
        PLANES.map((name) => [
          name,
          mask ? mask.tumor[name].largest : Math.floor(sliceCount(volume.dims, name) / 2),
        ]),
      ) as Record<Plane, number>,
  );

  const index = slices[plane];
  const count = sliceCount(volume.dims, plane);
  const shown = wanted === "t2" && t2.state === "ready" ? t2.volume : volume;
  const image = useMemo(() => greySlice(shown, plane, index), [shown, plane, index]);
  const maskImage = useMemo(() => (mask ? maskSlice(mask, plane, index) : null), [mask, plane, index]);

  const running = playing && index < count - 1;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(
      () => setSlices((now) => ({ ...now, [plane]: Math.min(now[plane] + 1, count - 1) })),
      CINE_STEP_MS,
    );
    return () => clearInterval(timer);
  }, [running, plane, count]);

  function onPlay() {
    if (running) {
      setPlaying(false);
      return;
    }
    if (index >= count - 1) setSlices((now) => ({ ...now, [plane]: 0 })); // at the end: once more
    setPlaying(true);
  }

  function onSequence(sequence: Sequence) {
    setWanted(sequence);
    if (sequence !== "t2" || !loadT2 || t2.state === "loading" || t2.state === "ready") return;
    const leaving = new AbortController();
    loading.current = leaving;
    setT2({ state: "loading" });
    loadT2(volume, leaving.signal).then(
      (loaded) => {
        if (!leaving.signal.aborted) setT2({ state: "ready", volume: loaded });
      },
      (error: unknown) => {
        if (leaving.signal.aborted) return;
        setT2({ state: "failed", message: error instanceof Error ? error.message : "" });
      },
    );
  }

  return (
    <ImageViewer
      image={image}
      mask={maskImage}
      parts={divided ? mask?.parts : undefined}
      stack={{
        plane,
        index,
        count,
        tumor: mask?.tumor[plane] ?? null,
        noTumor,
        divided,
        oriented,
        playing: running,
        onPlay,
        sequences: loadT2
          ? {
              shown: shown === volume ? "t1c" : "t2",
              loading: wanted === "t2" && t2.state === "loading",
              problem: wanted === "t2" && t2.state === "failed" ? t2.message : null,
              onSequence,
            }
          : undefined,
        onPlane: (next) => {
          setPlaying(false);
          setPlane(next);
        },
        onSlice: (change) => {
          setPlaying(false);
          setSlices((now) => ({ ...now, [plane]: Math.min(Math.max(change(now[plane]), 0), count - 1) }));
        },
      }}
    />
  );
}
