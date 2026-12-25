import { Trash2 } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import type { ScanListItem } from "@/lib/api/scans";
import { CHECKS_DISAGREE, percent, scanKind, shortReference, STATUS_NAMES, TUMOR_NAMES, whenText } from "@/lib/results/texts";
import { cn } from "@/lib/utils";

const HEAD = "sticky top-0 z-10 bg-surface px-4 py-2 text-left font-medium text-muted xl:top-12";
const CELL = "h-10 px-4 py-1";

function Result({ scan }: { scan: ScanListItem }) {
  if (scan.status !== "done" || !scan.result) {
    const stopped = scan.status === "failed" || scan.status === "rejected";
    return <span className={stopped ? "text-error" : "text-muted"}>{STATUS_NAMES[scan.status]}</span>;
  }
  return (
    <>
      {scan.result.checks_disagree ? CHECKS_DISAGREE : TUMOR_NAMES[scan.result.label]}
      {scan.result.uncertain ? <span className="ml-2 font-medium text-uncertain">Uncertain</span> : null}
    </>
  );
}

function Report({ scan }: { scan: ScanListItem }) {
  if (scan.report === null) {
    // Opens the report page, where one button asks for the report.
    return (
      <Link href={`/analyses/${scan.id}/report`} className="text-accent-text hover:underline">
        Write report<span className="sr-only"> about the scan of {whenText(scan.created_at)}</span>
      </Link>
    );
  }
  if (scan.report === "failed") return <span className="text-error">Failed</span>;
  if (scan.report !== "done") return <span className="text-muted">Being written</span>;
  return (
    <Link href={`/analyses/${scan.id}/report`} className="text-accent-text hover:underline">
      Open<span className="sr-only"> the report of {whenText(scan.created_at)}</span>
    </Link>
  );
}

/**
 * Scans as rows (DESIGN.md: tables). File names are never stored, because they often hold the
 * patient's name, so the date, the type and the reference tell scans apart. `onDelete` adds the
 * patient ID (never the name, D208), the reference and a delete button; the dashboard shows none of them.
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
  return (
    // "relative" keeps the hidden screen-reader texts inside the box, or they would widen the page.
    // A box that scrolls sideways holds the sticky header back, so on wide screens it does not.
    <div className="relative overflow-x-auto xl:overflow-visible">
      <table aria-label={label} className="w-full whitespace-nowrap text-13 text-text">
        <thead>
          <tr className="border-b border-border">
            <th className={HEAD}>Uploaded</th>
            {onDelete ? <th className={HEAD}>Patient ID</th> : null}
            <th className={HEAD}>Result</th>
            <th className={cn(HEAD, "text-right")}>Confidence</th>
            <th className={HEAD}>Scan</th>
            <th className={HEAD}>Report</th>
            {onDelete ? (
              <>
                <th className={HEAD}>Reference</th>
                <th className={HEAD}>
                  <span className="sr-only">Delete</span>
                </th>
              </>
            ) : null}
          </tr>
        </thead>
        <tbody>
          {scans.map((scan) => (
            <tr key={scan.id} className="border-b border-border last:border-b-0 hover:bg-surface-hover">
              <td className={CELL}>
                <Link href={`/analyses/${scan.id}`} className="font-medium text-accent-text hover:underline">
                  {whenText(scan.created_at)}
                </Link>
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
              <td className={CELL}>{scan.status === "done" ? <Report scan={scan} /> : null}</td>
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
              ) : null}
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
