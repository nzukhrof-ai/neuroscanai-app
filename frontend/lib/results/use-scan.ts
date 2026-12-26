"use client";

import { useMemo } from "react";

import type { ApiClient } from "@/lib/api/client";
import { scansApi, type ReportStatus, type Scan } from "@/lib/api/scans";

import { usePolled } from "./use-polled";

export function isRunning({ status }: { status: Scan["status"] | ReportStatus }): boolean {
  return ["awaiting_files", "choosing_series", "queued", "processing"].includes(status);
}

/** A scan by the id in the address, asked again every few seconds until it is finished. */
export function useScan(client: ApiClient, id: string) {
  const ask = useMemo(() => scansApi(client).get, [client]);
  return usePolled(id, ask, isRunning);
}

/** The report about a scan, in the same way. */
export function useReport(client: ApiClient, id: string) {
  const ask = useMemo(() => scansApi(client).report, [client]);
  return usePolled(id, ask, isRunning);
}
