import { readFileSync } from "node:fs";
import { join } from "node:path";

import type { Evaluations } from "../../lib/api/evaluations";

// What GET /evaluations makes of the committed results file (backend/app/schemas/benchmarks.py):
// the same figures, without "source", with the date and label on every result.
const FILE = join(__dirname, "../../../docs/benchmarks/phase1_offline_results.json");

export function evaluationsOf(change: Partial<Evaluations> = {}): Evaluations {
  const file = JSON.parse(readFileSync(FILE, "utf8")) as Omit<Evaluations, "available" | "results"> & {
    results: Omit<Evaluations["results"][number], "recorded_on" | "label" | "note" | "n_per_class">[];
  };
  return {
    available: true,
    title: file.title,
    label: file.label,
    recorded_on: file.recorded_on,
    metric_definitions: file.metric_definitions,
    results: file.results.map((result) => ({
      n_per_class: null,
      note: null,
      ...result,
      recorded_on: file.recorded_on!,
      label: file.label,
    })),
    limitations: file.limitations,
    ...change,
  };
}
