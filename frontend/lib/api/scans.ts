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
  created_at: string;
  finished_at: string | null;
}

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
    /** NIfTI (.nii.gz) on the image's grid. */
    mask: async (id: string, signal?: AbortSignal) => client.download(`${scanPath(id)}/mask`, signal),
  };
}
