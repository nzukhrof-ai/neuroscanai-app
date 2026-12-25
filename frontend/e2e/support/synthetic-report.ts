import type { ClaimCheck, PatientDetails, ReportSections, ScanReport, SentenceCheck, ShownCheck } from "../../lib/api/scans";

const OUTLINE = "The tumor outline is in: left hemisphere.";
const NO_CLAIM: SentenceCheck = {
  status: "no_location_claim",
  evidence: "This sentence names no side, region, volume, size or midline crossing.",
  claims: [],
};

const DASH: ShownCheck = { status: "no_location_claim", label: "\u2013", reason: null, claims: [] };
const verified = (label: string): ShownCheck => ({ status: "verified", label, reason: null, claims: [] });

/** A claim as the backend's mock checker stores it (taken from its output for these sentences). */
function claim(changes: Partial<ClaimCheck> & Pick<ClaimCheck, "start" | "end" | "status">): ClaimCheck {
  return {
    type: "location",
    side: null,
    region: null,
    value_ml: null,
    max_diameter_mm: null,
    polarity: "affirmed",
    certainty: "definite",
    ...changes,
  };
}

const CLOSING = "Review by a qualified specialist is required.";

/** The shown sections as the backend builds them (app/reports/layout.py, D205, D206). */
function sectionsOf({ report, shown }: ScanReport): ReportSections | null {
  if (!report || !shown) return null;
  const lines = (part: "findings" | "impression") =>
    report[part].map((text, index) => ({ text, check: shown[part][index]! }));
  return {
    header: [
      ...["Patient name", "Patient ID", "Age", "Sex", "Referring doctor", "Exam date"].map((label) => ({
        label,
        value: "Not recorded",
      })),
      { label: "Report date", value: "15 December 2026, 10:01 (UTC)" },
    ],
    examination: "MRI brain, 3D: post-contrast T1 (T1C) and T2",
    technique: [
      "The post-contrast T1 (T1C) and T2 volumes were analysed together.",
      "The sequences are as labelled at upload.",
    ],
    indication: "Not provided",
    findings: lines("findings"),
    impression: [
      ...lines("impression").filter(({ text }) => text !== CLOSING),
      { text: "Specialist review recommended.", check: null },
    ],
    limitations: ["This is an AI-generated draft for decision support."],
  };
}

