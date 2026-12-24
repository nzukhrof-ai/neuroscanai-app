"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, UNEXPECTED_ERROR, waitText } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";

import { checkForImage, inspectFiles, SelectionError, type Selection } from "./selection";
import { zipInBackground } from "./zip-in-background";

// One 2D upload from choice to answer (a 3D study: use-study-upload.ts): choose -> check -> (zip a series) -> refresh the session ->
// send. Everything after a choice runs under one AbortController, so cancelling, choosing again
// and leaving the page all stop the same thing.

export type UploadState =
  | { step: "empty"; problem: string | null }
  | { step: "checking" }
  | { step: "ready"; selection: Selection; problem: string | null; cancelled: boolean }
  | { step: "preparing"; selection: Selection; done: number; total: number }
  | { step: "sending"; selection: Selection; done: number; total: number }
  /** Every byte is sent; waiting for the server's answer. Too late to cancel. */
  | { step: "finishing"; selection: Selection }
  | { step: "done"; scanId: string };

export function problemText(error: unknown): string {
  if (error instanceof SelectionError) return error.message;
  if (!(error instanceof ApiError)) return UNEXPECTED_ERROR;
  if (error.status !== 429 || error.retryAfter === null) return error.message;
  return `${error.message} ${waitText(error.retryAfter)}`;
}

/** Tests replace the background thread, which jsdom does not have. */
export type Zipper = typeof zipInBackground;

export function useUpload(client: ApiClient, zipper: Zipper = zipInBackground) {
  const scans = useMemo(() => scansApi(client), [client]);
  const [state, setState] = useState<UploadState>({ step: "empty", problem: null });
  const running = useRef<AbortController | null>(null);

  /** Stops whatever runs and returns the signal of the next thing. */
  const restart = useCallback(() => {
    running.current?.abort();
    running.current = new AbortController();
    return running.current.signal;
  }, []);

  useEffect(() => () => running.current?.abort(), []); // leaving the page stops the upload

  /** `files` may still be loading (a dropped folder). */
  const choose = useCallback(
    async (files: readonly File[] | Promise<readonly File[]>) => {
      const signal = restart();
      setState({ step: "checking" });
      try {
        const selection = checkForImage(await inspectFiles(await files, signal));
        if (!signal.aborted) setState({ step: "ready", selection, problem: null, cancelled: false });
      } catch (error) {
        if (!signal.aborted) setState({ step: "empty", problem: problemText(error) });
      }
    },
    [restart],
  );

  const send = useCallback(
    async (selection: Selection) => {
      const signal = restart();
      const show = (next: UploadState) => {
        if (!signal.aborted) setState(next);
      };
      try {
        let body: Blob;
        if (selection.kind === "series") {
          const total = selection.bytes;
          show({ step: "preparing", selection, done: 0, total });
          body = await zipper(selection.files, {
            signal,
            onProgress: (done) => show({ step: "preparing", selection, done, total }),
          });
        } else {
          body = selection.file;
        }
        signal.throwIfAborted();
        show({ step: "sending", selection, done: 0, total: body.size });
        const { scan_id } = await scans.upload(body, {
          signal,
          onProgress: (done, total) => show({ step: "sending", selection, done, total }),
          onSent: () => show({ step: "finishing", selection }),
        });
        show({ step: "done", scanId: scan_id });
      } catch (error) {
        show({ step: "ready", selection, problem: problemText(error), cancelled: false });
      }
    },
    [restart, scans, zipper],
  );

  /** Stops the upload and keeps the choice, so it can be sent again. */
  const cancel = useCallback(
    (selection: Selection) => {
      restart();
      setState({ step: "ready", selection, problem: null, cancelled: true });
    },
    [restart],
  );

  const clear = useCallback(() => {
    restart();
    setState({ step: "empty", problem: null });
  }, [restart]);

  return { state, choose, send, cancel, clear };
}
