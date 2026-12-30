// Typed calls for the scan endpoints (docs/api.md).

import { apiClient, type ApiClient } from "./client";
import type { PostFileOptions } from "./post-file";

/** One model file that made a result, with its SHA-256 (D157). */
export interface ModelFile {
  model: string;
  version: string;
  file: string;
  sha256: string;
}

export interface AnalyzerInfo {
  name: string;
  /** True while a stand-in model runs: its results mean nothing medically (D85). */
  mock: boolean;
  /** The real models only; empty for the mock and in lists. */
  files?: ModelFile[];
  /** The gatekeeper's answer. Never shown on a page: scores belong in the audit log and the export. */
  gate?: { probability: number; threshold: number } | null;
  /** The real 3D models (D178): how the segmentation ran; `note` set after a GPU memory failure. */
  segmentation?: {
    setting: string;
    description: string;
    device: string;
    note: string | null;
  } | null;
  /** The real 3D models: the facts card's volume_ml is the tumor core; the whole tumor is beside it. */
  volumes?: { tumor_core_ml: number; whole_tumor_ml: number } | null;
  /** The probability of every class, most likely first; empty when no classifier ran (D175). */
  classes?: { label: TumorLabel; probability: number }[];
  /** Whether those are calibrated (temperature-scaled); null without a classifier. */
  calibrated?: boolean | null;
  /** Why a 3D tumor has no side or regions, other than a missing orientation. */
  location_note?: string | null;
  /** The real 2D models: how much of the image is outlined, in percent (D186); null without an outline. */
  outline_area_percent?: number | null;
}

export interface UploadedScan {
  scan_id: string;
  /** "awaiting_files": a 3D study whose T2 has not been sent yet (D177). */
  status: "queued" | "awaiting_files";
}

/** A 3D study: T1C + T2 of one examination, sent one after the other (D177). */
export interface StudyInfo {
  /** Only the T1C when the study was started without a T2. */
  sequences: ("t1c" | "t2")[];
  /** What the study still waits for; empty once it is complete. */
  waiting_for: "t2"[];
  /** Counted from the T1C's upload; then the study is deleted. */
  wait_minutes: number;
  /** Set when the files could not show they are of the same patient and examination (NIfTI). */
  match_warning: string | null;
  /** Set when the study was analysed with an empty T2, or without one (D181). */
  t2_warning: string | null;
}

export type StudySequence = "t1c" | "t2";

/** One series of an upload that holds several (D227). */
export interface SeriesItem {
  number: number;
  /** Null when there is none, or when it could name the patient. */
  description: string | null;
  modality: string | null;
  images: number;
  /** YYYY-MM-DD */
  date: string | null;
  /** What it can be chosen as; empty when it cannot be chosen. */
  roles: StudySequence[];
  /** Why it cannot be chosen, ready to show. */
  problem: string | null;
  has_preview: boolean;
}

/** GET /scans/{id}/series, while the status is "choosing_series". */
export interface SeriesList {
  /** One series is needed for each. */
  choose: StudySequence[];
  series: SeriesItem[];
  /** Without a choice the upload is deleted then. */
  expires_at: string;
}

/** "cannot_determine": a tumor is suspected in a 2D image but could not be outlined (D186). */
export type TumorLabel =
  "glioma" | "meningioma" | "pituitary" | "no_tumor" | "cannot_determine";
export type Hemisphere =
  "left" | "right" | "bilateral" | "midline" | "cannot_verify";
export type InputType = "3d_volume" | "2d_image";

/** The facts card (CLAUDE.md). Every key is always there; null when it does not apply. */
export interface FactsCard {
  input_type: InputType;
  is_brain_mri: boolean;
  tumor_present: boolean | null;
  tumor_type: {
    label: TumorLabel;
    /** Null exactly for "cannot_determine". */
    confidence: number | null;
    uncertain: boolean;
  } | null;
  hemisphere: Hemisphere | null;
  regions: string[] | null;
  volume_ml: number | null;
  mask_file: string | null;
}

/** The two checks of a 2D image disagree: ready-made texts, the same as in the PDF (D191). */
export interface ChecksDisagree {
  headline: string;
  /** "Outline resembles: pituitary" */
  resembles: string;
}

