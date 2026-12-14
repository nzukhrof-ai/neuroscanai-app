// Typed calls for the scan endpoints (docs/api.md). The upload and results calls come in M5.

import { apiClient, type ApiClient } from "./client";

export interface AnalyzerInfo {
  name: string;
  /** True while a stand-in model runs: its results mean nothing medically (D85). */
  mock: boolean;
}

export function scansApi(client: ApiClient = apiClient()) {
  return {
    analyzer: async () => (await client.request<AnalyzerInfo>("GET", "/scans/analyzer")).data,
  };
}
