import { describe, expect, it } from "vitest";

import type { FactsCard, Scan } from "@/lib/api/scans";

import { analysisSteps, trailSteps } from "./trail-steps";

const FACTS: FactsCard = {
  input_type: "3d_volume",
  is_brain_mri: true,
  tumor_present: true,
  tumor_type: { label: "glioma", confidence: 0.9, uncertain: false },
  hemisphere: "left",
  regions: ["frontal lobe"],
  volume_ml: 24.1,
  mask_file: "masks/a.nii.gz",
};
const scan = (change: Partial<Scan>) => ({ status: "done", facts: FACTS, step: null, ...change }) as Scan;
const states = (...args: Parameters<typeof trailSteps>) => trailSteps(...args).map((step) => step.state);

describe("the steps of the Report trail page", () => {
  it("tick one after the other while the analysis runs", () => {
    const at = (step: Scan["step"]) => states(scan({ status: "processing", facts: null, step }), null).slice(0, 4);
    expect(at("checking_files")).toEqual(["running", "waiting", "waiting", "waiting"]);
    expect(at("segmenting")).toEqual(["done", "running", "waiting", "waiting"]);
    expect(at("classifying")).toEqual(["done", "done", "running", "waiting"]);
    expect(at("measuring")).toEqual(["done", "done", "done", "running"]);
    expect(at(null)[0]).toBe("running");
    expect(new Set(states(scan({ status: "queued", facts: null }), null))).toEqual(new Set(["waiting"]));
  });

  it("go on while the report is written and checked", () => {
    const report = (value: Parameters<typeof trailSteps>[1]) => states(scan({}), value).slice(3);
    expect(report(null)).toEqual(["done", "waiting", "waiting"]);
    expect(report({ status: "queued" })).toEqual(["done", "waiting", "waiting"]);
    expect(report({ status: "processing", step: "writing" })).toEqual(["done", "running", "waiting"]);
    expect(report({ status: "processing", step: "checking" })).toEqual(["done", "done", "running"]);
    expect(report({ status: "failed" })).toEqual(["done", "stopped", "waiting"]);
  });

  it("show what an analysis did not need as skipped, with the reason", () => {
    const none = { ...FACTS, tumor_present: false, mask_file: null, tumor_type: { label: "no_tumor", confidence: 0.9, uncertain: false } };
    const steps = trailSteps(scan({ facts: none as FactsCard }), null);
    expect(steps[0]).toEqual({ name: "MRI check", state: "done", note: "files and shape" }); // no image check for 3D
    expect(steps.slice(1, 4)).toEqual([
      { name: "Outline", state: "skipped", note: "No tumor found" },
      { name: "Tumor type", state: "skipped", note: "No tumor found" },
      { name: "Facts", state: "done" },
    ]);
    const suspected = { ...FACTS, mask_file: null, tumor_type: { label: "cannot_determine", confidence: null, uncertain: true } };
    expect(states(scan({ facts: suspected as FactsCard }), null).slice(0, 4)).toEqual(["done", "skipped", "skipped", "done"]);
  });

  it("stop at the check that refused the image, and claim nothing about a failed analysis", () => {
    expect(states(scan({ status: "rejected", facts: null }), null)).toEqual(["stopped", ...Array(5).fill("skipped")]);
    expect(trailSteps(scan({ status: "failed", facts: null }), null)).toEqual([]);
  });
});

describe("the steps of a running analysis (D228)", () => {
  const names = (...args: Parameters<typeof analysisSteps>) => analysisSteps(...args).map((step) => step.name);

  it("follow the order the analysis really has, with the report only when it comes by itself", () => {
    expect(names(scan({}), null, true)).toEqual(["MRI check", "Outline", "Tumor type", "Report", "Claim check"]);
    expect(names(scan({}), null, false)).toEqual(["MRI check", "Outline", "Tumor type"]);
    expect(names(scan({ status: "failed", facts: null }), null, true)).toEqual([]);
  });

  it("never look idle while the side and volume are measured", () => {
    const steps = analysisSteps(scan({ status: "processing", facts: null, step: "measuring" }), null, true);
    expect(steps.map((step) => step.state)).toEqual(["done", "done", "running", "waiting", "waiting"]);
    expect(steps[2]!.note).toBe("measuring side and volume");
  });
});
