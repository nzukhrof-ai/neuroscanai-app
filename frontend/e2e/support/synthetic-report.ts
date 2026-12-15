import type { ScanReport, SentenceCheck } from "../../lib/api/scans";

const OUTLINE = "The tumor outline is in: left hemisphere.";
const NO_CLAIM: SentenceCheck = {
  status: "no_location_claim",
  evidence: "This sentence names no side, region or volume.",
};

/** GET /scans/{id}/report as the mock writer and checker answer it, with every status (D115). */
export function reportOf(changes: Partial<ScanReport> = {}): ScanReport {
  return {
    status: "done",
    error: null,
    report: {
      findings: [
        "A tumor is outlined in the right hemisphere.",
        "It involves the frontal lobe.",
        "The outlined volume is 24.1 ml.",
        "There is no extension into the midline.",
        "The appearance suggests a glioma (model confidence 61%).",
      ],
      impression: [
        "The result suggests a glioma.",
        "The tumor is in the left hemisphere.",
        "The result is uncertain.",
        "Review by a qualified specialist is required.",
      ],
      sources: [],
      model: "mock-report-1",
    },
    checks: {
      findings: [
        { status: "contradicted", evidence: OUTLINE },
        { status: "verified", evidence: "Regions of the tumor outline: frontal lobe." },
        { status: "verified", evidence: "The tumor outline measures 24.1 ml." },
        {
          status: "cannot_verify",
          evidence: "This sentence says what is absent, which the tumor outline cannot confirm.",
        },
        NO_CLAIM,
      ],
      impression: [NO_CLAIM, { status: "verified", evidence: OUTLINE }, NO_CLAIM, NO_CLAIM],
    },
    contradicted: "1 sentence in this report is contradicted by the tumor outline",
    test_fault:
      "The test model named the wrong side in this report on purpose, to show how a contradicted sentence looks. It is not a real error.",
    test_model:
      "Made with a test model: result (mock-1), report text (mock-report-1), sentence check (mock-check-1). It has no medical meaning.",
    clinical_information: [
      "No clinical information was provided.",
      "Scan type: 3D scan.",
      "Analysed on 15 December 2026 (UTC).",
    ],
    location_warning: null,
    uncertain: "Uncertain \u2014 specialist review recommended",
    verified_note:
      "Location verified means the side, region or volume in the sentence matches the tumor outline. It does not mean the finding is correct. A dash marks a sentence without a side, region or volume.",
    disclaimer: "Decision support only. Not a diagnosis. Review by a qualified specialist is required.",
    created_at: "2026-12-15T10:01:00Z",
    finished_at: "2026-12-15T10:01:05Z",
    ...changes,
  };
}

/** About a 2D image: no location claim anywhere, and the reason. */
export function report2d(): ScanReport {
  const findings = [
    "A tumor is outlined in the scan.",
    "The side and region of the tumor cannot be verified for this scan.",
    "The volume cannot be measured on a 2D image.",
    "The appearance suggests a glioma (model confidence 93%).",
  ];
  const impression = ["The result suggests a glioma.", "Review by a qualified specialist is required."];
  return reportOf({
    report: { findings, impression, sources: [], model: "mock-report-1" },
    checks: { findings: findings.map(() => NO_CLAIM), impression: impression.map(() => NO_CLAIM) },
    clinical_information: [
      "No clinical information was provided.",
      "Scan type: 2D image.",
      "Analysed on 15 December 2026 (UTC).",
    ],
    location_warning: "This is a single 2D image, so location cannot be verified.",
    uncertain: null,
    contradicted: null,
    test_fault: null,
  });
}
