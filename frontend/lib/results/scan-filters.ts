// The filters of the history page, kept in its address (/history?uncertain=true), so that the
// dashboard can link to a filtered list and Back returns to it. The address can be typed by
// anyone: values the API does not know are dropped here.

import type { ScanFilters, TumorLabel } from "@/lib/api/scans";

const STATUSES = ["active", "done", "failed", "rejected"] as const;
const RESULTS: readonly TumorLabel[] = [
  "glioma",
  "meningioma",
  "pituitary",
  "no_tumor",
  "cannot_determine",
];

export function filtersFrom(params: { get(name: string): string | null }): ScanFilters {
  const status = STATUSES.find((value) => value === params.get("status"));
  const result = RESULTS.find((value) => value === params.get("result"));
  return {
    ...(status ? { status } : {}),
    ...(result ? { result } : {}),
    ...(params.get("uncertain") === "true" ? { uncertain: true } : {}),
  };
}

/** "status=done&uncertain=true"; empty without filters. */
export function filterQuery(filters: ScanFilters): string {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  if (filters.result) params.set("result", filters.result);
  if (filters.uncertain) params.set("uncertain", "true");
  return params.toString();
}
