"use client";

import { useEffect, useRef, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { scansApi } from "@/lib/api/scans";
import { imageProblem } from "@/lib/results/use-scan-image";
import { evidencePicture, type Evidence, type EvidencePicture } from "@/lib/viewer/evidence";
import { readNiftiGz } from "@/lib/viewer/nifti";
import { readVolume, readVolumeMask } from "@/lib/viewer/volume-3d";

/** The scan, its tumor outline and the region map: fetched once, when the first slice is opened. */
export function evidenceLoader(client: ApiClient, id: string): () => Promise<Evidence> {
  let asked: Promise<Evidence> | null = null;
  const load = async (): Promise<Evidence> => {
    const scans = scansApi(client);
    const [image, outline, regions] = await Promise.all([scans.image(id), scans.mask(id), scans.atlasRegions()]);
    const volume = await readVolume(image);
    const mask = await readVolumeMask(outline, volume);
    const { data, ...map } = await readNiftiGz(regions);
    const fits = data instanceof Uint8Array && map.dims.every((n, i) => n === volume.dims[i]);
    return { volume, mask, atlas: fits ? { ...map, data } : null };
  };
  return () => {
    asked ??= load().catch((error: unknown) => {
      asked = null; // the next opening tries again
      throw error;
    });
    return asked;
  };
}

type State = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; picture: EvidencePicture; coloured: boolean };

/** The tumor outline and the place a sentence names, on one axial slice (D211). */
export function EvidenceSlice({ load, labels, place }: { load: () => Promise<Evidence>; labels: number[]; place: string }) {
  const [state, setState] = useState<State>({ state: "loading" });
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let left = false;
    load().then(
      (evidence) => {
        if (left) return;
        setState({ state: "ready", picture: evidencePicture(evidence, labels), coloured: evidence.atlas !== null });
      },
      (error: unknown) => {
        if (!left) setState({ state: "failed", message: imageProblem(error) });
      },
    );
    return () => {
      left = true;
    };
  }, [load, labels]);

  useEffect(() => {
    if (state.state !== "ready") return;
    const { width, height, pixels } = state.picture;
    canvas.current?.getContext("2d")?.putImageData(new ImageData(pixels, width, height), 0, 0);
  }, [state]);

  if (state.state === "loading") {
    return (
      <p role="status" className="text-13 text-muted">
        Loading the slice
      </p>
    );
  }
  if (state.state === "failed") return <p className="text-13 text-error">The slice could not be shown. {state.message}</p>;

  const { width, height, pixelRatio, index, count, inside } = state.picture;
  const slice = `Axial slice ${index + 1} of ${count}`;
  return (
    <figure className="grid w-full max-w-75 content-start gap-2.5">
      <div className="relative overflow-hidden rounded-xl bg-viewer">
        <canvas
          ref={canvas}
          width={width}
          height={height}
          role="img"
          aria-label={`${slice} with the tumor outline${state.coloured ? ` and the area named in the sentence: ${place}` : ""}`}
          className="block w-full"
          style={{ aspectRatio: `${width} / ${height * pixelRatio}` }}
        />
        <span aria-hidden="true" className="absolute top-1/2 left-1.5 -translate-y-1/2 text-xs font-medium text-white">
          R
        </span>
        <span aria-hidden="true" className="absolute top-1/2 right-1.5 -translate-y-1/2 text-xs font-medium text-white">
          L
        </span>
      </div>
      <figcaption className="text-xs text-muted">
        <p>
          {slice}. Cyan line: measured tumor.
          {state.coloured ? ` Blue area: ${place}.` : ""}
          {state.coloured && !inside ? " No part of the measured tumor is in the blue area." : ""}
        </p>
        {state.coloured ? <p className="mt-0.5">Region map from the SRI24 atlas, CC BY-SA.</p> : null}
      </figcaption>
    </figure>
  );
}
