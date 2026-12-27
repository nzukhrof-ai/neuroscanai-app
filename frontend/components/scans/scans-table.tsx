import { Trash2 } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Tag, type TagTone } from "@/components/ui/tag";
import type { ScanListItem, TumorLabel } from "@/lib/api/scans";
import { CHECKS_DISAGREE, percent, scanKind, shortReference, STATUS_NAMES, TUMOR_NAMES, whenText } from "@/lib/results/texts";
import { cn } from "@/lib/utils";

const HEAD = "bg-surface-muted px-3 py-2.5 text-left font-normal text-muted first:pl-5.5 last:pr-5.5 dark:bg-surface";
/** Taller than the other tables (40px): the picture of the History page (D235). */
const CELL = "h-15.75 px-3 py-1 first:pl-5.5 last:pr-5.5";

/** Not in the accent: orange dates beside amber and red results would look like warnings (D230). */
const DATE_LINK =
  "font-medium text-text underline decoration-border-strong decoration-1 underline-offset-4 " +
  "hover:decoration-text hover:decoration-2 focus-visible:decoration-text focus-visible:decoration-2";

const TYPE_TONES: Record<TumorLabel, TagTone> = {
  glioma: "red",
  meningioma: "blue",
  pituitary: "purple",
  no_tumor: "green",
  cannot_determine: "amber",
};

const STATUS_COLOURS: Record<ScanListItem["status"], string> = {
  awaiting_files: "text-uncertain",
  choosing_series: "text-uncertain",
  queued: "text-muted",
  processing: "text-info",
  done: "text-verified",
  failed: "text-error",
  rejected: "text-error",
};

/** The tumor type as a tag, or how far the scan is. */
export function ResultTag({ scan }: { scan: ScanListItem }) {
  if (scan.status !== "done" || !scan.result) {
    return <span className={cn("font-medium", STATUS_COLOURS[scan.status])}>{STATUS_NAMES[scan.status]}</span>;
  }
  // Checks that disagree get no type, and so no type's colour (D191).
  return scan.result.checks_disagree ? (
    <Tag tone="amber">{CHECKS_DISAGREE}</Tag>
  ) : (
    <Tag tone={TYPE_TONES[scan.result.label]}>{TUMOR_NAMES[scan.result.label]}</Tag>
  );
}

/** The state of the report in words, without a link (the dashboard). */
export function ReportState({ report }: { report: ScanListItem["report"] }) {
  if (report === null) return <span className="text-muted">Not written</span>;
  if (report === "failed") return <span className="font-medium text-error">Failed</span>;
  if (report !== "done") return <span className="font-medium text-info">Being written</span>;
  return <span className="font-medium text-verified">Ready</span>;
}

/** The state of the report, with the way to it. */
function Report({ scan }: { scan: ScanListItem }) {
  if (scan.report === null) {
    // Opens the report page, where one button asks for the report.
    return (
      <Link href={`/analyses/${scan.id}/report`} className="text-accent-text hover:underline">
        Write report<span className="sr-only"> about the scan of {whenText(scan.created_at)}</span>
      </Link>
    );
  }
  if (scan.report !== "done") return <ReportState report={scan.report} />;
  return (
    <Link href={`/analyses/${scan.id}/report`} className="text-accent-text hover:underline">
      Open<span className="sr-only"> the report of {whenText(scan.created_at)}</span>
    </Link>
  );
}

/**
 * Scans as rows (DESIGN.md: tables). File names are never stored, because they often hold the
 * patient's name, so the date, the type and the reference tell scans apart. The patient ID is shown,
 * never the name (D208). The dashboard has a table of its own (components/dashboard).
 */
export function ScansTable({
  scans,
  label,
  onDelete,
}: {
  scans: ScanListItem[];
  label: string;
  onDelete: (scan: ScanListItem) => void;
}) {
  const head = cn(HEAD, "sticky top-0 z-10 xl:top-(--bar-height)");
  return (
    // "relative" keeps the hidden screen-reader texts inside the box, or they would widen the page.
    // A box that scrolls sideways holds the sticky header back, so on wide screens it does not.
    <div className="relative overflow-x-auto xl:overflow-visible">
      <table aria-label={label} className="w-full whitespace-nowrap text-sm text-text">
        <thead>
          <tr className="border-b border-border">
            <th className={head}>Uploaded</th>
            <th className={head}>Patient ID</th>
            <th className={head}>Result</th>
            <th className={cn(head, "text-right")}>Confidence</th>
            <th className={head}>Scan</th>
            <th className={head}>Report</th>
            <th className={head}>Reference</th>
            <th className={head}>
              <span className="sr-only">Delete</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {scans.map((scan) => (
            <tr key={scan.id} className="border-b border-border last:border-b-0 hover:bg-surface-hover">
              <td className={CELL}>
                <Link href={`/analyses/${scan.id}`} className={DATE_LINK}>
                  {whenText(scan.created_at)}
                </Link>
              </td>
              <td className={cn(CELL, "max-w-48 truncate")} title={scan.patient_id ?? undefined}>
                {scan.patient_id}
              </td>
              <td className={CELL}>
                <ResultTag scan={scan} />
                {scan.status === "done" && scan.result?.uncertain ? (
                  <span className="ml-2 font-medium text-uncertain">Uncertain</span>
                ) : null}
              </td>
              <td className={cn(CELL, "text-right")}>
                {scan.status === "done" && typeof scan.result?.confidence === "number" ? `${percent(scan.result.confidence)}%` : ""}
              </td>
              <td className={CELL}>{scanKind(scan)}</td>
              <td className={CELL}>{scan.status === "done" ? <Report scan={scan} /> : null}</td>
              <td className={cn(CELL, "text-muted")} title={scan.id}>
                {shortReference(scan.id)}
              </td>
              <td className={cn(CELL, "text-right")}>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={`Delete the scan of ${whenText(scan.created_at)}`}
                  onClick={() => onDelete(scan)}
                >
                  <Trash2 aria-hidden="true" strokeWidth={1.75} />
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Says so when any of these results came from a stand-in model (D85, D95). */
export function testModelText(scans: ScanListItem[]): string | null {
  return scans.some((scan) => scan.analyzer?.mock)
    ? "Results in this list were made by a test model. They have no medical meaning."
    : null;
}
