"use client";

import { Check, Download, FileText, Loader2, Pencil, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { PageHeader } from "@/components/app-shell/page-header";
import { PageMessage } from "@/components/page-message";
import { EditPatientDialog } from "@/components/patient/edit-patient-dialog";
import { TestBanner } from "@/components/test-banner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import { NO_REPORT_DETAIL, scansApi, type ReportStatus, type ScanReport } from "@/lib/api/scans";
import { saveFile } from "@/lib/download";
import { isRunning, useReport } from "@/lib/results/use-scan";
import { useWriteReport } from "@/lib/results/use-write-report";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

import { ApproveDialog } from "./approve-dialog";
import { KeyImage } from "./key-image";
import { MarksCard } from "./marks-card";
import { hasMarks, ReportDocument } from "./report-document";
import { ReportTrail } from "./report-trail";
import { ReviewPanel } from "./review-panel";

const ANNOUNCED: Record<ReportStatus, string> = {
  queued: "Waiting to be written",
  processing: "Writing the report",
  done: "Report finished",
  failed: "The report was not written",
};

function BackToResult({ id }: { id: string }) {
  return (
    <Button asChild variant="soft" size="xl">
      <Link href={`/analyses/${id}`}>Back to the result</Link>
    </Button>
  );
}

/** A page without a report to read: one card with what is the case and what to do (D234). */
function OneCard({ title, icon, children }: { title: string; icon: ReactNode; children: ReactNode }) {
  return (
    <div className="max-w-3xl">
      <PageHeader title={title} large />
      <div className="flex min-w-0 flex-col gap-4 rounded-lg border border-border bg-surface p-6.5 text-sm sm:flex-row sm:gap-4.5">
        {icon}
        <div className="grid min-w-0 flex-1 content-center gap-3.5">{children}</div>
      </div>
    </div>
  );
}

const ICON = "flex size-13 shrink-0 items-center justify-center rounded-full [&_svg]:size-6";

interface WriteProps {
  client: ApiClient;
  id: string;
  /** Why the last try failed; null when nobody has asked for a report yet. */
  failure: string | null;
  onAccepted: () => void;
}

/** No report yet, or the last try failed: the same request for both. */
function Write({ client, id, failure, onAccepted }: WriteProps) {
  const { busy, problem, write } = useWriteReport(client, id, onAccepted);
  const message = problem ?? failure;
  return (
    <OneCard
      title={failure ? "The report was not written" : "No report yet"}
      icon={
        <span aria-hidden="true" className={cn(ICON, failure ? "bg-error-bg text-error" : "bg-step-idle text-muted")}>
          {failure ? <TriangleAlert /> : <FileText />}
        </span>
      }
    >
      {message ? (
        <Alert tone="error" className="w-full">
          <AlertDescription className="text-sm text-text">{message}</AlertDescription>
        </Alert>
      ) : (
        <p className="text-muted">No report has been written about this result.</p>
      )}
      <div className="flex flex-wrap gap-2.5">
        <Button size="xl" onClick={write} loading={busy}>
          {failure ? "Try again" : "Write report"}
        </Button>
        <BackToResult id={id} />
      </div>
    </OneCard>
  );
}

function Waiting({ id, data, problem }: { id: string; data: ScanReport; problem: string | null }) {
  return (
    <OneCard
      title="Report in progress"
      icon={
        <span aria-hidden="true" className={cn(ICON, "bg-surface-muted text-accent")}>
          <Loader2 className="motion-safe:animate-spin" />
        </span>
      }
    >
      <p className="text-title font-semibold text-text">{ANNOUNCED[data.status]}</p>
      <p className="text-muted">
        The report appears here by itself. You can also leave and come back to this address later.
      </p>
      {problem ? (
        <Alert tone="warning" className="w-full">
          <AlertDescription className="text-text">{problem} This page keeps checking.</AlertDescription>
        </Alert>
      ) : null}
      <div>
        <BackToResult id={id} />
      </div>
    </OneCard>
  );
}

/** The steps of the trail are cards of their own, so there is no card around them. */
const TRAIL_FRAME = "border-transparent";

interface FinishedProps {
  client: ApiClient;
  id: string;
  data: ScanReport;
  /** Loads the page again from the start. */
  onRetry: () => void;
}

function Finished({ client, id, data: loaded, onRetry }: FinishedProps) {
  const [newer, setNewer] = useState<ScanReport | null>(null);
  const data = newer ?? loaded;
  const { review } = data;
  const canReview = review?.can_review === true;
  const [tab, setTab] = useState("report");
  const [editing, setEditing] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [approving, setApproving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  /** After a change: the same page with the new report, without losing one's place. */
  async function reload() {
    try {
      setNewer(await scansApi(client).report(id));
    } catch {
      onRetry(); // shows what is wrong, with "Try again"
    }
  }

  async function download() {
    setBusy(true);
    setProblem(null);
    try {
      const pdf = await scansApi(client).reportPdf(id);
      // The same name as the API gives it: part of a random id, nothing about the patient.
      saveFile(`neuroscanai-report-${id.slice(0, 8).toLowerCase()}.pdf`, pdf, "application/pdf");
    } catch (error) {
      setProblem(problemText(error));
    }
    setBusy(false);
  }

  const written = data.finished_at
    ? new Date(data.finished_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" })
    : null;
  // One primary button: approving, and once that is done (or for others) the PDF.
  const toApprove = canReview && !review.approved;
  const approve = <Button size="xl" onClick={() => setApproving(true)}>Approve report</Button>;
  const pdfButton = (
    <Button size="xl" variant={toApprove ? "soft" : "primary"} onClick={() => void download()} loading={busy}>
      {busy ? null : <Download aria-hidden="true" />}
      Download PDF
    </Button>
  );
  return (
    <div className="grid gap-4">
      <PageHeader
        title="Brain MRI analysis report"
        large
        note={
          <>
            {review ? (
              <span data-testid="review-status" className="break-words">
                {review.approved ? (
                  <Check aria-hidden="true" className="mr-1.5 inline size-4 align-[-3px] text-verified" />
                ) : null}
                <span className={cn("font-medium", review.approved ? "text-text" : "text-uncertain")}>{review.status}</span>
              </span>
            ) : null}{" "}
            {written ? <span className="ml-1.5">Written {written}</span> : null}
          </>
        }
        actions={
          <>
            <BackToResult id={id} />
            <Button variant="soft" size="xl" onClick={() => setEditing(true)}>
              <Pencil aria-hidden="true" />
              Edit patient details
            </Button>
            {pdfButton}
            {toApprove ? approve : null}
          </>
        }
      />
      {data.draft_banner ? (
        <Alert tone="error" role="note">
          <AlertTitle className="text-sm font-semibold">{data.draft_banner}</AlertTitle>
        </Alert>
      ) : null}
      <TestBanner text={data.test_banner} />
      {problem ? (
        <Alert tone="error">
          <AlertTitle>The PDF was not downloaded</AlertTitle>
          <AlertDescription className="text-text">{problem}</AlertDescription>
        </Alert>
      ) : null}
      {/* The report comes first for screen readers and on a phone; both sides end level on a wide screen. */}
      <div className="grid gap-4 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <div className={cn("min-w-0 rounded-lg border p-5.5", tab === "trail" ? TRAIL_FRAME : "border-border bg-surface")}>
          {canReview ? (
            <Tabs value={tab} onValueChange={setTab}>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <TabsList aria-label="Report and how it was made" className={cn(tab === "trail" && "bg-surface")}>
                  <TabsTrigger value="report">Report</TabsTrigger>
                  <TabsTrigger value="trail">Report trail</TabsTrigger>
                </TabsList>
                {tab === "report" && !reviewing ? (
                  <Button variant="soft" size="xl" onClick={() => setReviewing(true)}>
                    <Pencil aria-hidden="true" />
                    Review and edit
                  </Button>
                ) : null}
              </div>
              <TabsContent value="report" className="mt-4.5">
                {reviewing ? (
                  <ReviewPanel client={client} id={id} data={data} onChanged={reload} onDone={() => setReviewing(false)} />
                ) : (
                  <ReportDocument id={id} data={data} />
                )}
              </TabsContent>
              <TabsContent value="trail" className="-mx-5.5 mt-4.5 -mb-5.5">
                <ReportTrail client={client} id={id} />
              </TabsContent>
            </Tabs>
          ) : (
            <ReportDocument id={id} data={data} />
          )}
        </div>
        <div className="flex min-w-0 flex-col gap-4 lg:order-first">
          <KeyImage client={client} id={id} />
          {hasMarks(data) ? <MarksCard note={data.verified_note} /> : null}
        </div>
      </div>
      {canReview ? (
        <ApproveDialog
          open={approving}
          client={client}
          id={id}
          review={review}
          contradicted={data.contradicted}
          onClose={() => setApproving(false)}
          onApproved={() => {
            setApproving(false);
            void reload();
          }}
          onEditPatient={() => {
            setApproving(false);
            setEditing(true);
          }}
        />
      ) : null}
      <EditPatientDialog
        open={editing}
        client={client}
        scanId={id}
        onClose={() => setEditing(false)}
        onSaved={() => {
          setEditing(false);
          void reload();
        }}
      />
    </div>
  );
}

/** The report about one scan: asked for, waited for, read and downloaded here. */
export function ReportView({ id }: { id: string }) {
  const { client } = useSession();
  const [state, retry] = useReport(client, id);

  let content: ReactNode;
  if (state.state === "loading") {
    content = (
      <>
        <PageHeader title="Report" />
        <p className="text-13 text-muted">Loading the report</p>
      </>
    );
  } else if (state.state === "missing" && state.detail === NO_REPORT_DETAIL) {
    content = <Write client={client} id={id} failure={null} onAccepted={retry} />;
  } else if (state.state === "missing") {
    content = (
      <PageMessage title="Scan not found">
        <p className="text-sm text-muted">
          There is no scan at this address, or it belongs to another account. Check the address.
        </p>
        <Button asChild>
          <Link href="/analyses/new">New analysis</Link>
        </Button>
      </PageMessage>
    );
  } else if (state.state === "problem") {
    content = (
      <PageMessage title="Report">
        <Alert tone="error" className="w-full">
          <AlertTitle>The report could not be loaded</AlertTitle>
          <AlertDescription className="text-text">{state.message}</AlertDescription>
        </Alert>
        <div className="flex flex-wrap gap-2">
          <Button onClick={retry}>Try again</Button>
          <BackToResult id={id} />
        </div>
      </PageMessage>
    );
  } else if (isRunning(state.value)) {
    content = <Waiting id={id} data={state.value} problem={state.problem} />;
  } else if (state.value.status === "done") {
    content = <Finished client={client} id={id} data={state.value} onRetry={retry} />;
  } else {
    const failure = state.value.error ?? "The report could not be written. Try again.";
    content = <Write client={client} id={id} failure={failure} onAccepted={retry} />;
  }

  return (
    <>
      {/* Stays in the page while its content changes, so screen readers hear each step once. */}
      <p role="status" className="sr-only">
        {state.state === "ready" ? ANNOUNCED[state.value.status] : ""}
      </p>
      {content}
    </>
  );
}