export interface Scan {
  id: string;
  status:
    | "awaiting_files"
    | "choosing_series"
    | "queued"
    | "processing"
    | "done"
    | "failed"
    | "rejected";
  upload_format: "dicom" | "dicom_zip" | "nifti" | "nifti_gz" | "png" | "jpeg";
  input_type: InputType | null;
  /** Null for a single upload. */
  study: StudyInfo | null;
  /** These five are texts written for the user, or null. */
  burned_in_text_warning: string | null;
  /** Set when the file does not record its orientation: then no side may be shown (D104). */
  orientation_warning: string | null;
  error: string | null;
  /** Set when the scan was refused but its image can still be looked at (D156, D188). */
  refusal?: "not_brain_mri" | "skull_stripped" | null;
  uncertain: string | null;
  /** Why it is uncertain, when that is not a low confidence (D187). */
  uncertain_reason?: string | null;
  /** When set, shown instead of the type and its confidence (D191). */
  checks_disagree?: ChecksDisagree | null;
  /** While a stand-in checks the reports: the banner's words. */
  test_banner?: string | null;
  disclaimer: string;
  facts: FactsCard | null;
  /** The model that made this result (not the one new uploads go to, D95). */
  analyzer: AnalyzerInfo | null;
  /** The state of the report about this result; null until one is asked for. */
  report: ReportStatus | null;
  /** While processing: the step it is at, in words (D178). */
  progress?: string | null;
  /** The same as a code, for the Report trail page (D218). A 2D image stays at the first one. */
  step?: "checking_files" | "segmenting" | "classifying" | "measuring" | null;
  created_at: string;
  finished_at: string | null;
}

export type ReportStatus = "queued" | "processing" | "done" | "failed";

/** About the location claims in a sentence only: side, region, volume (D115). */
export type SentenceStatus =
  "verified" | "contradicted" | "cannot_verify" | "no_location_claim";

/** One checkable statement, found by the claim extractor (backend/app/reports/claims.py, D131). */
export interface ClaimCheck {
  type: "location" | "volume" | "size" | "midline_crossing";
  side: "left" | "right" | "bilateral" | "midline" | null;
  region: string | null;
  value_ml: number | null;
  max_diameter_mm: number | null;
  polarity: "affirmed" | "negated";
  certainty: "definite" | "hedged";
  /** Character offsets in the sentence: sentence.slice(start, end). */
  start: number;
  end: number;
  status: Exclude<SentenceStatus, "no_location_claim">;
}

/** Ready-made words for one sentence. */
export interface ShownCheck {
  status: SentenceStatus;
  label: string;
  /** Only for contradicted and cannot verify. */
  reason: string | null;
  /** One line per claim, only when such a sentence holds several. */
  claims: string[];
}

export interface SentenceCheck {
  status: SentenceStatus;
  evidence: string;
  /** Empty for reports checked before claims were stored. */
  claims: ClaimCheck[];
}

/** Where a background sentence comes from (D165). */
export interface SourceDetail {
  id: string;
  title: string;
  year: number;
  page: number;
}

/** One general sentence from the reference library; it gets no status (D165). */
export interface BackgroundSentence {
  text: string;
  /** The id of its entry in `source_details`. */
  source: string;
}

/** The stored text, more than the page shows (D205). `background` and `source_details` are empty for older reports. */
export interface ReportText {
  findings: string[];
  impression: string[];
  sources: string[];
  model: string;
  background: BackgroundSentence[];
  source_details: SourceDetail[];
}

/** One line of the shown report; `check` is null for a fixed line of the app, which has no status. */
export interface ShownSentence {
  text: string;
  check: ShownCheck | null;
  /** Its place in the stored report, sent back with an edit; null for a fixed line of the app. */
  place: SentencePlace | null;
  /** The clinician's words, not the AI's (D212). */
  edited: boolean;
}

export type ReportPart = "findings" | "impression";

export interface SentencePlace {
  section: ReportPart;
  index: number;
}

/** What the clinician did with the report (D212, D213). */
export interface ReportReview {
  /** "AI draft, not yet reviewed" or who approved it and when; the same as on the PDF. */
  status: string;
  approved: boolean;
  /** Sentences that no longer read as the AI wrote them. */
  changed: number;
  /** May open the trail, edit and approve: the owner of the scan with the clinician role. */
  can_review: boolean;
  /** The patient's name or ID is missing: the server refuses an approval (D224). */
  needs_patient_details: boolean;
  /** Sent back with an edit or an approval, so nobody changes a report they are not looking at. */
  version: string;
  suggested_name: string | null;
  removed: (SentencePlace & { text: string })[];
}

export interface SentenceEdit extends SentencePlace {
  /** Null removes the sentence. */
  text: string | null;
  version: string;
  /** "Save anyway", after a warning. */
  confirm: boolean;
}

/** `saved` false: nothing was stored, because the warnings were not confirmed yet. */
export interface EditAnswer {
  saved: boolean;
  warnings: string[];
}

interface Fact {
  label: string;
  value: string;
}

