"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useId, useState, type ReactNode } from "react";

import { PageAction, PageHeader } from "@/components/app-shell/page-header";
import { PlaceholderPage } from "@/components/placeholder-page";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import type { ApiClient } from "@/lib/api/client";
import { isScanId, NO_REPORT_DETAIL, type Scan, type ScanListItem } from "@/lib/api/scans";
import { scanKind, shortReference, whenText } from "@/lib/results/texts";
import { trailSteps } from "@/lib/results/trail-steps";
import { useScanList } from "@/lib/results/use-scan-list";
import { isRunning, useReport, useScan } from "@/lib/results/use-scan";
import { useWriteReport } from "@/lib/results/use-write-report";
import { canOpenReportTrail } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

import { ReportTrail } from "../analyses/[id]/report/report-trail";
import { LiveSteps } from "./live-steps";

const PAGE_SIZE = 50;
const NO_FILTERS = {};

function Problem({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <div className="grid justify-items-start gap-3">
      <Alert tone="error" className="w-full">
        <AlertDescription className="text-text">{text}</AlertDescription>
      </Alert>
      {onRetry ? <Button onClick={onRetry}>Try again</Button> : null}
    </div>
  );
}

/** The last answer may be old, but the page keeps asking. */
function KeepsChecking({ problem }: { problem: string | null }) {
  if (!problem) return null;
  return (
    <Alert tone="warning">
      <AlertDescription className="text-text">{problem} This page keeps checking.</AlertDescription>
    </Alert>
  );
}

function WriteReport({ client, id, again, onAccepted }: { client: ApiClient; id: string; again: boolean; onAccepted: () => void }) {
  const { busy, problem, write } = useWriteReport(client, id, onAccepted);
  return (
    <div className="grid justify-items-start gap-3">
      {problem ? <Problem text={problem} /> : null}
      <Button size="xl" onClick={write} loading={busy}>
        {again ? "Try again" : "Write report"}
      </Button>
    </div>
  );
}

/** From the moment a report is asked for: the last two steps, then the whole trail (D211). */
function ReportPart({ client, scan }: { client: ApiClient; scan: Scan }) {
  const [state, retry] = useReport(client, scan.id);
  if (state.state === "loading") return <LiveSteps steps={trailSteps(scan, null)} />;
  if (state.state === "problem") return <Problem text={state.message} onRetry={retry} />;
  if (state.state === "missing") {
    return state.detail === NO_REPORT_DETAIL ? (
      <>
        <LiveSteps steps={trailSteps(scan, null)} />
        <WriteReport client={client} id={scan.id} again={false} onAccepted={retry} />
      </>
    ) : (
      <Problem text="This analysis was not found. It may have been deleted." />
    );
  }
  const report = state.value;
  if (report.status === "done") {
    return (
      <>
        <ReportTrail client={client} id={scan.id} />
        <PageAction>
          <Button asChild size="xl">
            <Link href={`/analyses/${scan.id}/report`}>Open report</Link>
          </Button>
        </PageAction>
      </>
    );
  }
  return (
    <>
      <LiveSteps steps={trailSteps(scan, report)} />
      <KeepsChecking problem={state.problem} />
      {report.status === "failed" ? (
        <>
          <Problem text={report.error ?? "The report could not be written. Try again."} />
          <WriteReport client={client} id={scan.id} again onAccepted={retry} />
        </>
      ) : null}
    </>
  );
}

function Selected({ client, id }: { client: ApiClient; id: string }) {
  const [state, retry] = useScan(client, id);
  const [asked, setAsked] = useState(false);
  if (state.state === "loading") return <p className="text-13 text-muted">Loading the analysis</p>;
  if (state.state === "problem") return <Problem text={state.message} onRetry={retry} />;
  if (state.state === "missing") return <Problem text="This analysis was not found. It may have been deleted." />;

  const scan = state.value;
  if (scan.status === "done" && (asked || scan.report !== null)) return <ReportPart client={client} scan={scan} />;
  let below: ReactNode = null;
  if (scan.status === "done") {
    below = <WriteReport client={client} id={id} again={false} onAccepted={() => setAsked(true)} />;
  } else if (!isRunning(scan)) {
    below = <Problem text={scan.error ?? "The analysis stopped."} />;
  } else if (scan.status === "awaiting_files") {
    below = <p className="text-13 text-muted">The analysis starts when the T2 has been uploaded.</p>;
  } else if (scan.status === "choosing_series") {
    below = <p className="text-13 text-muted">Open the analysis and choose the T1C and T2 series to continue.</p>;
  }
  return (
    <>
      <LiveSteps steps={trailSteps(scan, null)} />
      <KeepsChecking problem={state.problem} />
      {below}
      <p className="text-13">
        <Link href={`/analyses/${id}`} className="text-accent-text hover:underline">
          Open the analysis
        </Link>
      </p>
    </>
  );
}

/** Only "report ready" is added: any other state could be out of date while the list is open. */
function optionText(scan: ScanListItem): string {
  const ready = scan.report === "done" ? ", report ready" : "";
  return `${whenText(scan.created_at)}, ${scanKind(scan)}, ${shortReference(scan.id)}${ready}`;
}

const busy = (scan: ScanListItem) => isRunning(scan) || (scan.report !== null && isRunning({ status: scan.report }));

function Trails({ client }: { client: ApiClient }) {
  const list = useScanList(client, NO_FILTERS, PAGE_SIZE);
  const router = useRouter();
  const wanted = useSearchParams().get("analysis");
  const fieldId = useId();

  if (list.state === "loading") return <p className="text-13 text-muted">Loading your analyses</p>;
  if (list.state === "problem") return <Problem text={`The list could not be loaded. ${list.problem}`} onRetry={list.reload} />;
  const first = list.scans.find(busy) ?? list.scans[0];
  if (!first) {
    return (
      <div>
        <p className="text-sm text-muted">No reports yet</p>
        <Button asChild className="mt-4">
          <Link href="/analyses/new">Start a new analysis</Link>
        </Button>
      </div>
    );
  }
  const selected = wanted && isScanId(wanted) ? wanted : first.id;
  const listed = list.scans.some((scan) => scan.id === selected);
  return (
    <>
      <PageAction>
        <div className="flex max-w-full min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
          <Label htmlFor={fieldId}>Analysis</Label>
          <Select
            id={fieldId}
            className="h-11 max-w-full min-w-0 rounded-button px-3.5"
            value={selected}
            onChange={(event) => router.replace(`/report-trail?analysis=${event.target.value}`, { scroll: false })}
          >
            {listed ? null : <option value={selected}>Analysis {shortReference(selected)}</option>}
            {list.scans.map((scan) => (
              <option key={scan.id} value={scan.id}>
                {optionText(scan)}
              </option>
            ))}
          </Select>
          {list.hasMore ? (
            <Button variant="link" className="text-13" onClick={list.loadMore} loading={list.loadingMore}>
              Show older analyses
            </Button>
          ) : null}
        </div>
      </PageAction>
      {list.problem ? <Problem text={list.problem} /> : null}
      <Selected key={selected} client={client} id={selected} />
    </>
  );
}

/** How each report is made, live while it runs and in full afterwards (D218). One's own scans only. */
export function TrailPage() {
  const { user, client } = useSession();
  if (!canOpenReportTrail(user)) return <PlaceholderPage title="Report trail" text="This page is for clinicians." />;
  return (
    <div className="grid grid-cols-1 gap-4">
      <PageHeader title="Report trail" large note="How the report was made and checked, step by step" />
      <Trails client={client} />
    </div>
  );
}
