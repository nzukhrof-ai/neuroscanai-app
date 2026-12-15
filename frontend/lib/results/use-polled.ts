"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, problemText } from "@/lib/api/errors";
import { isScanId } from "@/lib/api/scans";

export type Polled<T> =
  | { state: "loading" }
  /**
   * Answered 404: no such scan, or someone else's (the API does not say which, SECURITY.md section
   * 5). `detail` is the API's text; null when the address holds no scan id at all.
   */
  | { state: "missing"; detail: string | null }
  | { state: "problem"; message: string }
  /** `problem`: the last check failed; what is shown may be old. The next check follows by itself. */
  | { state: "ready"; value: T; problem: string | null };

const OFTEN_MS = 1500;
const SELDOM_MS = 4000;
const OFTEN_FOR_MS = 30_000;

/**
 * Something about the scan whose id is in the address, asked again every few seconds while it is
 * running. `ask` and `isRunning` must stay the same functions between renders.
 */
export function usePolled<T>(
  id: string,
  ask: (id: string, signal: AbortSignal) => Promise<T>,
  isRunning: (value: T) => boolean,
): [Polled<T>, () => void] {
  const [state, setState] = useState<Polled<T>>(() =>
    isScanId(id) ? { state: "loading" } : { state: "missing", detail: null },
  );
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!isScanId(id)) return;
    const leaving = new AbortController();
    const started = Date.now();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let known: { value: T } | null = null;

    const later = () => {
      timer = setTimeout(() => void check(), Date.now() - started < OFTEN_FOR_MS ? OFTEN_MS : SELDOM_MS);
    };
    const check = async () => {
      try {
        const value = await ask(id, leaving.signal);
        if (leaving.signal.aborted) return;
        known = { value };
        setState({ state: "ready", value, problem: null });
        if (isRunning(value)) later();
      } catch (error) {
        if (leaving.signal.aborted) return;
        const status = error instanceof ApiError ? error.status : null;
        if (status === 401) return; // signed out: the page guard takes over
        const message = problemText(error);
        if (status === 404) {
          setState({ state: "missing", detail: message });
        } else if (known) {
          setState({ state: "ready", value: known.value, problem: message });
          later();
        } else {
          setState({ state: "problem", message });
        }
      }
    };
    void check();
    return () => {
      leaving.abort();
      clearTimeout(timer);
    };
  }, [ask, isRunning, id, attempt]);

  const retry = useCallback(() => {
    setState({ state: "loading" });
    setAttempt((n) => n + 1);
  }, []);
  return [state, retry];
}
