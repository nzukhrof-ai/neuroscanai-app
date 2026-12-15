// Typed calls for the scan endpoints (docs/api.md). The results calls come with the
// results page (M5 commit 3).

import { apiClient, type ApiClient } from "./client";
import type { PostFileOptions } from "./post-file";

export interface AnalyzerInfo {
  name: string;
  /** True while a stand-in model runs: its results mean nothing medically (D85). */
  mock: boolean;
}

export interface UploadedScan {
  scan_id: string;
  status: "queued";
}

export function scansApi(client: ApiClient = apiClient()) {
  return {
    analyzer: async () => (await client.request<AnalyzerInfo>("GET", "/scans/analyzer")).data,
    /** One file, as the raw body. Its name is not sent. */
    upload: async (file: Blob, options?: PostFileOptions) =>
      (await client.upload<UploadedScan>("/scans", file, options)).data,
  };
}
