"use client";

import { useMemo, useState } from "react";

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

/**
 * A 3D scan, one slice at a time, in three planes. Opens where the tumor is largest, or in the
 * middle without one. Zoom, window and level, and the outline come from the 2D viewer.
 */
export function SliceViewer({
  volume,
  mask,
  noTumor,
  oriented,
}: {
  volume: GreyVolume;
  mask: VolumeMask | null;
  /** The analysis found none (and not: the outline could not be loaded). */
  noTumor: boolean;
  /** The file records its orientation; otherwise no edge is marked (D104). */
  oriented: boolean;
}) {
  const [plane, setPlane] = useState<Plane>("axial");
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
  const image = useMemo(() => greySlice(volume, plane, index), [volume, plane, index]);
  const maskImage = useMemo(() => (mask ? maskSlice(mask, plane, index) : null), [mask, plane, index]);

  return (
    <ImageViewer
      image={image}
      mask={maskImage}
      stack={{
        plane,
        index,
        count,
        tumor: mask?.tumor[plane] ?? null,
        noTumor,
        oriented,
        onPlane: setPlane,
        onSlice: (change) =>
          setSlices((now) => ({ ...now, [plane]: Math.min(Math.max(change(now[plane]), 0), count - 1) })),
      }}
    />
  );
}
