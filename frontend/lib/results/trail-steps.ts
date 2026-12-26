// The six steps from upload to checked report, for the Report trail page (D218). Named by what they do.

import type { FactsCard, Scan, ScanReport } from "@/lib/api/scans";

export type StepState = "waiting" | "running" | "done" | "skipped" | "stopped";

export interface TrailStep {
  name: string;
  state: StepState;
  /** Why it was skipped, or what was done. */
  note?: string;
}

const NAMES = ["MRI check", "Outline", "Tumor type", "Facts", "Writing report", "Checking claims"] as const;
/** The place of each step code of a running analysis (backend/app/schemas/scans.py). */
const PLACE: Record<NonNullable<Scan["step"]>, number> = {
  checking_files: 0,
  segmenting: 1,
  classifying: 2,
  measuring: 3,
};

/** The first `reached` steps are done and the next one is in `now`. */
function upTo(reached: number, now: StepState): TrailStep[] {
  return NAMES.map((name, i) => ({ name, state: i < reached ? "done" : i === reached ? now : "waiting" }));
}

/** An outline or a type the analysis did not make is shown as skipped, with the reason. */
function withSkipped(steps: TrailStep[], facts: FactsCard | null): TrailStep[] {
  if (!facts) return steps;
  const none = facts.tumor_present === false;
  const label = facts.tumor_type?.label;
  return steps.map((step, i) => {
    // There is no image check for 3D (D183): say what was checked.
    if (i === 0 && facts.input_type === "3d_volume") return { ...step, note: "files and shape" };
    if (i === 1 && !facts.mask_file) return { ...step, state: "skipped", note: none ? "No tumor found" : "No outline was made" };
    if (i === 2 && (none || !label || label === "cannot_determine")) {
      return { ...step, state: "skipped", note: none ? "No tumor found" : "The type was not determined" };
    }
    return step;
  });
}

export function trailSteps(scan: Scan, report: Pick<ScanReport, "status" | "step"> | null): TrailStep[] {
  if (["awaiting_files", "choosing_series", "queued"].includes(scan.status)) return upTo(0, "waiting");
  if (scan.status === "processing") return upTo(scan.step ? PLACE[scan.step] : 0, "running");
  if (scan.status === "rejected") {
    return upTo(0, "stopped").map((step, i) => (i === 0 ? step : { ...step, state: "skipped" }));
  }
  if (scan.status === "failed") return [];
  let steps: TrailStep[];
  if (!report || report.status === "queued") steps = upTo(4, "waiting");
  else if (report.status === "processing") steps = upTo(report.step === "checking" ? 5 : 4, "running");
  else if (report.status === "failed") steps = upTo(4, "stopped");
  else steps = upTo(6, "done");
  return withSkipped(steps, scan.facts);
}

/**
 * The same steps on the page of a running analysis (D229): MRI check, outline, tumor type, and with
 * `withReport` the report and its claim check. Measuring has no line of its own there, so it is
 * named beside the tumor type.
 */
export function analysisSteps(
  scan: Scan,
  report: Pick<ScanReport, "status" | "step"> | null,
  withReport: boolean,
): TrailStep[] {
  const [check, outline, type, facts, writing, checking] = trailSteps(scan, report);
  if (!check || !outline || !type || !facts || !writing || !checking) return [];
  const steps: TrailStep[] = [
    check,
    outline,
    facts.state === "running" ? { ...type, state: "running", note: "measuring side and volume" } : type,
  ];
  if (withReport) steps.push({ ...writing, name: "Report" }, { ...checking, name: "Claim check" });
  return steps;
}
