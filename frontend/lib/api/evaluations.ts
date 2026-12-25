import { apiClient, type ApiClient } from "./client";

/** The metrics the API accepts (backend/app/schemas/benchmarks.py); nothing else can arrive. */
export type MetricName =
  | "balanced_accuracy"
  | "accuracy"
  | "ece_before"
  | "ece"
  | "accept_rate"
  | "reject_rate"
  | "missed_tumor"
  | "no_tumor_recall"
  | "dice"
  | "dice_glioma"
  | "dice_meningioma"
  | "dice_pituitary"
  | "dice_whole_tumor"
  | "dice_tumor_core"
  | "precision"
  | "recall"
  | "f1"
  | "mistakes_caught"
  | "correct_flagged"
  | "claims_contradicted"
  | "claims_cannot_verify"
  | "final_claims_flagged"
  | "median_seconds";

/** `count` of `total` when things were counted. */
export interface Metric {
  value: number;
  count: number | null;
  total: number | null;
}

/** What one part of the app does, and with what (D220). */
export interface ModelCard {
  id: string;
  name: string;
  model: string;
  does: string;
  trained_on: string;
  used_for: string;
  temperature: number | null;
  /** The files the app loads, with their SHA-256; empty for rules and for the language model. */
  model_files: { file: string; sha256: string }[];
}

export interface BenchmarkResult {
  id: string;
  /** The id of its model card. */
  card: string;
  test: string;
  data: string;
  n_cases: number;
  unit: string;
  n_per_class: Record<string, number> | null;
  metrics: Partial<Record<MetricName, Metric>>;
  /** Null: the run did not record it. */
  evaluated_on: string | null;
  source: string;
  /** False: a comparison, not how the app works. */
  in_app: boolean;
}

export interface Evaluations {
  /** False: there is no results file; the lists are empty. */
  available: boolean;
  title: string | null;
  label: string;
  recorded_on: string | null;
  metric_definitions: Partial<Record<MetricName, string>>;
  cards: ModelCard[];
  results: BenchmarkResult[];
}

/** For researchers and admins only: 403 for a clinician (D219). */
export function evaluationsApi(client: ApiClient = apiClient()) {
  return {
    get: async (signal?: AbortSignal) => (await client.request<Evaluations>("GET", "/evaluations", { signal })).data,
  };
}
