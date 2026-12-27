"use client";

import { useEffect, useMemo, useRef } from "react";

import type { ApiClient } from "@/lib/api/client";
import type { Scan } from "@/lib/api/scans";
import { useScanImage } from "@/lib/results/use-scan-image";
import { slicePicture } from "@/lib/viewer/slice-picture";
import { LAYOUT, type GreyVolume, type VolumeMask } from "@/lib/viewer/volume-3d";

export type ShownPlane = "axial" | "sagittal";

const NAMES: Record<ShownPlane, string> = { axial: "Axial", sagittal: "Sagittal" };

function Slice({ volume, mask, scan, plane }: { volume: GreyVolume; mask: VolumeMask | null; scan: Scan; plane: ShownPlane }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const divided = Boolean(scan.analyzer?.volumes);
  const picture = useMemo(() => slicePicture(volume, mask, plane, divided), [volume, mask, plane, divided]);
  const { width, height, pixelRatio, pixels, index, count } = picture;
  useEffect(() => {
    canvas.current?.getContext("2d")?.putImageData(new ImageData(pixels, width, height), 0, 0);
  }, [pixels, width, height]);

  const text = `${NAMES[plane]} slice ${index + 1} of ${count}`;
  const { left, right } = LAYOUT[plane].letters;
  return (
    <figure className="grid w-full justify-items-center gap-2">
      <div className="relative w-full max-w-78 overflow-hidden rounded-md bg-viewer">
        <canvas
          ref={canvas}
          width={width}
          height={height}
          role="img"
          aria-label={`${text} of this patient's scan${mask ? ", with the tumor outline" : ""}`}
          className="mx-auto block max-h-78 max-w-full"
          style={{ aspectRatio: `${width} / ${height * pixelRatio}` }}
        />
        {/* Without a recorded orientation no edge is marked (D104). */}
        {scan.orientation_warning === null ? (
          <>
            <span className="absolute top-1/2 left-2 -translate-y-1/2 text-xs font-medium text-white">{left}</span>
            <span className="absolute top-1/2 right-2 -translate-y-1/2 text-xs font-medium text-white">{right}</span>
          </>
        ) : null}
      </div>
      <figcaption className="grid justify-items-center gap-1 text-center text-13 text-stage-muted">
        <span>This patient&apos;s scan. {text}</span>
        {mask ? (
          <span className="flex flex-wrap justify-center gap-x-3">
            {!divided || mask.parts.core ? (
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="size-2.5 rounded-xs bg-tumor" />
                {divided ? "Tumor core" : "Tumor"}
              </span>
            ) : null}
            {divided && mask.parts.edema ? (
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="size-2.5 rounded-xs bg-edema" />
                Edema
              </span>
            ) : null}
          </span>
        ) : scan.facts?.tumor_present === false ? (
          <span>No tumor was found, so there is no outline.</span>
        ) : null}
      </figcaption>
    </figure>
  );
}

/**
 * The patient's own scan with its outline. Put on the page only after a click on Axial or Sagittal:
 * the files are large and every view is in the audit log. Both planes come from the same download.
 */
export function RealSlice({ client, scan, plane }: { client: ApiClient; scan: Scan; plane: ShownPlane }) {
  const [state, retry] = useScanImage(client, scan);
  const again = (
    <button
      type="button"
      onClick={retry}
      className="h-9 rounded-button bg-stage-control px-4 font-medium text-stage-text hover:bg-stage-control-hover"
    >
      Try again
    </button>
  );
  if (state.state === "loading") {
    return (
      <p role="status" className="text-center text-stage-muted">
        Loading this patient&apos;s scan. A 3D scan can take a while.
      </p>
    );
  }
  if (state.state === "failed" || state.picture.kind !== "3d") {
    return (
      <div className="grid justify-items-center gap-3 text-center">
        <p role="alert">The slice could not be shown. {state.state === "failed" ? state.message : null}</p>
        {again}
      </div>
    );
  }
  return (
    <>
      <Slice volume={state.picture.volume} mask={state.picture.mask} scan={scan} plane={plane} />
      {state.maskProblem ? (
        <div className="grid justify-items-center gap-2 text-center text-13">
          <p role="alert">The tumor outline is missing from this image. {state.maskProblem}</p>
          {again}
        </div>
      ) : null}
    </>
  );
}
