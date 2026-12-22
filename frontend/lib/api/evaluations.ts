import { apiClient, type ApiClient } from "./client";

/** The metrics the API accepts (backend/app/schemas/benchmarks.py); nothing else can arrive. */
export type MetricName =
  | "balanced_accuracy"
  | "macro_f1"
  | "ece"
  | "accept_rate"
  | "reject_rate"
  | "missed_tumor"
  | "no_tumor_recall";

export interface BenchmarkResult {
  id: string;
  task: string;
  model: string;
  /** True: the model chosen for the app; false: one it was compared with. */
  selected: boolean;
  dataset: string;
  n_cases: number;
  n_per_class: Record<string, number> | null;
  metrics: Partial<Record<MetricName, number>>;
  /** The day of the offline evaluation. */
  evaluated_on: string;
  evaluated_in: string;
  /** The files of that run the app loads, with their SHA-256 (D159). */
  model_files: { file: string; sha256: string }[];
  note: string | null;
  recorded_on: string;
  /** The owner's wording with this figure's date and notebook. */
  label: string;
}

export interface Evaluations {
  /** False: there is no results file yet; the lists are empty. */
  available: boolean;
  title: string | null;
  label: string;
  recorded_on: string | null;
  metric_definitions: Partial<Record<MetricName, string>>;
  results: BenchmarkResult[];
  limitations: string[];
}

export function evaluationsApi(client: ApiClient = apiClient()) {
  return {
    get: async (signal?: AbortSignal) => (await client.request<Evaluations>("GET", "/evaluations", { signal })).data,
  };
}
