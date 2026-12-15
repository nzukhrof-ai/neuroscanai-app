"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, UNEXPECTED_ERROR, waitText } from "@/lib/api/errors";
import { scansApi, type Scan } from "@/lib/api/scans";
import { readImage, readMask, type GreyImage, type MaskImage } from "@/lib/viewer/image-2d";
import { ImageError } from "@/lib/viewer/nifti";
import { readVolume, readVolumeMask, type GreyVolume, type VolumeMask } from "@/lib/viewer/volume-3d";

export type ScanPicture =
  | { kind: "2d"; image: GreyImage; mask: MaskImage | null }
  | { kind: "3d"; volume: GreyVolume; mask: VolumeMask | null };

export type ScanImageState =
  | { state: "loading" }
  | { state: "failed"; message: string }
  /** `maskProblem`: there should be an outline, but it could not be shown. Never left unsaid. */
  | { state: "ready"; picture: ScanPicture; maskProblem: string | null };

function problemText(error: unknown): string {
  if (error instanceof ImageError) return error.message;
  if (!(error instanceof ApiError)) return UNEXPECTED_ERROR;
  if (error.status !== 429 || error.retryAfter === null) return error.message;
  return `${error.message} ${waitText(error.retryAfter)}`;
}

/** The image or volume of a finished scan and, if a tumor was found, its mask. */
export function useScanImage(client: ApiClient, scan: Scan): [ScanImageState, () => void] {
  const scans = useMemo(() => scansApi(client), [client]);
  const [state, setState] = useState<ScanImageState>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);
  const { id } = scan;
  const isPng = scan.upload_format === "png" || scan.upload_format === "jpeg";
  const is3d = scan.input_type === "3d_volume";
  const hasMask = Boolean(scan.facts?.mask_file);

  useEffect(() => {
    const leaving = new AbortController();
    const { signal } = leaving;
    const load = async () => {
      // Both at once; the mask's own failure is looked at only after the image is there.
      const maskFile = hasMask ? scans.mask(id, signal) : null;
      maskFile?.catch(() => undefined);
      const file = await scans.image(id, signal);
      let maskProblem: string | null = null;
      const maskOrProblem = async <T>(read: (file: ArrayBuffer) => Promise<T>): Promise<T | null> => {
        try {
          return maskFile ? await read(await maskFile) : null;
        } catch (error) {
          maskProblem = problemText(error);
          return null;
        }
      };
      let picture: ScanPicture;
      if (is3d) {
        const volume = await readVolume(file);
        picture = { kind: "3d", volume, mask: await maskOrProblem((mask) => readVolumeMask(mask, volume)) };
      } else {
        const image = await readImage(file, isPng);
        picture = { kind: "2d", image, mask: await maskOrProblem((mask) => readMask(mask, isPng, image)) };
      }
      if (!signal.aborted) setState({ state: "ready", picture, maskProblem });
    };
    load().catch((error: unknown) => {
      if (!signal.aborted) setState({ state: "failed", message: problemText(error) });
    });
    return () => leaving.abort();
  }, [scans, id, isPng, is3d, hasMask, attempt]);

  const retry = useCallback(() => {
    setState({ state: "loading" });
    setAttempt((n) => n + 1);
  }, []);
  return [state, retry];
}