export interface TrailClaim {
  /** The words in the sentence. */
  quote: string;
  said: string;
  status: SentenceStatus;
  label: string;
  measured: string[];
  /** Values of the named place in the region map; empty when there is nothing to colour. */
  atlas_labels: number[];
}

export interface TrailSentence {
  section: ReportPart;
  text: string;
  status: SentenceStatus;
  label: string;
  reason: string | null;
  claims: TrailClaim[];
}

export interface TrailEdit {
  number: number;
  at: string;
  by: string;
  section: ReportPart;
  old: string | null;
  new: string | null;
  status_before: string;
  status_after: string;
  warnings: string[];
}

/** An edit contradicts the analysis on the tumor: nothing is approved until that is confirmed (D247). */
export interface ApprovalAnswer {
  approved: boolean;
  warnings: string[];
}

/** GET /scans/{id}/report/trail (D211). Every text is ready to show and names no model. */
export interface ReportTrail {
  facts: {
    note: string;
    given: Fact[];
    also_measured: Fact[];
    /** Set when the models got a converted image (`canonicalImage`): what was changed (D258). */
    image_note?: string | null;
    limit: string | null;
  };
  passages: {
    note: string | null;
    passages: {
      title: string;
      year: number;
      page: number;
      excerpt: string | null;
      /** The background sentences taken from it; empty: not used. */
      used_for: string[];
    }[];
  };
  draft: {
    note: string | null;
    sentences: { section: ReportPart | "background"; text: string }[];
    reply: string | null;
  };
  safety_filter: {
    note: string | null;
    removed: { section: ReportPart | "background"; text: string; reason: string }[];
  };
  check: { note: string | null; sentences: TrailSentence[] };
  final: {
    status: string;
    sentences: {
      section: ReportPart;
      /** Null: removed by the clinician. */
      text: string | null;
      /** The AI's sentence, only when it was changed or removed. */
      original: string | null;
      status: SentenceStatus | null;
      label: string | null;
    }[];
    history: TrailEdit[];
    /** Asked before approving, because an edit contradicts the analysis (D247). */
    approval_warnings: { at: string; by: string; warnings: string[]; choice: string }[];
  };
}

/** The report as the page and the PDF show it, in this order (D205). */
export interface ReportSections {
  /** `missing`: nothing was entered; the value then says so, in grey (D224). */
  header: { label: string; value: string; missing: boolean }[];
  examination: string;
  technique: string[];
  indication: string;
  findings: ShownSentence[];
  impression: ShownSentence[];
  limitations: string[];
}

/** GET /scans/{id}/report. Every text is ready to show; null when it does not apply. */
export interface ScanReport {
  status: ReportStatus;
  /** While it is processing (D218). */
  step?: "writing" | "checking" | null;
  error: string | null;
  /** Null until the status is done, like `checks`. */
  report: ReportText | null;
  /** One check per sentence, in the same order. */
  checks: { findings: SentenceCheck[]; impression: SentenceCheck[] } | null;
  /** What the page and the PDF write beside each sentence, in the same order (D201). */
  shown: { findings: ShownCheck[]; impression: ShownCheck[] } | null;
  /** Set for a report checked before the real checker (D203). */
  checker_notice: string | null;
  contradicted: string | null;
  test_fault: string | null;
  /** Set when the language model could not write the report and fixed sentences were used. */
  fallback: string | null;
  test_model: string | null;
  /** While a stand-in checks the reports: the banner's words. */
  /** On every report until it is approved; the PDF has it too (D246). */
  draft_banner: string | null;
  test_banner: string | null;
  /** Null until the status is done. */
  document: ReportSections | null;
  review: ReportReview | null;
  /** Best guess and runner-up of an uncertain result, ending with the words of `uncertain` (D215). */
  type_line: string | null;
  /** Set when the study was analysed with an empty T2, or without one (D184). */
  t2_warning: string | null;
  uncertain: string | null;
  /** Why it is uncertain, when that is not a low confidence (D187). */
  uncertain_reason: string | null;
  /** When set, the headline of the report (D191). */
  checks_disagree?: ChecksDisagree | null;
  verified_note: string;
  disclaimer: string;
  created_at: string;
  finished_at: string | null;
}

/** One row of GET /scans. */
/**
 * Who the patient is, for the header of the report (D207). Every field is optional. Kept apart from
 * the scan and encrypted; no AI step gets it.
 */
export interface PatientDetails {
  name: string | null;
  patient_id: string | null;
  /** Whole years. */
  age: number | null;
  sex: "female" | "male" | "other" | null;
  referring_doctor: string | null;
  indication: string | null;
  /** YYYY-MM-DD */
  exam_date: string | null;
}

