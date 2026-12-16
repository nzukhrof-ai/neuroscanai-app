// Typed calls for the scan endpoints (docs/api.md).

import { apiClient, type ApiClient } from "./client";
import type { PostFileOptions } from "./post-file";

export interface AnalyzerInfo {
  name: string;
  /** True while a stand-in model runs: its results mean nothing medically (D85). */
  mock: boolean;
}

export interface UploadedScan {
  scan_id: string;
  status: "queued";
}

export type TumorLabel = "glioma" | "meningioma" | "pituitary" | "no_tumor";
export type Hemisphere = "left" | "right" | "bilateral" | "midline" | "cannot_verify";
export type InputType = "3d_volume" | "2d_image";

/** The facts card (CLAUDE.md). Every key is always there; null when it does not apply. */
export interface FactsCard {
  input_type: InputType;
  is_brain_mri: boolean;
  tumor_present: boolean | null;
  tumor_type: { label: TumorLabel; confidence: number; uncertain: boolean } | null;
  hemisphere: Hemisphere | null;
  regions: string[] | null;
  volume_ml: number | null;
  mask_file: string | null;
}

export interface Scan {
  id: string;
  status: "queued" | "processing" | "done" | "failed" | "rejected";
  upload_format: "dicom" | "dicom_zip" | "nifti" | "nifti_gz" | "png" | "jpeg";
  input_type: InputType | null;
  /** These five are texts written for the user, or null. */
  burned_in_text_warning: string | null;
  /** Set when the file does not record its orientation: then no side may be shown (D104). */
  orientation_warning: string | null;
  error: string | null;
  uncertain: string | null;
  disclaimer: string;
  facts: FactsCard | null;
  /** The model that made this result (not the one new uploads go to, D95). */
  analyzer: AnalyzerInfo | null;
  /** The state of the report about this result; null until one is asked for. */
  report: ReportStatus | null;
  created_at: string;
  finished_at: string | null;
}

export type ReportStatus = "queued" | "processing" | "done" | "failed";

/** About the location claims in a sentence only: side, region, volume (D115). */
export type SentenceStatus = "verified" | "contradicted" | "cannot_verify" | "no_location_claim";

export interface SentenceCheck {
  status: SentenceStatus;
  evidence: string;
}

/** GET /scans/{id}/report. Every text is ready to show; null when it does not apply. */
export interface ScanReport {
  status: ReportStatus;
  error: string | null;
  /** Null until the status is done, like `checks`. */
  report: { findings: string[]; impression: string[]; sources: string[]; model: string } | null;
  /** One check per sentence, in the same order. */
  checks: { findings: SentenceCheck[]; impression: SentenceCheck[] } | null;
  contradicted: string | null;
  test_fault: string | null;
  test_model: string | null;
  clinical_information: string[];
  location_warning: string | null;
  uncertain: string | null;
  verified_note: string;
  disclaimer: string;
  created_at: string;
  finished_at: string | null;
}

/** The 404 for a scan of one's own that has no report yet; any other 404 means no such scan. */
export const NO_REPORT_DETAIL = "There is no report for this scan.";

const SCAN_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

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

export function scansApi(client: ApiClient = apiClient()) {
  return {
    analyzer: async () => (await client.request<AnalyzerInfo>("GET", "/scans/analyzer")).data,
    /** One file, as the raw body. Its name is not sent. */
    upload: async (file: Blob, options?: PostFileOptions) =>
      (await client.upload<UploadedScan>("/scans", file, options)).data,
    get: async (id: string, signal?: AbortSignal) =>
      (await client.request<Scan>("GET", scanPath(id), { signal })).data,
    /** PNG for a PNG or JPEG upload, otherwise NIfTI (.nii.gz). */
    image: async (id: string, signal?: AbortSignal) => client.download(`${scanPath(id)}/image`, signal),
    /** Asks for the report. Harmless when there is one already; starts again after a failed one. */
    writeReport: async (id: string) =>
      (await client.request<{ status: ReportStatus }>("POST", `${scanPath(id)}/report`)).data,
    report: async (id: string, signal?: AbortSignal) =>
      (await client.request<ScanReport>("GET", `${scanPath(id)}/report`, { signal })).data,
    reportPdf: async (id: string) => client.download(`${scanPath(id)}/report/pdf`),
    /** NIfTI (.nii.gz) on the image's grid. */
    mask: async (id: string, signal?: AbortSignal) => client.download(`${scanPath(id)}/mask`, signal),
  };
}
