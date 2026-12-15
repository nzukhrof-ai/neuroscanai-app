// Words and numbers of the results page.

import type { FactsCard, Hemisphere, Scan, TumorLabel } from "@/lib/api/scans";

export const TUMOR_NAMES: Record<TumorLabel, string> = {
  glioma: "Glioma",
  meningioma: "Meningioma",
  pituitary: "Pituitary tumor",
  no_tumor: "No tumor found",
};

const HEMISPHERES: Record<Hemisphere, string> = {
  left: "Left",
  right: "Right",
  bilateral: "Both sides",
  midline: "Midline",
  cannot_verify: "Cannot verify",
};

const FORMATS: Record<Scan["upload_format"], string> = {
  dicom: "DICOM",
  dicom_zip: "DICOM series",
  nifti: "NIfTI",
  nifti_gz: "NIfTI",
  png: "PNG",
  jpeg: "JPEG",
};

/** Rounded down, so 69.9 % never reads as 70 % beside the word "uncertain", nor 99.9 % as 100 %. */
export function percent(confidence: number): number {
  return Math.floor(confidence * 100 + 1e-6);
}

/** "0:07", "12:30", "1:02:03". Never negative, if this computer's clock is behind the server's. */
export function elapsedText(milliseconds: number): string {
  const total = Math.max(0, Math.floor(milliseconds / 1000));
  const two = (n: number) => String(n).padStart(2, "0");
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  return hours > 0 ? `${hours}:${two(minutes)}:${two(total % 60)}` : `${minutes}:${two(total % 60)}`;
}

/** "2D image, PNG, analysed 15 Dec 2026, 11:05" */
export function scanSummary(scan: Scan): string {
  const parts = [FORMATS[scan.upload_format]];
  if (scan.input_type) parts.unshift(scan.input_type === "2d_image" ? "2D image" : "3D scan");
  if (scan.finished_at) {
    const when = new Date(scan.finished_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
    parts.push(`${scan.status === "done" ? "analysed" : "stopped"} ${when}`);
  }
  return parts.join(", ");
}

/** Where the tumor is and how big. Empty without a tumor. */
export function locationFacts(facts: FactsCard): { term: string; value: string }[] {
  if (!facts.tumor_present) return [];
  const flat = facts.input_type === "2d_image";
  const unverified = facts.hemisphere === "cannot_verify";
  const regions = (facts.regions ?? []).join(", ");
  return [
    { term: "Hemisphere", value: facts.hemisphere ? HEMISPHERES[facts.hemisphere] : "Not reported" },
    {
      term: "Regions",
      value: regions ? regions[0]!.toUpperCase() + regions.slice(1) : unverified ? "Cannot verify" : "Not reported",
    },
    {
      term: "Volume",
      value: facts.volume_ml === null ? (flat ? "Cannot measure" : "Not reported") : `${facts.volume_ml.toFixed(1)} ml`,
    },
  ];
}