/** The API's text when they are stored but damaged; saving them again repairs it. */
export const DETAILS_UNREADABLE =
  "The stored patient details could not be read. Enter them again.";

export interface ScanListItem {
  id: string;
  status: Scan["status"];
  upload_format: Scan["upload_format"];
  input_type: InputType | null;
  /** Null while running, and for a scan that was not accepted. */
  result: {
    label: TumorLabel;
    /** Null also when the checks disagree. */
    confidence: number | null;
    uncertain: boolean;
    checks_disagree?: boolean;
  } | null;
  analyzer: AnalyzerInfo | null;
  report: ReportStatus | null;
  /** Only when the list was asked for with patient IDs (History, D208). */
  patient_id?: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface ScanPage {
  scans: ScanListItem[];
  /** Every scan that matches, not only those on this page. */
  total: number;
  /** Send as `after` for the next page; null on the last one. */
  next: string | null;
}

export interface ScanFilters {
  /** "active": waiting for files (a 3D study), waiting, or being analysed. */
  status?: "active" | "done" | "failed" | "rejected";
  result?: TumorLabel;
  uncertain?: boolean;
}

/** GET /scans/summary: counts of one's own scans. */
export interface ScanSummary {
  analysed_since: number;
  active: number;
  uncertain: number;
  /** Finished reports without and with a valid approval. */
  to_review: number;
  approved: number;
}

/** What the dashboard shows of the patient (D231). */
export interface PatientShown {
  name: string | null;
  patient_id: string | null;
  /** Damaged: "Could not be read", never "Not provided". */
  unreadable: boolean;
}

/** GET /scans/dashboard. Each call that shows a name or an ID is audited once. */
export interface DashboardData {
  /** The newest five. */
  recent: { scan: ScanListItem; patient: PatientShown }[];
  /** The newest finished 3D scan, also when it is not in `recent`. */
  latest_3d: { scan: Scan; patient: PatientShown } | null;
}

/** The 404 for a scan of one's own that has no report yet; any other 404 means no such scan. */
export const NO_REPORT_DETAIL = "There is no report for this scan.";

const SCAN_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Whether this is a scan id. Check ids from the address bar first: they become part of an API
 * path, and something like "../auth/me" must not reach another endpoint.
 */
export function isScanId(value: string): boolean {
  return SCAN_ID.test(value);
}

function scanPath(id: string): string {
  if (!isScanId(id)) throw new Error("not a scan id");
  return `/scans/${id}`;
}

/** The time zone of this computer, for the dates the server writes into a report (D190). */
function timeZoneQuery(): string {
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return zone ? `?${new URLSearchParams({ tz: zone })}` : "";
}

export function scansApi(client: ApiClient = apiClient()) {
  return {
    /** One's own scans, newest first. */
    list: async (
      options: ScanFilters & {
        limit: number;
        after?: string;
        patientIds?: boolean;
      },
      signal?: AbortSignal,
    ) => {
      const params = new URLSearchParams({ limit: String(options.limit) });
      if (options.status) params.set("status", options.status);
      if (options.result) params.set("result", options.result);
      if (options.uncertain) params.set("uncertain", "true");
      if (options.after) params.set("after", options.after);
      if (options.patientIds) params.set("patient_ids", "true");
      return (
        await client.request<ScanPage>("GET", `/scans?${params}`, { signal })
      ).data;
    },
    summary: async (since: Date) =>
      (
        await client.request<ScanSummary>(
          "GET",
          `/scans/summary?${new URLSearchParams({ since: since.toISOString() })}`,
        )
      ).data,
    dashboard: async (signal?: AbortSignal) =>
      (await client.request<DashboardData>("GET", "/scans/dashboard", { signal })).data,
    /** Deletes the scan with its result, report and files. There is no undo. */
    remove: async (id: string) => {
      await client.request<void>("DELETE", scanPath(id));
    },
    /** One file, as the raw body. Its name is not sent. */
    upload: async (file: Blob, options?: PostFileOptions) =>
      (await client.upload<UploadedScan>("/scans", file, options)).data,
    /** The T1C of a new 3D study; the study then waits for its T2. */
    startStudy: async (file: Blob, options?: PostFileOptions) =>
      (await client.upload<UploadedScan>("/scans/studies", file, options)).data,
    /** A 3D study from one zip with a whole examination: the T1C and the T2 are chosen after it. */
    startExamination: async (file: Blob, options?: PostFileOptions) =>
      (
        await client.upload<UploadedScan>(
          "/scans/studies/examination",
          file,
          options,
        )
      ).data,
    /** The series to choose from. */
    series: async (id: string, signal?: AbortSignal) =>
      (
        await client.request<SeriesList>("GET", `${scanPath(id)}/series`, {
          signal,
        })
      ).data,
    /** A small PNG of the middle slice. */
    seriesPreview: async (id: string, number: number, signal?: AbortSignal) =>
      client.download(`${scanPath(id)}/series/${number}/preview`, signal),
    /** Continues with these series. The server deletes all others at once. */
    chooseSeries: async (
      id: string,
      choice: Partial<Record<StudySequence, number>>,
    ) => {
      await client.request<UploadedScan>("POST", `${scanPath(id)}/series`, {
        body: choice,
      });
    },
    /** The T2 of a waiting 3D study; the study is then analysed. */
    addT2: async (id: string, file: Blob, options?: PostFileOptions) =>
      (
        await client.upload<UploadedScan>(
          `${scanPath(id)}/sequences/t2`,
          file,
          { ...options, method: "PUT" },
        )
      ).data,
    get: async (id: string, signal?: AbortSignal) =>
      (await client.request<Scan>("GET", scanPath(id), { signal })).data,
    /** For the form that changes them; every field is null when nothing is stored. */
    patientDetails: async (id: string, signal?: AbortSignal) =>
      (
        await client.request<PatientDetails>(
          "GET",
          `${scanPath(id)}/patient-details`,
          { signal },
        )
      ).data,
    /** Replaces all of them; with every field empty nothing is kept. */
    savePatientDetails: async (id: string, details: PatientDetails) =>
      (
        await client.request<PatientDetails>(
          "PUT",
          `${scanPath(id)}/patient-details`,
          { body: details },
        )
      ).data,
    /** PNG for a PNG or JPEG upload, otherwise NIfTI (.nii.gz). */
    image: async (id: string, signal?: AbortSignal) =>
      client.download(`${scanPath(id)}/image`, signal),
    /** A 2D image as the models saw it (PNG, D258); only when the trail's `image_note` is set. */
    canonicalImage: async (id: string, signal?: AbortSignal) =>
      client.download(`${scanPath(id)}/canonical`, signal),
    /** The T2 of a finished 3D study, on the grid of its image (the T1C). */
    imageT2: async (id: string, signal?: AbortSignal) =>
      client.download(`${scanPath(id)}/image/t2`, signal),
    /** Asks for the report. Harmless when there is one already; starts again after a failed one. */
    writeReport: async (id: string) =>
      (
        await client.request<{ status: ReportStatus }>(
          "POST",
          `${scanPath(id)}/report`,
        )
      ).data,
    report: async (id: string, signal?: AbortSignal) =>
      (
        await client.request<ScanReport>(
          "GET",
          `${scanPath(id)}/report${timeZoneQuery()}`,
          { signal },
        )
      ).data,
    reportPdf: async (id: string) =>
      client.download(`${scanPath(id)}/report/pdf${timeZoneQuery()}`),
    trail: async (id: string, signal?: AbortSignal) =>
      (
        await client.request<ReportTrail>(
          "GET",
          `${scanPath(id)}/report/trail${timeZoneQuery()}`,
          { signal },
        )
      ).data,
    editReport: async (id: string, edit: SentenceEdit) =>
      (
        await client.request<EditAnswer>(
          "POST",
          `${scanPath(id)}/report/edits`,
          { body: edit },
        )
      ).data,
    /** `confirm`: "Approve anyway", after the warnings of an answer with `approved` false (D247). */
    approveReport: async (id: string, name: string, version: string, confirm = false) =>
      (
        await client.request<ApprovalAnswer>("POST", `${scanPath(id)}/report/approval`, {
          body: { name, version, confirm },
        })
      ).data,
    /** "Go back" on those warnings: only recorded. */
    wentBack: async (id: string, version: string) => {
      await client.request<void>("POST", `${scanPath(id)}/report/approval/went-back`, { body: { version } });
    },
    /** The brain region map (NIfTI, .nii.gz), the same for every scan. */
    atlasRegions: async (signal?: AbortSignal) =>
      client.download("/scans/atlas-regions", signal),
    /** NIfTI (.nii.gz) on the image's grid. Real 3D results: 1 tumor core, 2 edema; others: 1 tumor. */
    mask: async (id: string, signal?: AbortSignal) =>
      client.download(`${scanPath(id)}/mask`, signal),
    /** The 3D view's surfaces (lib/viewer/mesh.ts). 404: no tumor, or not built for an older scan. */
    mesh: async (id: string, signal?: AbortSignal) =>
      client.download(`${scanPath(id)}/mesh`, signal),
  };
}
