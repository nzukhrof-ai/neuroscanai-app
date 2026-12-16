"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, problemText } from "@/lib/api/errors";

export interface Page<Row, Cursor> {
  rows: Row[];
  next: Cursor | null;
  total?: number;
}

interface Loaded<Row, Cursor> extends Page<Row, Cursor> {
  /** The call this list came from; with another one a new list is still being loaded. */
  load: unknown;
}

/**
 * A list that grows with "Show more". `load` fetches a page; keep it the same function
 * (useCallback) until the filters change, which starts the list again.
 */
export function usePages<Row, Cursor>(
  load: (after: Cursor | undefined, signal?: AbortSignal) => Promise<Page<Row, Cursor>>,
) {
  const [loaded, setLoaded] = useState<Loaded<Row, Cursor> | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const leaving = new AbortController();
    load(undefined, leaving.signal).then(
      (page) => {
        if (leaving.signal.aborted) return;
        setLoaded({ ...page, load });
        setProblem(null);
      },
      (error: unknown) => {
        if (leaving.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) return; // the page guard takes over
        setLoaded(null);
        setProblem(problemText(error));
      },
    );
    return () => leaving.abort();
  }, [load, attempt]);

  const current = loaded?.load === load ? loaded : null;

  const loadMore = () => {
    const after = current?.next;
    if (after === null || after === undefined || loadingMore) return;
    setLoadingMore(true);
    setProblem(null);
    load(after)
      .then(
        (page) =>
          setLoaded((before) =>
            // The filters may have changed meanwhile: then this page belongs nowhere.
            before?.load === load && before.next === after
              ? { ...page, load, rows: [...before.rows, ...page.rows] }
              : before,
          ),
        (error: unknown) => setProblem(problemText(error)),
      )
      .finally(() => setLoadingMore(false));
  };

  /** Asks again; the old list stays visible meanwhile. */
  const reload = useCallback(() => setAttempt((n) => n + 1), []);

  /** Changes rows that are already here, without asking again. */
  const update = useCallback((change: (row: Row) => Row) => {
    setLoaded((before) => before && { ...before, rows: before.rows.map(change) });
  }, []);

  return {
    /** Null while the first page is loading, or when it failed (then `problem` says why). */
    rows: current?.rows ?? null,
    total: current?.total,
    hasMore: current !== null && current.next !== null,
    problem,
    loadingMore,
    loadMore,
    reload,
    update,
  };
}
