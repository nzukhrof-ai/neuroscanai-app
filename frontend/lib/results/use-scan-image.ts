"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, UNEXPECTED_ERROR, waitText } from "@/lib/api/errors";
import { scansApi, type Scan } from "@/lib/api/scans";
import { readImage, readMask, type GreyImage, type MaskImage } from "@/lib/viewer/image-2d";
import { ImageError } from "@/lib/viewer/nifti";

export type ScanImageState =
  | { state: "loading" }
  | { state: "failed"; message: string }
  /** `maskProblem`: there should be an outline, but it could not be shown. Never left unsaid. */
  | { state: "ready"; image: GreyImage; mask: MaskImage | null; maskProblem: string | null };

function problemText(error: unknown): string {
  if (error instanceof ImageError) return error.message;
  if (!(error instanceof ApiError)) return UNEXPECTED_ERROR;
  return error.retryAfter === null ? error.message : `${error.message} ${waitText(error.retryAfter)}`;
}

/** The image of a finished 2D scan and, if a tumor was found, its mask. */
export function useScanImage(client: ApiClient, scan: Scan): [ScanImageState, () => void] {
  const scans = useMemo(() => scansApi(client), [client]);
  const [state, setState] = useState<ScanImageState>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);
  const { id } = scan;
  const isPng = scan.upload_format === "png" || scan.upload_format === "jpeg";
  const hasMask = Boolean(scan.facts?.mask_file);

  useEffect(() => {
    const leaving = new AbortController();
    const { signal } = leaving;
    const load = async () => {
      // Both at once; the mask's own failure is looked at only after the image is there.
      const maskFile = hasMask ? scans.mask(id, signal) : null;
      maskFile?.catch(() => undefined);
      const image = await readImage(await scans.image(id, signal), isPng);
      let mask: MaskImage | null = null;
      let maskProblem: string | null = null;
      try {
        if (maskFile) mask = await readMask(await maskFile, isPng, image);
      } catch (error) {
        maskProblem = problemText(error);
      }
      if (!signal.aborted) setState({ state: "ready", image, mask, maskProblem });
    };
    load().catch((error: unknown) => {
      if (!signal.aborted) setState({ state: "failed", message: problemText(error) });
    });
    return () => leaving.abort();
  }, [scans, id, isPng, hasMask, attempt]);

  const retry = useCallback(() => {
    setState({ state: "loading" });
    setAttempt((n) => n + 1);
  }, []);
  return [state, retry];
}
