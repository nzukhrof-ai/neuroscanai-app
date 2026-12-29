import type {
  ClaimCheck,
  PatientDetails,
  ReportReview,
  ReportSections,
  ReportTrail,
  ScanReport,
  SentenceCheck,
  ShownCheck,
} from "../../lib/api/scans";
import { NOTE_2D, NOTE_2D_NO_TYPE } from "../../lib/results/texts";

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

export const NOT_REVIEWED = "AI draft, not yet reviewed";
export const DRAFT_BANNER = "AI draft, not reviewed or approved. Not for clinical use.";

/** As a clinician sees their own report before doing anything with it (D212, D213). */
export function reviewOf(changes: Partial<ReportReview> = {}): ReportReview {
  return {
    status: NOT_REVIEWED,
    approved: false,
    changed: 0,
    can_review: true,
    needs_patient_details: true,
    version: "0.0",
    suggested_name: null,
    removed: [],
    ...changes,
  };
}

const CLOSING = "Review by a qualified specialist is required.";

/** The shown sections as the backend builds them (app/reports/layout.py, D205, D206). */
function sectionsOf({ report, shown }: ScanReport): ReportSections | null {
  if (!report || !shown) return null;
  const lines = (part: "findings" | "impression") =>
    report[part].map((text, index) => ({
      text,
      check: shown[part][index]!,
      place: { section: part, index },
      edited: false,
    }));
  return {
    header: [
      ...["Patient name", "Patient ID", "Age", "Sex", "Referring doctor", "Exam date"].map((label) => ({
        label,
        value: "Not provided",
        missing: true,
      })),
      { label: "Report date", value: "15 December 2026, 10:01 (UTC)", missing: false },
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
      { text: "Specialist review recommended.", check: null, place: null, edited: false },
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
    draft_banner: changes.review?.approved ? null : DRAFT_BANNER,
    test_banner: null,
    document: null,
    review: reviewOf(),
    type_line:
      "Most likely glioma (61%); meningioma also possible (30%). Uncertain \u2014 specialist review recommended.",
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

export { NOTE_2D, NOTE_2D_NO_TYPE };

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
    type_line: null,
    contradicted: null,
    test_fault: null,
  });
  data.document!.examination = "MRI brain, single 2D image";
  data.document!.technique = ["One 2D image was analysed.", "Its MRI sequence is not recorded."];
  // One note instead of two of the stored sentences (backend/app/reports/layout.py, D236).
  data.document!.findings = [
    ...data.document!.findings.filter(({ text }) => text === findings[0] || text === findings[3]),
    { text: NOTE_2D, check: null, place: null, edited: false },
  ];
  return data;
}

/** GET /scans/{id}/report/trail for reportOf(), as app/reports/trail.py writes it (D211). */
export function trailOf(changes: Partial<ReportTrail> = {}): ReportTrail {
  const { document } = reportOf();
  const wrong = document!.findings[0]!;
  return {
    facts: {
      note: "The report writer received these facts and the reference passages in step 2, never the image.",
      given: [
        { label: "Scan", value: "3D scan" },
        { label: "Tumor type", value: "Glioma (61% confidence)" },
        { label: "Certainty", value: "Uncertain" },
        { label: "Side", value: "Left hemisphere" },
        { label: "Regions", value: "Frontal lobe" },
        { label: "Tumor core volume", value: "24.1 mL" },
      ],
      also_measured: [
        { label: "Second most likely", value: "Meningioma (30%)" },
        { label: "Whole tumor volume, with edema", value: "41 mL" },
      ],
      limit: null,
    },
    passages: {
      note: null,
      passages: [
        {
          title: "Made-up review of brain tumors on MRI",
          year: 2023,
          page: 7,
          excerpt: "Gliomas typically show heterogeneous enhancement on MRI.",
          used_for: ["Typically, gliomas show heterogeneous enhancement."],
        },
        {
          title: "Made-up guide to radiology reports",
          year: 2021,
          page: 3,
          excerpt: "A report states findings before the impression.",
          used_for: [],
        },
      ],
    },
    draft: {
      note: null,
      sentences: [
        ...document!.findings.map(({ text }) => ({ section: "findings" as const, text })),
        { section: "findings", text: "The tumor shows strong enhancement." },
        { section: "background", text: "Typically, gliomas show heterogeneous enhancement [chunk_0001]." },
      ],
      reply: null,
    },
    safety_filter: {
      note: null,
      removed: [
        {
          section: "findings",
          text: "The tumor shows strong enhancement.",
          reason: "It describes details of the image, which the report writer never saw.",
        },
      ],
    },
    check: {
      note: null,
      sentences: [
        {
          section: "findings",
          text: wrong.text,
          status: "contradicted",
          label: wrong.check!.label,
          reason: wrong.check!.reason,
          claims: [
            {
              quote: "right hemisphere",
              said: "right hemisphere",
              status: "contradicted",
              label: "Location contradicted",
              measured: ["97% of the tumor is left of the midline, 3% right of it."],
              atlas_labels: [12, 22],
            },
          ],
        },
        {
          section: "findings",
          text: "It involves the frontal lobe.",
          status: "verified",
          label: "Location verified",
          reason: null,
          claims: [
            {
              quote: "frontal lobe",
              said: "frontal lobe",
              status: "verified",
              label: "Location verified",
              measured: ["82% of the tumor is in the frontal lobe."],
              atlas_labels: [11, 12],
            },
          ],
        },
        {
          section: "findings",
          text: "The appearance suggests a glioma (model confidence 61%).",
          status: "no_location_claim",
          label: "\u2013",
          reason: null,
          claims: [],
        },
      ],
    },
    final: {
      status: NOT_REVIEWED,
      sentences: (["findings", "impression"] as const).flatMap((section) =>
        document![section]
          .filter(({ place }) => place)
          .map(({ text, check }) => ({
            section,
            text,
            original: null,
            status: check!.status,
            label: check!.label,
          })),
      ),
      history: [],
      approval_warnings: [],
    },
    ...changes,
  };
}

export const FIXED_BY_DESIGN = "Written from fixed sentences: no AI draft was used for this report.";
export const NO_WRITER = "Written from fixed sentences because the local AI writer was not available.";

/** About a 2D image, written with fixed sentences: steps 2 to 4 are one line (D236). */
export function trail2d(line = NO_WRITER): ReportTrail {
  return trailOf({
    facts: {
      note: trailOf().facts.note,
      given: [
        { label: "Scan", value: "Single 2D image" },
        { label: "Tumor type", value: "Glioma (93% confidence)" },
        { label: "Certainty", value: "Certain" },
      ],
      also_measured: [{ label: "Outlined area", value: "2.0% of the image" }],
      limit: NOTE_2D,
    },
    passages: { note: line, passages: [] },
    draft: { note: line, sentences: [], reply: null },
    safety_filter: { note: line, removed: [] },
    check: {
      note: "Location is checked on 3D scans; this 2D image shows type and outline.",
      sentences: [],
    },
  });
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
  const header = report.document.header.map(({ label, value, missing }) => ({
    label,
    value: values[label] ?? value,
    missing: missing && !values[label],
  }));
  const review = report.review && { ...report.review, needs_patient_details: !details.name || !details.patient_id };
  return { ...report, review, document: { ...report.document, header, indication: details.indication ?? "Not provided" } };
}
