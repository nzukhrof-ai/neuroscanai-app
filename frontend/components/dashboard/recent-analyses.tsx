import Link from "next/link";
import { useId } from "react";

import { ReportState, ResultTag } from "@/components/scans/scans-table";
import { Button } from "@/components/ui/button";
import type { DashboardData } from "@/lib/api/scans";
import { percent, scanKind, whenText } from "@/lib/results/texts";
import type { DashboardState } from "@/lib/results/use-dashboard";
import { cn } from "@/lib/utils";

import { PatientCell } from "./patient-text";

const HEAD = "bg-surface-muted py-2 pr-2 text-left font-normal text-muted dark:bg-surface";
const CELL = "py-3 pr-2 align-middle";
/** The first and last cell line up with the title above them. */
const FIRST = "pl-5.5";
const LAST = "pr-5.5 text-right";

/** Two lines in a row, so that patient and scan fit without scrolling sideways. */
function RecentTable({ rows }: { rows: DashboardData["recent"] }) {
  return (
    // "relative" keeps the hidden screen-reader texts inside the box. On a phone the table scrolls in it.
    <div className="relative overflow-x-auto">
      <table aria-label="Recent analyses" className="w-full min-w-155 table-fixed text-sm text-text">
        <thead>
          <tr className="border-b border-border">
            <th scope="col" className={cn(HEAD, FIRST, "w-[24%]")}>
              Patient
            </th>
            <th scope="col" className={cn(HEAD, "w-[22%]")}>
              Scan
            </th>
            <th scope="col" className={cn(HEAD, "w-[19%]")}>
              Result
            </th>
            <th scope="col" className={cn(HEAD, "w-[13%] pr-4 text-right")}>
              Confidence
            </th>
            <th scope="col" className={cn(HEAD, "w-[9%]")}>
              Report
            </th>
            <th scope="col" className={cn(HEAD, LAST, "w-[13%]")}>
              <span className="sr-only">Open</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ scan, patient }) => {
            const done = scan.status === "done";
            const confidence = done ? scan.result?.confidence : null;
            return (
              <tr key={scan.id} className="border-b border-border hover:bg-surface-hover">
                <th scope="row" className={cn(CELL, FIRST, "text-left font-normal")}>
                  <PatientCell patient={patient} />
                </th>
                <td className={CELL}>
                  {scanKind(scan)}
                  <span className="block text-13 text-muted">{whenText(scan.created_at)}</span>
                </td>
                <td className={CELL}>
                  <ResultTag scan={scan} />
                </td>
                <td className={cn(CELL, "pr-4 text-right")}>
                  {typeof confidence === "number" ? `${percent(confidence)}%` : null}
                  {done && scan.result?.uncertain ? <span className="block text-13 font-medium text-uncertain">Uncertain</span> : null}
                </td>
                <td className={cn(CELL, "text-13")}>{done ? <ReportState report={scan.report} /> : null}</td>
                <td className={cn(CELL, LAST)}>
                  <Button asChild variant="secondary" size="lg" className="px-3.5 font-normal">
                    <Link href={`/analyses/${scan.id}`}>
                      Open<span className="sr-only"> the analysis of {whenText(scan.created_at)}</span>
                    </Link>
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Content({ dashboard }: { dashboard: DashboardState }) {
  if (dashboard.state === "loading") return <p className="px-5.5 py-8 text-13 text-muted">Loading your analyses</p>;
  if (dashboard.state === "problem") {
    return (
      <div className="px-5.5 py-8">
        <p role="alert" className="text-sm text-text">
          The list could not be loaded. {dashboard.problem}
        </p>
        <Button variant="secondary" className="mt-3" onClick={dashboard.reload}>
          Try again
        </Button>
      </div>
    );
  }
  if (dashboard.data.recent.length > 0) return <RecentTable rows={dashboard.data.recent} />;
  return (
    <div className="px-5.5 py-8">
      <p className="text-sm text-muted">No analyses yet.</p>
      <Button asChild variant="secondary" className="mt-3">
        <Link href="/analyses/new">New analysis</Link>
      </Button>
    </div>
  );
}

export function RecentAnalyses({ dashboard }: { dashboard: DashboardState }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="min-w-0 overflow-clip rounded-lg border border-border bg-surface">
      <div className="flex min-h-17 flex-wrap items-center justify-between gap-x-4 gap-y-2 bg-bar px-5.5 py-3 text-bar-text [--focus:var(--bar-focus)]">
        <h2 id={id} className="text-title font-semibold">
          Recent analyses
        </h2>
        <Link
          href="/history"
          className="inline-flex min-h-10 items-center rounded-button bg-bar-button px-4 text-sm font-medium text-bar-link hover:underline dark:-mr-4"
        >
          View all in History
        </Link>
      </div>
      <Content dashboard={dashboard} />
    </section>
  );
}
