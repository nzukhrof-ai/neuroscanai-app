import type { BenchmarkResult, Evaluations } from "../../lib/api/evaluations";

// No results file is committed until Phase 3 (D130), so GET /evaluations answers "none yet".
export const NO_EVALUATIONS: Evaluations = {
  available: false,
  title: null,
  label: "Offline evaluation on Kaggle, not the model running in this app",
  recorded_on: null,
  metric_definitions: {},
  results: [],
  limitations: [],
};

const LABEL = NO_EVALUATIONS.label;
const DAY = "2026-12-15";

function made(id: string, change: Partial<BenchmarkResult>): BenchmarkResult {
  return {
    id,
    task: "Tumor type, 2D image",
    model: "Made-up model A",
    selected: true,
    dataset: "Made-up test set",
    n_cases: 400,
    n_per_class: null,
    metrics: { balanced_accuracy: 0.912, macro_f1: 0.905, ece: 0.031 },
    evaluated_in: "made-up notebook",
    note: null,
    recorded_on: DAY,
    label: LABEL,
    ...change,
  };
}

/** Made-up figures in the shape GET /evaluations gives them, for testing the page's layout only. */
export function madeUpEvaluations(): Evaluations {
  return {
    available: true,
    title: "Offline evaluation (made up)",
    label: LABEL,
    recorded_on: DAY,
    metric_definitions: {
      balanced_accuracy: "Mean of the recall of every class.",
      macro_f1: "Mean of the F1 score of every class.",
      ece: "Expected calibration error: how far confidence is from accuracy. Lower is better.",
      accept_rate: "Share of brain MRIs the gate accepts.",
      reject_rate: "Share of other images the gate rejects.",
    },
    results: [
      made("cls-a", {}),
      made("seg-a", { task: "Tumor outline, 3D", model: "Made-up model B", n_cases: 120, metrics: { macro_f1: 0.874 } }),
      made("gate-a", { task: "Brain MRI gate", model: "Made-up model C", n_cases: 900, metrics: { accept_rate: 0.994, reject_rate: 0.987 } }),
      made("cls-b", { model: "Made-up model D", selected: false, metrics: { balanced_accuracy: 0.884, ece: 0.052 } }),
    ],
    limitations: ["Made-up figures for testing the page.", "Measured on one dataset only."],
  };
}
