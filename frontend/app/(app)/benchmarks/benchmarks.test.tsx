import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BenchmarkResult, Evaluations } from "@/lib/api/evaluations";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { dayText, metricText } from "./benchmarks-view";
import BenchmarksPage from "./page";

vi.mock("next/navigation", () => ({
  usePathname: () => "/benchmarks",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

const ME = { id: "00000000-0000-4000-8000-000000000001", email: "a@example.com", role: "clinician" };
const LABEL = "Offline evaluation on held-out test sets. The app runs the model files produced by that run; their SHA-256 is shown.";
const ROW_LABEL =
  "Offline evaluation on held-out test sets (18 Dec 2026, Colab notebook 1). The app runs the model files produced by that run; their SHA-256 is shown.";
const SHA = "e".repeat(64);
const GET = "GET /evaluations";

const result = (change: Partial<BenchmarkResult> = {}): BenchmarkResult => ({
  id: "cls-test",
  task: "2D tumor type",
  model: "ConvNeXt-T, 5-fold ensemble",
  selected: true,
  dataset: "Cheng locked test set",
  n_cases: 645,
  n_per_class: { glioma: 285, meningioma: 156, pituitary: 204 },
  metrics: { balanced_accuracy: 0.989, missed_tumor: 0.0508, no_tumor_recall: 1, ece: 0.034 },
  evaluated_on: "2026-12-18",
  evaluated_in: "Colab notebook 1",
  model_files: [{ file: "cls4/fold0/model.pt", sha256: SHA }],
  note: null,
  recorded_on: "2026-12-23",
  label: ROW_LABEL,
  ...change,
});

const DATA: Evaluations = {
  available: true,
  title: "Phase 1 offline evaluation on Kaggle",
  label: LABEL,
  recorded_on: "2026-12-23",
  metric_definitions: { balanced_accuracy: "Mean of per-class recall.", ece: "Calibration error." },
  results: [
    result(),
    result({
      id: "resnet",
      model: "ResNet50 (comparison)",
      selected: false,
      n_per_class: null,
      n_cases: 1031,
      model_files: [],
    }),
  ],
  limitations: ["The 2D models cannot say no tumor.", "None of these models is running in the app yet."],
};

function WhenSignedIn({ children }: { children: React.ReactNode }) {
  return useSession().user ? children : null;
}

function open(handler: Handler) {
  const { client, calls } = fakeApi({ "GET /auth/me": () => ME, [GET]: handler });
  render(
    <SessionProvider client={client}>
      <WhenSignedIn>
        <BenchmarksPage />
      </WhenSignedIn>
    </SessionProvider>,
  );
  return calls;
}

afterEach(cleanup);

describe("Benchmarks page", () => {
  it("shows every figure with its model, dataset, cases, date and label", async () => {
    open(() => DATA);
    const chosen = await screen.findByRole("table", { name: "Models chosen for the app" });
    const [row] = within(chosen).getAllByRole("row").slice(1);
    for (const text of ["ConvNeXt-T, 5-fold ensemble", "Cheng locked test set", "645", "98.9%", "0.034", "18 Dec 2026", ROW_LABEL]) {
      expect(within(row!).getByText(text)).toBeTruthy();
    }
    expect(within(row!).getByText("glioma 285, meningioma 156, pituitary 204")).toBeTruthy();
    expect(within(row!).getByText("Tumor called no tumor")).toBeTruthy();
    expect(within(row!).getByText("5.1%")).toBeTruthy();
    expect(within(row!).getByText("No tumor recognised")).toBeTruthy();
    expect(within(row!).getByText("100.0%")).toBeTruthy();
    // The model files of that run with their SHA-256, behind one click.
    expect(within(row!).getByText("Model files (SHA-256)")).toBeTruthy();
    expect(within(row!).getByText("cls4/fold0/model.pt")).toBeTruthy();
    expect(within(row!).getByText(SHA)).toBeTruthy();

    const compared = screen.getByRole("table", { name: "Compared, not chosen" });
    const [other] = within(compared).getAllByRole("row").slice(1);
    for (const text of ["ResNet50 (comparison)", "1,031", "18 Dec 2026", ROW_LABEL]) {
      expect(within(other!).getByText(text)).toBeTruthy();
    }
    expect(within(other!).queryByText("Model files (SHA-256)")).toBeNull();
  });

  it("shows the label at the top, the limitations and what the figures mean", async () => {
    open(() => DATA);
    await screen.findByRole("table", { name: "Models chosen for the app" });
    expect(screen.getAllByText(LABEL)).toHaveLength(1); // the top
    expect(screen.getAllByText(ROW_LABEL)).toHaveLength(DATA.results.length); // each row, with its date
    const limits = screen.getByRole("region", { name: "Limitations" });
    for (const text of DATA.limitations) expect(within(limits).getByText(text)).toBeTruthy();
    const meaning = screen.getByRole("region", { name: "What the figures mean" });
    expect(within(meaning).getByText("Balanced accuracy")).toBeTruthy();
    expect(within(meaning).getByText("Mean of per-class recall.")).toBeTruthy();
  });

  it("says so when there are no results yet", async () => {
    open(() => ({ ...DATA, available: false, title: null, recorded_on: null, results: [], limitations: [] }));
    expect(await screen.findByText("No benchmark results yet.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("a file that failed its check is an error with a way to try again", async () => {
    let fail = true;
    const calls = open((body) =>
      fail ? refuse(500, "The benchmark results could not be read. The file failed its check.")(body) : DATA,
    );
    expect(await screen.findByText("The benchmark results could not be loaded")).toBeTruthy();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table", { name: "Models chosen for the app" })).toBeTruthy();
    expect(calls.filter(({ call }) => call === GET)).toHaveLength(2);
  });
});

describe("figures", () => {
  it("writes shares as percentages and the calibration error as a number", () => {
    expect(metricText("balanced_accuracy", 0.9891)).toBe("98.9%");
    expect(metricText("reject_rate", 0.998)).toBe("99.8%");
    expect(metricText("ece", 0.0271)).toBe("0.027");
  });

  it("keeps the recorded day whatever the time zone", () => {
    expect(dayText("2026-12-15")).toBe("15 Dec 2026");
  });
});
