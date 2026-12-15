"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, UNEXPECTED_ERROR } from "@/lib/api/errors";
import { isScanId, scansApi, type Scan } from "@/lib/api/scans";

export type ScanState =
  | { state: "loading" }
  /** No such scan, or someone else's: the API does not say which (SECURITY.md section 5). */
  | { state: "missing" }
  | { state: "problem"; message: string }
  /** `problem`: the last check failed; what is shown may be old. The next check follows by itself. */
  | { state: "ready"; scan: Scan; problem: string | null };

const OFTEN_MS = 1500;
const SELDOM_MS = 4000;
const OFTEN_FOR_MS = 30_000;

export function isRunning(scan: Scan): boolean {
  return scan.status === "queued" || scan.status === "processing";
}

/** A scan by the id in the address, asked again every few seconds until it is finished. */
export function useScan(client: ApiClient, id: string): [ScanState, () => void] {
  const scans = useMemo(() => scansApi(client), [client]);
  const [state, setState] = useState<ScanState>(() => ({ state: isScanId(id) ? "loading" : "missing" }));
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!isScanId(id)) return;
    const leaving = new AbortController();
    const started = Date.now();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let known: Scan | null = null;

    const later = () => {
      timer = setTimeout(() => void ask(), Date.now() - started < OFTEN_FOR_MS ? OFTEN_MS : SELDOM_MS);
    };
    const ask = async () => {
      try {
        const scan = await scans.get(id, leaving.signal);
        if (leaving.signal.aborted) return;
        known = scan;
        setState({ state: "ready", scan, problem: null });
        if (isRunning(scan)) later();
      } catch (error) {
        if (leaving.signal.aborted) return;
        const status = error instanceof ApiError ? error.status : null;
        if (status === 401) return; // signed out: the page guard takes over
        if (status === 404) {
          setState({ state: "missing" });
          return;
        }
        const message = error instanceof ApiError ? error.message : UNEXPECTED_ERROR;
        if (known) {
          setState({ state: "ready", scan: known, problem: message });
          later();
        } else {
          setState({ state: "problem", message });
        }
      }
    };
    void ask();
    return () => {
      leaving.abort();
      clearTimeout(timer);
    };
  }, [scans, id, attempt]);

  const retry = useCallback(() => {
    setState({ state: "loading" });
    setAttempt((n) => n + 1);
  }, []);
  return [state, retry];
}
