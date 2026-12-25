"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, UNEXPECTED_ERROR, waitText } from "@/lib/api/errors";
import { scansApi } from "@/lib/api/scans";

import { inspectImage, SelectionError, type ImageSelection } from "./selection";

// One 2D upload from choice to answer (a 3D study: use-study-upload.ts): choose -> check -> refresh the session ->
// send. Everything after a choice runs under one AbortController, so cancelling, choosing again
// and leaving the page all stop the same thing.

export type UploadState =
  | { step: "empty"; problem: string | null }
  | { step: "checking" }
  | { step: "ready"; selection: ImageSelection; problem: string | null; cancelled: boolean }
  | { step: "sending"; selection: ImageSelection; done: number; total: number }
  /** Every byte is sent; waiting for the server's answer. Too late to cancel. */
  | { step: "finishing"; selection: ImageSelection }
  | { step: "done"; scanId: string };

export function problemText(error: unknown): string {
  if (error instanceof SelectionError) return error.message;
  if (!(error instanceof ApiError)) return UNEXPECTED_ERROR;
  if (error.status !== 429 || error.retryAfter === null) return error.message;
  return `${error.message} ${waitText(error.retryAfter)}`;
}

export function useUpload(client: ApiClient) {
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
        const selection = await inspectImage(await files, signal);
        if (!signal.aborted) setState({ step: "ready", selection, problem: null, cancelled: false });
      } catch (error) {
        if (!signal.aborted) setState({ step: "empty", problem: problemText(error) });
      }
    },
    [restart],
  );

  const send = useCallback(
    async (selection: ImageSelection) => {
      const signal = restart();
      const show = (next: UploadState) => {
        if (!signal.aborted) setState(next);
      };
      try {
        show({ step: "sending", selection, done: 0, total: selection.bytes });
        const { scan_id } = await scans.upload(selection.file, {
          signal,
          onProgress: (done, total) => show({ step: "sending", selection, done, total }),
          onSent: () => show({ step: "finishing", selection }),
        });
        show({ step: "done", scanId: scan_id });
      } catch (error) {
        show({ step: "ready", selection, problem: problemText(error), cancelled: false });
      }
    },
    [restart, scans],
  );

  /** Stops the upload and keeps the choice, so it can be sent again. */
  const cancel = useCallback(
    (selection: ImageSelection) => {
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
