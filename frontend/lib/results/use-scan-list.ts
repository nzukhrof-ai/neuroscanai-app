"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, problemText } from "@/lib/api/errors";
import { scansApi, type ScanFilters, type ScanListItem } from "@/lib/api/scans";

import { filterQuery, filtersFrom } from "./scan-filters";

interface Loaded {
  /** The filters this list belongs to; another one is still being loaded otherwise. */
  query: string;
  scans: ScanListItem[];
  total: number;
  next: string | null;
}

export interface ScanList {
  state: "loading" | "problem" | "ready";
  scans: ScanListItem[];
  total: number;
  hasMore: boolean;
  loadingMore: boolean;
  problem: string | null;
  /** The next page, added below. */
  loadMore: () => void;
  reload: () => void;
  /** Takes a deleted scan off the list without asking for everything again. */
  remove: (id: string) => void;
}

/** One's own scans, newest first, page by page. With patient IDs only where they are shown: each page is audited (D208). */
export function useScanList(
  client: ApiClient,
  filters: ScanFilters,
  limit: number,
  patientIds = false,
): ScanList {
  const query = filterQuery(filters);
  const api = useMemo(() => scansApi(client), [client]);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const leaving = new AbortController();
    api.list({ ...filtersFrom(new URLSearchParams(query)), limit, patientIds }, leaving.signal).then(
      (page) => {
        if (leaving.signal.aborted) return;
        setLoaded({ query, ...page });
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
  }, [api, query, limit, patientIds, attempt]);

  const current = loaded?.query === query ? loaded : null;

  const loadMore = useCallback(() => {
    const after = current?.next;
    if (!after || loadingMore) return;
    setLoadingMore(true);
    setProblem(null);
    api
      .list({ ...filtersFrom(new URLSearchParams(query)), limit, after, patientIds })
      .then(
        (page) =>
          setLoaded((before) =>
            // The filters may have changed meanwhile: then this page belongs nowhere.
            before?.query === query && before.next === after
              ? { query, total: page.total, next: page.next, scans: [...before.scans, ...page.scans] }
              : before,
          ),
        (error: unknown) => setProblem(problemText(error)),
      )
      .finally(() => setLoadingMore(false));
  }, [api, current, limit, loadingMore, patientIds, query]);

  const reload = useCallback(() => {
    setLoaded(null);
    setProblem(null);
    setAttempt((n) => n + 1);
  }, []);

  const remove = useCallback((id: string) => {
    setLoaded((before) =>
      before && { ...before, total: before.total - 1, scans: before.scans.filter((scan) => scan.id !== id) },
    );
  }, []);

  return {
    state: current ? "ready" : problem ? "problem" : "loading",
    scans: current?.scans ?? [],
    total: current?.total ?? 0,
    hasMore: Boolean(current?.next),
    loadingMore,
    problem,
    loadMore,
    reload,
    remove,
  };
}
