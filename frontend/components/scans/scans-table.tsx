import { Trash2 } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Tag, type TagTone } from "@/components/ui/tag";
import type { ScanListItem, TumorLabel } from "@/lib/api/scans";
import { CHECKS_DISAGREE, percent, scanKind, shortReference, STATUS_NAMES, TUMOR_NAMES, whenText } from "@/lib/results/texts";
import { cn } from "@/lib/utils";

const HEAD = "bg-surface-muted px-4 py-2 text-left font-medium text-muted";
const CELL = "h-10 px-4 py-1";

/** Not in the accent: orange dates beside amber and red results would look like warnings (D230). */
const DATE_LINK =
  "font-medium text-text underline decoration-border-strong decoration-1 underline-offset-4 " +
  "hover:decoration-text hover:decoration-2 focus-visible:decoration-text focus-visible:decoration-2";

const TYPE_TONES: Record<TumorLabel, TagTone> = {
  glioma: "red",
  meningioma: "blue",
  pituitary: "grey",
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

function Result({ scan }: { scan: ScanListItem }) {
  if (scan.status !== "done" || !scan.result) {
    return <span className={cn("font-medium", STATUS_COLOURS[scan.status])}>{STATUS_NAMES[scan.status]}</span>;
  }
  return (
    <>
      {/* Checks that disagree get no type, and so no type's colour (D191). */}
      {scan.result.checks_disagree ? (
        <Tag tone="amber">{CHECKS_DISAGREE}</Tag>
      ) : (
        <Tag tone={TYPE_TONES[scan.result.label]}>{TUMOR_NAMES[scan.result.label]}</Tag>
      )}
      {scan.result.uncertain ? <span className="ml-2 font-medium text-uncertain">Uncertain</span> : null}
    </>
  );
}

/** `links`: with the way to the report; otherwise only its state (the dashboard). */
function Report({ scan, links }: { scan: ScanListItem; links: boolean }) {
  if (scan.report === null && !links) return <span className="text-muted">Not written</span>;
  if (scan.report === null) {
    // Opens the report page, where one button asks for the report.
    return (
      <Link href={`/analyses/${scan.id}/report`} className="text-accent-text hover:underline">
        Write report<span className="sr-only"> about the scan of {whenText(scan.created_at)}</span>
      </Link>
    );
  }
  if (scan.report === "failed") return <span className="font-medium text-error">Failed</span>;
  if (scan.report !== "done") return <span className="font-medium text-info">Being written</span>;
  if (!links) return <span className="font-medium text-verified">Ready</span>;
  return (
    <Link href={`/analyses/${scan.id}/report`} className="text-accent-text hover:underline">
      Open<span className="sr-only"> the report of {whenText(scan.created_at)}</span>
    </Link>
  );
}

/**
 * Scans as rows (DESIGN.md: tables). File names are never stored, because they often hold the
 * patient's name, so the date, the type and the reference tell scans apart. `onDelete` adds the
 * patient ID (never the name, D208), the reference, links to the reports and a delete button; the
 * dashboard shows none of them, but one "Open" button in each row (D228).
 */
export function ScansTable({
  scans,
  label,
  onDelete,
}: {
  scans: ScanListItem[];
  label: string;
  onDelete?: (scan: ScanListItem) => void;
}) {
  const head = cn(HEAD, onDelete && "sticky top-0 z-10 xl:top-(--bar-height)");
  return (
    // "relative" keeps the hidden screen-reader texts inside the box, or they would widen the page.
    // A box that scrolls sideways holds the sticky header back, so on wide screens it does not.
    // The dashboard's few rows share the width with other cards: they always scroll inside their own.
    <div className={cn("relative overflow-x-auto", onDelete && "xl:overflow-visible")}>
      <table aria-label={label} className="w-full whitespace-nowrap text-13 text-text">
        <thead>
          <tr className="border-b border-border">
            <th className={head}>Uploaded</th>
            {onDelete ? <th className={head}>Patient ID</th> : null}
            <th className={head}>Result</th>
            <th className={cn(head, "text-right")}>Confidence</th>
            <th className={head}>Scan</th>
            <th className={head}>Report</th>
            {onDelete ? (
              <>
                <th className={head}>Reference</th>
                <th className={head}>
                  <span className="sr-only">Delete</span>
                </th>
              </>
            ) : (
              <th className={head}>
                <span className="sr-only">Open</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {scans.map((scan) => (
            <tr key={scan.id} className="border-b border-border last:border-b-0 hover:bg-surface-hover">
              <td className={CELL}>
                {onDelete ? (
                  <Link href={`/analyses/${scan.id}`} className={DATE_LINK}>
                    {whenText(scan.created_at)}
                  </Link>
                ) : (
                  whenText(scan.created_at)
                )}
              </td>
              {onDelete ? (
                <td className={cn(CELL, "max-w-48 truncate")} title={scan.patient_id ?? undefined}>
                  {scan.patient_id}
                </td>
              ) : null}
              <td className={CELL}>
                <Result scan={scan} />
              </td>
              <td className={cn(CELL, "text-right")}>
                {scan.status === "done" && typeof scan.result?.confidence === "number" ? `${percent(scan.result.confidence)}%` : ""}
              </td>
              <td className={CELL}>{scanKind(scan)}</td>
              <td className={CELL}>{scan.status === "done" ? <Report scan={scan} links={onDelete !== undefined} /> : null}</td>
              {onDelete ? (
                <>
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
                </>
              ) : (
                <td className={cn(CELL, "text-right")}>
                  <Button asChild variant="secondary" size="sm">
                    <Link href={`/analyses/${scan.id}`}>
                      Open<span className="sr-only"> the analysis of {whenText(scan.created_at)}</span>
                    </Link>
                  </Button>
                </td>
              )}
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
