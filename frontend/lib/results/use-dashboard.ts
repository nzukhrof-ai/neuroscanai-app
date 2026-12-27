"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import type { ApiClient } from "@/lib/api/client";
import { ApiError, problemText } from "@/lib/api/errors";
import { scansApi, type DashboardData } from "@/lib/api/scans";

export type DashboardState =
  | { state: "loading" }
  | { state: "problem"; problem: string; reload: () => void }
  | { state: "ready"; data: DashboardData };

/** The newest scans and the newest 3D one. One request, because each one that shows a patient is audited (D231). */
export function useDashboard(client: ApiClient): DashboardState {
  const api = useMemo(() => scansApi(client), [client]);
  const [data, setData] = useState<DashboardData | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const leaving = new AbortController();
    api.dashboard(leaving.signal).then(
      (answer) => {
        if (!leaving.signal.aborted) setData(answer);
      },
      (error: unknown) => {
        if (leaving.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) return; // the page guard takes over
        setProblem(problemText(error));
      },
    );
    return () => leaving.abort();
  }, [api, attempt]);

  const reload = useCallback(() => {
    setProblem(null);
    setAttempt((n) => n + 1);
  }, []);

  if (data) return { state: "ready", data };
  return problem ? { state: "problem", problem, reload } : { state: "loading" };
}