/** GET /scans/{id}/report for a report checked by the real checker, with every status (D201, D202). */
export function reportOf(changes: Partial<ScanReport> = {}): ScanReport {
  const data: ScanReport = {
    status: "done",
    error: null,
    report: {
      findings: [
        "A tumor is outlined in the right hemisphere.",
        "It involves the frontal lobe.",
        "The outlined volume is 24.1 ml.",
        "There is no extension into the insula.",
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
      background: [],
      source_details: [],
    },
    checks: {
      findings: [
        {
          status: "contradicted",
          evidence: OUTLINE,
          claims: [claim({ side: "right", start: 27, end: 43, status: "contradicted" })],
        },
        {
          status: "verified",
          evidence: "Regions of the tumor outline: frontal lobe.",
          claims: [claim({ region: "frontal lobe", start: 16, end: 28, status: "verified" })],
        },
        {
          status: "verified",
          evidence: "The tumor outline measures 24.1 ml.",
          claims: [claim({ type: "volume", value_ml: 24.1, start: 23, end: 30, status: "verified" })],
        },
        {
          status: "cannot_verify",
          evidence: "This sentence says what is absent, which the tumor outline cannot confirm.",
          claims: [
            claim({ region: "insula", polarity: "negated", start: 31, end: 37, status: "cannot_verify" }),
          ],
        },
        NO_CLAIM,
      ],
      impression: [
        NO_CLAIM,
        {
          status: "verified",
          evidence: OUTLINE,
          claims: [claim({ side: "left", start: 20, end: 35, status: "verified" })],
        },
        NO_CLAIM,
        NO_CLAIM,
      ],
    },
    shown: {
      findings: [
        {
          status: "contradicted",
          label: "Location contradicted",
          reason: "The outline is mostly in the left hemisphere (97%).",
          claims: [],
        },
        verified("Location verified"),
        verified("Matches the measured volume"),
        {
          status: "cannot_verify",
          label: "Cannot verify",
          reason: "The outline lies at the edge of the insula (3% of it inside), so this cannot be decided.",
          claims: [],
        },
        DASH,
      ],
      impression: [DASH, verified("Location verified"), DASH, DASH],
    },
    checker_notice: null,
    contradicted: "1 sentence in this report is contradicted by the tumor outline",
    test_fault:
      "The test model named the wrong side in this report on purpose, to show how a contradicted sentence looks. It is not a real error.",
    fallback: null,
    test_model:
      "Made with a test model: result, report text. It has no medical meaning.",
    test_banner: null,
    document: null,
    t2_warning: null,
    uncertain: "Uncertain \u2014 specialist review recommended",
    uncertain_reason: null,
    verified_note:
      "A green mark means the side, region, volume or size in the sentence matches the tumor outline. It does not mean that the finding, or the outline itself, is correct. A dash marks a sentence without a side, region, volume, size or midline crossing.",
    disclaimer: "Decision support only. Not a diagnosis. Review by a qualified specialist is required.",
    created_at: "2026-12-15T10:01:00Z",
    finished_at: "2026-12-15T10:01:05Z",
    ...changes,
  };
  return { ...data, document: changes.document ?? sectionsOf(data) };
}

/** Written and checked before the real checker: it keeps the banner and says so (D203). */
export function olderReport(): ScanReport {
  return reportOf({
    checker_notice: "Checked by the earlier test checker.",
    test_banner: "Test version \u2014 report checking is simulated",
  });
}

/** About a 2D image: no location claim anywhere, and the reason. */
export function report2d(): ScanReport {
  const findings = [
    "A tumor is outlined in the scan.",
    "The side and region of the tumor cannot be verified for this scan.",
    "The volume cannot be measured on a 2D image.",
    "The appearance suggests a glioma (model confidence 93%).",
  ];
  const impression = ["The result suggests a glioma.", CLOSING];
  const data = reportOf({
    report: { findings, impression, sources: [], model: "mock-report-1", background: [], source_details: [] },
    checks: { findings: findings.map(() => NO_CLAIM), impression: impression.map(() => NO_CLAIM) },
    shown: { findings: findings.map(() => DASH), impression: impression.map(() => DASH) },
    uncertain: null,
    contradicted: null,
    test_fault: null,
  });
  data.document!.examination = "MRI brain, single 2D image";
  data.document!.technique = ["One 2D image was analysed.", "Its MRI sequence is not recorded."];
  data.document!.limitations.unshift("Side and region cannot be determined from a single 2D image.");
  return data;
}

/** Made-up patient details (CLAUDE.md: never a real person). */
export const TEST_DETAILS: PatientDetails = {
  name: "Test Patient 001",
  patient_id: "TEST-0001",
  age: 45,
  sex: "female",
  referring_doctor: "Dr. Example",
  indication: "Made-up headache for three weeks.",
  exam_date: "2026-12-14",
};

/** The same report with the patient details in its header, as the API puts them there (D207). */
export function withPatient(report: ScanReport, details: PatientDetails | null): ScanReport {
  if (!report.document || !details) return report;
  const day = details.exam_date && new Date(`${details.exam_date}T00:00:00Z`);
  const values: Record<string, string | null> = {
    "Patient name": details.name,
    "Patient ID": details.patient_id,
    Age: details.age === null ? null : `${details.age} years`,
    Sex: details.sex && details.sex[0]!.toUpperCase() + details.sex.slice(1),
    "Referring doctor": details.referring_doctor,
    "Exam date": day ? day.toLocaleDateString("en-GB", { dateStyle: "long", timeZone: "UTC" }) : null,
  };
  const header = report.document.header.map(({ label, value }) => ({ label, value: values[label] ?? value }));
  return { ...report, document: { ...report.document, header, indication: details.indication ?? "Not provided" } };
}
