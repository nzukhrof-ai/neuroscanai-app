import type { BenchmarkResult, Evaluations, Metric, ModelCard } from "../../lib/api/evaluations";

/** The answer when the server has no results file. */
export const NO_EVALUATIONS: Evaluations = {
  available: false,
  title: null,
  label: "Measured outside the app, on the data named in each row. The figures describe those data, not any single result in the app.",
  recorded_on: null,
  metric_definitions: {},
  cards: [],
  results: [],
};

const DAY = "2026-12-15";
const share = (value: number): Metric => ({ value, count: null, total: null });

function card(id: string, name: string, change: Partial<ModelCard> = {}): ModelCard {
  return {
    id,
    name,
    model: "Made-up model A",
    does: "Names the type.",
    trained_on: "Made-up data, 100 images",
    used_for: "2D images",
    temperature: null,
    model_files: [{ file: "made-up/model.pt", sha256: "0".repeat(64) }],
    ...change,
  };
}

function result(id: string, change: Partial<BenchmarkResult> = {}): BenchmarkResult {
  return {
    id: `${id}-test`,
    card: id,
    test: "Made-up test",
    data: "Made-up test set",
    n_cases: 400,
    unit: "images",
    n_per_class: null,
    metrics: { balanced_accuracy: share(0.912), missed_tumor: { value: 0.05, count: 20, total: 400 } },
    evaluated_on: DAY,
    source: "made-up/results.json",
    in_app: true,
    ...change,
  };
}

/** Made-up figures in the shape GET /evaluations gives them, for testing the page's layout only. */
export function madeUpEvaluations(): Evaluations {
  return {
    ...NO_EVALUATIONS,
    available: true,
    title: "Made-up models",
    recorded_on: DAY,
    metric_definitions: {
      balanced_accuracy: "Mean of the recall of every class.",
      missed_tumor: "Share of images with a tumor that were called no tumor.",
      dice: "Overlap with the expert outline.",
      mistakes_caught: "Share of the planted mistakes that were found.",
    },
    cards: [
      card("type", "Tumor type", { temperature: 0.8 }),
      card("outline", "Tumor outline", { model: "Made-up model B" }),
      card("check", "Report check", { model: "Fixed rules", model_files: [] }),
    ],
    results: [
      result("type"),
      result("outline", { metrics: { dice: share(0.874) }, unit: "scans", n_cases: 120 }),
      result("check", {
        metrics: { mistakes_caught: { value: 0.9, count: 90, total: 100 } },
        unit: "cases",
        n_cases: 100,
        evaluated_on: null,
      }),
    ],
  };
}
