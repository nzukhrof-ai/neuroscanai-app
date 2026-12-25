"use client";

import { Download, Loader2, Pencil } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";

import { PageMessage } from "@/components/page-message";
import { EditPatientDialog } from "@/components/patient/edit-patient-dialog";
import { TestBanner } from "@/components/test-banner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import { NO_REPORT_DETAIL, scansApi, type ReportStatus, type ScanReport } from "@/lib/api/scans";
import { saveFile } from "@/lib/download";
import { isRunning, useReport } from "@/lib/results/use-scan";
import { useWriteReport } from "@/lib/results/use-write-report";
import { useSession } from "@/lib/session/session-provider";

import { ReportDocument } from "./report-document";

const ANNOUNCED: Record<ReportStatus, string> = {
  queued: "Waiting to be written",
  processing: "Writing the report",
  done: "Report finished",
  failed: "The report was not written",
};

function BackToResult({ id }: { id: string }) {
  return (
    <Button asChild variant="secondary">
      <Link href={`/analyses/${id}`}>Back to the result</Link>
    </Button>
  );
}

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
    <PageMessage title={failure ? "The report was not written" : "No report yet"}>
      {message ? (
        <Alert tone="error" className="w-full">
          <AlertDescription className="text-text">{message}</AlertDescription>
        </Alert>
      ) : (
        <p className="text-sm text-muted">No report has been written about this result.</p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button onClick={write} loading={busy}>
          {failure ? "Try again" : "Write report"}
        </Button>
        <BackToResult id={id} />
      </div>
    </PageMessage>
  );
}

function Waiting({ id, data, problem }: { id: string; data: ScanReport; problem: string | null }) {
  return (
    <PageMessage title="Report in progress">
      <div className="grid w-full gap-2 rounded-md border border-border bg-surface p-4">
        <div className="flex items-center gap-2">
          <Loader2 className="size-4 shrink-0 text-muted motion-safe:animate-spin" aria-hidden="true" />
          <p className="text-sm font-medium text-text">{ANNOUNCED[data.status]}</p>
        </div>
        <p className="text-13 text-muted">
          The report appears here by itself. You can also leave and come back to this address later.
        </p>
      </div>
      {problem ? (
        <Alert tone="warning" className="w-full">
          <AlertDescription className="text-text">{problem} This page keeps checking.</AlertDescription>
        </Alert>
      ) : null}
      <BackToResult id={id} />
    </PageMessage>
  );
}

interface FinishedProps {
  client: ApiClient;
  id: string;
  data: ScanReport;
  /** The patient details were changed: the report has to be asked for again. */
  onChanged: () => void;
}

function Finished({ client, id, data, onChanged }: FinishedProps) {
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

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
  return (
    <div className="grid max-w-220 gap-4">
      <TestBanner text={data.test_banner} />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text">Brain MRI analysis report</h1>
          {written ? <p className="mt-1 text-13 text-muted">Written {written}</p> : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <BackToResult id={id} />
          <Button variant="secondary" onClick={() => setEditing(true)}>
            <Pencil aria-hidden="true" />
            Edit patient details
          </Button>
          <Button onClick={() => void download()} loading={busy}>
            {busy ? null : <Download aria-hidden="true" />}
            Download PDF
          </Button>
        </div>
      </div>
      {problem ? (
        <Alert tone="error">
          <AlertTitle>The PDF was not downloaded</AlertTitle>
          <AlertDescription className="text-text">{problem}</AlertDescription>
        </Alert>
      ) : null}
      <ReportDocument id={id} data={data} />
      <EditPatientDialog
        open={editing}
        client={client}
        scanId={id}
        onClose={() => setEditing(false)}
        onSaved={() => {
          setEditing(false);
          onChanged();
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
    content = <p className="text-13 text-muted">Loading the report</p>;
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
    content = <Finished client={client} id={id} data={state.value} onChanged={retry} />;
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
