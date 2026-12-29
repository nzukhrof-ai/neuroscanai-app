// Words and numbers of the results page.

import type {
  FactsCard,
  Hemisphere,
  Scan,
  ScanListItem,
  TumorLabel,
} from "@/lib/api/scans";

export const TUMOR_NAMES: Record<TumorLabel, string> = {
  glioma: "Glioma",
  meningioma: "Meningioma",
  pituitary: "Pituitary tumor",
  no_tumor: "No tumor found",
  cannot_determine: "Tumor suspected, type not determined",
};

/** In a list, instead of the type; the scan's own page has the whole headline (D191). */
export const CHECKS_DISAGREE = "Checks disagree: possible abnormal area";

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

/** For a scan without a result, in lists. */
export const STATUS_NAMES: Record<Scan["status"], string> = {
  awaiting_files: "Waiting for the T2",
  choosing_series: "Choose series",
  queued: "Waiting",
  processing: "Being analysed",
  done: "Analysed",
  failed: "Failed",
  rejected: "Not accepted",
};

/** "16 Dec 2026, 11:05", in the time zone of this computer. */
export function whenText(iso: string): string {
  return new Date(iso).toLocaleString("en-GB", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

/** "2D image, PNG"; only the file type until the worker has read the file. */
export function scanKind(
  scan: Pick<ScanListItem, "input_type" | "upload_format">,
): string {
  const format = FORMATS[scan.upload_format];
  return scan.input_type
    ? `${scan.input_type === "2d_image" ? "2D image" : "3D scan"}, ${format}`
    : format;
}

/** The first block of the scan's id: enough to match a row with "Scan reference" in a PDF. */
export function shortReference(id: string): string {
  return id.slice(0, 8);
}

/** Rounded down, so 69.9 % never reads as 70 % beside the word "uncertain", nor 99.9 % as 100 %. */
export function percent(confidence: number): number {
  return Math.floor(confidence * 100 + 1e-6);
}

const IN_A_SENTENCE: Record<TumorLabel, string> = {
  glioma: "glioma",
  meningioma: "meningioma",
  pituitary: "pituitary tumor",
  no_tumor: "no tumor",
  cannot_determine: "a tumor whose type cannot be determined",
};

/**
 * "Most likely glioma (62%); meningioma also possible (30%)." with the notice behind it when the
 * result is uncertain (D175). Null when no classifier ran, for example a 3D scan without a tumor.
 */
export function classificationLine(
  classes: { label: TumorLabel; probability: number }[] | undefined,
  uncertain: string | null,
): string | null {
  const [first, second] = classes ?? [];
  if (!first) return null;
  const share = second ? percent(second.probability) : 0;
  const other =
    second && share >= 1
      ? `${IN_A_SENTENCE[second.label]} also possible (${share}%).`
      : "every other type is below 1%.";
  const line = `Most likely ${IN_A_SENTENCE[first.label]} (${percent(first.probability)}%); ${other}`;
  return uncertain ? `${line} ${uncertain}.` : line;
}

/** "2.5% of the image"; a small outline is never written as nothing. */
export function areaText(percentOfImage: number): string {
  return percentOfImage < 0.1
    ? "Under 0.1% of the image"
    : `${percentOfImage.toFixed(1)}% of the image`;
}

/** Why a tumor in a 2D image has no outline; null when it has one, or when there is no tumor. */
export function noOutlineText(facts: FactsCard | null): string | null {
  if (!facts?.tumor_present || facts.mask_file !== null) return null;
  return facts.tumor_type?.label === "cannot_determine"
    ? "No outline: the suspected tumor could not be outlined in this image."
    : "No outline: this result was made before 2D images were outlined. A new upload of the image is outlined.";
}

/** "0:07", "12:30", "1:02:03". Never negative, if this computer's clock is behind the server's. */
export function elapsedText(milliseconds: number): string {
  const total = Math.max(0, Math.floor(milliseconds / 1000));
  const two = (n: number) => String(n).padStart(2, "0");
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor(total / 60) % 60;
  return hours > 0
    ? `${hours}:${two(minutes)}:${two(total % 60)}`
    : `${minutes}:${two(total % 60)}`;
}

/** "2D image, PNG, analysed 15 Dec 2026, 11:05" */
export function scanSummary(scan: Scan): string {
  const parts = [scanKind(scan)];
  if (scan.finished_at) {
    parts.push(
      `${scan.status === "done" ? "analysed" : "stopped"} ${whenText(scan.finished_at)}`,
    );
  }
  return parts.join(", ");
}

/** As backend/app/reports/layout.py (D245). */
export const NOTE_2D =
  "This is a single 2D image: the tumor type is assessed. Side, region and volume need a 3D study.";
export const NOTE_2D_NO_TYPE = "This is a single 2D image. Side, region and volume need a 3D study.";

/** The one line in place of side, region and volume; null for a 3D scan and without a tumor. */
export function noteFor2d(facts: FactsCard, checksDisagree: boolean): string | null {
  if (!facts.tumor_present || facts.input_type !== "2d_image") return null;
  const typed = facts.tumor_type && facts.tumor_type.label !== "cannot_determine" && !checksDisagree;
  return typed ? NOTE_2D : NOTE_2D_NO_TYPE;
}

/**
 * Side, regions and volume of a 3D result; empty without a tumor. Its volume_ml is the tumor core (D171, D178),
 * so it is named so; with the real 3D models the whole tumor (core + edema) is shown beside it. A 2D result
 * has only the area of its outline, in percent of the image (D186), and noteFor2d() for the rest.
 */
export function locationFacts(
  facts: FactsCard,
  volumes?: { tumor_core_ml: number; whole_tumor_ml: number } | null,
  outlineArea?: number | null,
): { term: string; value: string }[] {
  if (!facts.tumor_present) return [];
  if (facts.input_type === "2d_image") {
    return typeof outlineArea === "number" ? [{ term: "Outlined area", value: areaText(outlineArea) }] : [];
  }
  const unverified = facts.hemisphere === "cannot_verify";
  const regions = (facts.regions ?? []).join(", ");
  return [
    {
      term: "Hemisphere",
      value: facts.hemisphere ? HEMISPHERES[facts.hemisphere] : "Not reported",
    },
    {
      term: "Regions",
      value: regions
        ? regions[0]!.toUpperCase() + regions.slice(1)
        : unverified
          ? "Cannot verify"
          : "Not reported",
    },
    {
      term: "Tumor core volume",
      value: facts.volume_ml === null ? "Not reported" : `${facts.volume_ml.toFixed(1)} ml`,
    },
    ...(volumes
      ? [
          {
            term: "Whole tumor volume",
            value: `${volumes.whole_tumor_ml.toFixed(1)} ml`,
          },
        ]
      : []),
  ];
}
