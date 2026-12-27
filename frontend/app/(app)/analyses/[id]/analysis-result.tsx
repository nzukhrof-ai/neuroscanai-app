"use client";

import { Ban, Loader2, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { StepBar } from "@/components/analysis/step-bar";
import { PageHeader } from "@/components/app-shell/page-header";
import { BrainCard } from "@/components/illustration/brain-card";
import { DeleteScanDialog } from "@/components/scans/delete-scan-dialog";
import { PageMessage } from "@/components/page-message";
import { TestBanner } from "@/components/test-banner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ImageViewer } from "@/components/viewer/image-viewer";
import { ModelViewer, type ModelLegend } from "@/components/viewer/model-viewer";
import { SliceViewer } from "@/components/viewer/slice-viewer";
import { useBesideTabs, ViewerFrame, ViewerMessage } from "@/components/viewer/viewer-frame";
import type { ApiClient } from "@/lib/api/client";
import { ApiError, problemText } from "@/lib/api/errors";
import { scansApi, type Scan } from "@/lib/api/scans";
import { forgetReport, isReportWanted } from "@/lib/results/auto-report";
import { analysisSteps, type TrailStep } from "@/lib/results/trail-steps";
import { classificationLine, elapsedText, noOutlineText, scanSummary, whenText } from "@/lib/results/texts";
import { isRunning, useReport, useScan } from "@/lib/results/use-scan";
import { imageProblem, useScanImage } from "@/lib/results/use-scan-image";
import { useWriteReport } from "@/lib/results/use-write-report";
import { canOpenReportTrail } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";
import { readMesh } from "@/lib/viewer/mesh";
import { readSecondVolume, type GreyVolume } from "@/lib/viewer/volume-3d";

import { StepsCard } from "../../report-trail/live-steps";
import { FactsPanel } from "./facts-panel";
import { NextStep } from "./next-step";
import { SeriesPicker } from "./series-picker";

const SLOW_AFTER_MS = 2 * 60 * 1000;
/** A 3D study normally takes minutes, so it is called slow later. */
const SLOW_STUDY_AFTER_MS = 20 * 60 * 1000;

function NewAnalysisButton({ primary = false }: { primary?: boolean }) {
  return (
    <Button asChild variant={primary ? "primary" : "soft"} size={primary ? "md" : "xl"}>
      <Link href="/analyses/new">New analysis</Link>
    </Button>
  );
}

/** Asks first, then goes to the history: the page of a deleted scan has nothing left to show. */
function DeleteButton({ client, scan }: { client: ApiClient; scan: Scan }) {
  const router = useRouter();
  const [asking, setAsking] = useState(false);
  return (
    <>
      <Button variant="soft-danger" size="xl" onClick={() => setAsking(true)}>
        Delete scan
      </Button>
      <DeleteScanDialog
        client={client}
        scan={asking ? { id: scan.id, when: whenText(scan.created_at) } : null}
        onClose={() => setAsking(false)}
        onDeleted={() => router.replace("/history")}
      />
    </>
  );
}

/**
 * The way to the report, or "Write report" when there is none or the last try failed. An analysis
 * started from New analysis asks for its report by itself (D229); any other by this button.
 */
function ReportButton({ client, scan }: { client: ApiClient; scan: Scan }) {
  const router = useRouter();
  const page = `/analyses/${scan.id}/report`;
  const { busy, problem, write } = useWriteReport(client, scan.id, () => router.push(page));
  if (scan.report !== null && scan.report !== "failed") {
    return (
      <Button asChild size="xl">
        <Link href={page}>Open report</Link>
      </Button>
    );
  }
  return (
    <>
      {problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">The report was not started. {problem}</AlertDescription>
        </Alert>
      ) : null}
      <Button size="xl" onClick={write} loading={busy}>
        Write report
      </Button>
    </>
  );
}

/**
 * The page of a running analysis (D233): the turning brain on the left, what runs now on the right. What
 * runs now comes first in the page, so on a narrow screen it is above the brain.
 */
function ProgressPage({ title = "Analysis in progress", scan, follow, children }: {
  title?: string;
  scan: Scan;
  /** Started from New analysis: the step bar goes on here. */
  follow: boolean;
  children: ReactNode;
}) {
  // A study is known to be a 3D scan before the worker has read its files.
  const known: Scan = scan.study ? { ...scan, input_type: "3d_volume" } : scan;
  return (
    <div className="grid gap-6">
      <PageHeader title={title} large note={scanSummary(known)} />
      {follow ? <StepBar current="Analyse" /> : null}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.08fr)]">
        <div className="flex min-w-0 flex-col items-start gap-4">{children}</div>
        <BrainCard className="lg:order-first" />
      </div>
    </div>
  );
}

/** What runs now and for how long, with the steps under it. */
function RunningCard({ scan, text, steps, announce, children }: {
  scan: Scan;
  text: string;
  steps: TrailStep[];
  announce: boolean;
  children?: (elapsed: number) => ReactNode;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const elapsed = now - Date.parse(scan.created_at); // from the server, so a reload does not restart it
  return (
    <>
      <div
        className={cn(
          "grid w-full content-start gap-3 rounded-lg border border-border bg-surface p-5.5",
          steps.length === 0 && "flex-1",
        )}
      >
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className="flex min-w-0 items-center gap-3">
            <Loader2 className="size-5 shrink-0 text-accent motion-safe:animate-spin" aria-hidden="true" />
            <p className="text-title font-semibold text-text">{text}</p>
          </div>
          {/* A timer is not read out every second; each step is announced by the page. */}
          <p role="timer" className="ml-auto text-sm text-muted">
            Elapsed time {elapsedText(elapsed)}
          </p>
        </div>
        {children?.(elapsed)}
      </div>
      {steps.length > 0 ? (
        <div className="flex w-full flex-1 flex-col">
          <StepsCard steps={steps} announce={announce} />
        </div>
      ) : null}
    </>
  );
}

function KeepsChecking({ problem }: { problem: string | null }) {
  if (!problem) return null;
  return (
    <Alert tone="warning" className="w-full">
      <AlertDescription className="text-text">{problem} This page keeps checking.</AlertDescription>
    </Alert>
  );
}

/** `follow`: started from New analysis, so its report comes next (D229). */
function Waiting({ scan, problem, follow }: { scan: Scan; problem: string | null; follow: boolean }) {
  const queued = scan.status === "queued";
  const waitingForT2 = scan.status === "awaiting_files";
  return (
    <ProgressPage title={waitingForT2 ? "3D study waiting for its T2" : undefined} scan={scan} follow={follow}>
      <RunningCard scan={scan} text={stepText(scan)} steps={waitingForT2 ? [] : analysisSteps(scan, null, follow)} announce={false}>
        {(elapsed) =>
          waitingForT2 ? (
            <p className="text-sm text-text">
              The T1C has arrived, the T2 has not. Without the T2 the study is deleted{" "}
              {scan.study?.wait_minutes ?? 30} minutes after the T1C was uploaded. To try again, start a new
              analysis with both files.
            </p>
          ) : (
            <>
              <p className="text-sm text-muted">
                {scan.study ? "A 3D study usually takes several minutes. " : ""}The result appears here by itself. You can also leave and open it from History later.
                {follow ? " The report starts after the analysis, if this page is open." : ""}
              </p>
              {elapsed > (scan.study ? SLOW_STUDY_AFTER_MS : SLOW_AFTER_MS) ? (
                <p className="text-sm text-text">
                  {queued
                    ? "This is taking longer than usual. A scan that has waited for an hour is deleted and must be uploaded again."
                    : "This is taking longer than usual. Large scans need more time."}
                </p>
              ) : null}
            </>
          )
        }
      </RunningCard>
      <KeepsChecking problem={problem} />
    </ProgressPage>
  );
}

interface ReportPhaseProps {
  client: ApiClient;
  scan: Scan;
  /** The result can be shown; `problem` says why there is no report. */
  onEnd: (problem: string | null) => void;
}

/** The analysis is finished and its report was asked for: followed until it is there. */
function ReportProgress({ client, scan, onEnd }: ReportPhaseProps) {
  const [state] = useReport(client, scan.id);
  const report = state.state === "ready" ? state.value : null;
  const ended = report ? !isRunning(report) : state.state !== "loading";
  // When only the question about it failed, the report may well be written: the result says how it is.
  const failure = report?.status === "failed" ? (report.error ?? "Try again.") : null;
  useEffect(() => {
    if (ended) onEnd(failure);
  }, [ended, failure, onEnd]);

  const queued = report?.status !== "processing";
  return (
    <>
      <RunningCard
        scan={scan}
        text={queued ? "Analysis finished. The report is waiting its turn" : "Analysis finished. Writing the report"}
        steps={analysisSteps(scan, report, true)}
        announce
      >
        {() => (
          <p className="text-sm text-muted">
            Reports are written one at a time, which can take some minutes. The result opens when this one is ready.
            It is also written if you go on now.
          </p>
        )}
      </RunningCard>
      <KeepsChecking problem={state.state === "ready" ? state.problem : null} />
      <Button variant="soft" size="xl" onClick={() => onEnd(null)}>
        View result now
      </Button>
    </>
  );
}

/** Asks for the report once. The server never makes a second one, also after a reload (docs/api.md). */
function ReportPhase({ client, scan, onEnd }: ReportPhaseProps) {
  const [asked, setAsked] = useState(scan.report !== null);
  const started = useRef(asked);
  const { id } = scan;
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    scansApi(client)
      .writeReport(id)
      .then(
        () => setAsked(true),
        (error: unknown) => onEnd(problemText(error)),
      );
  }, [client, id, onEnd]);
  return (
    <ProgressPage scan={scan} follow>
      {asked ? (
        <ReportProgress client={client} scan={scan} onEnd={onEnd} />
      ) : (
        <RunningCard scan={scan} text="Analysis finished. Asking for the report" steps={analysisSteps(scan, null, true)} announce={false} />
      )}
    </ProgressPage>
  );
}

/** Says so when the result came from a stand-in model (D85, D95). */
function TestModelNotice({ scan }: { scan: Scan }) {
  if (!scan.analyzer?.mock) return null;
  return (
    <Alert tone="info">
      <AlertTitle>Test model</AlertTitle>
      <AlertDescription className="text-text">
        This result was made by a test model. It has no medical meaning.
      </AlertDescription>
    </Alert>
  );
}

/** A missing T2 cannot be shown, and an empty one is only black (D181). */
function hasT2(scan: Scan): boolean {
  return scan.study !== null && scan.study.t2_warning === null;
}

function Viewer({ client, scan }: { client: ApiClient; scan: Scan }) {
  const [state, retry] = useScanImage(client, scan);
  const besideTabs = useBesideTabs();
  const scans = useMemo(() => scansApi(client), [client]);
  const { id } = scan;
  const loadT2 = useCallback(
    async (t1c: GreyVolume, signal: AbortSignal) => {
      try {
        return await readSecondVolume(await scans.imageT2(id, signal), t1c);
      } catch (error) {
        throw new Error(imageProblem(error), { cause: error }); // ready to show
      }
    },
    [scans, id],
  );
  if (state.state === "loading") {
    return (
      <ViewerMessage>
        <p role="status" className="text-muted">
          Loading the image
        </p>
        {scan.input_type === "3d_volume" ? <p className="text-muted">A 3D scan can take a while.</p> : null}
      </ViewerMessage>
    );
  }
  if (state.state === "failed") {
    return (
      <ViewerMessage>
        <p role="alert">The image could not be shown. {state.message}</p>
        <Button variant="secondary" onClick={retry}>
          Try again
        </Button>
      </ViewerMessage>
    );
  }
  return (
    <>
      {state.maskProblem ? (
        // Under the tabs, which stand at the top left of the frame on a wide screen.
        <Alert tone="error" className={cn("flex flex-wrap items-center justify-between gap-3", besideTabs && "xl:mt-16")}>
          <div>
            <AlertTitle>The tumor outline is missing from this image</AlertTitle>
            <AlertDescription className="text-text">{state.maskProblem}</AlertDescription>
          </div>
          <Button variant="secondary" size="sm" onClick={retry}>
            Try again
          </Button>
        </Alert>
      ) : null}
      {state.picture.kind === "3d" ? (
        <SliceViewer
          volume={state.picture.volume}
          mask={state.picture.mask}
          noTumor={scan.facts?.tumor_present === false}
          oriented={scan.orientation_warning === null}
          divided={Boolean(scan.analyzer?.volumes)}
          loadT2={hasT2(scan) ? loadT2 : undefined}
        />
      ) : (
        <ImageViewer image={state.picture.image} mask={state.picture.mask} />
      )}
    </>
  );
}

/** What the colours of the 3D model are, with the volumes the analysis measured. */
function modelLegend(scan: Scan): ModelLegend[] {
  const volumes = scan.analyzer?.volumes;
  if (!volumes) return [{ name: "Tumor", colour: "bg-tumor", ml: scan.facts?.volume_ml ?? null }];
  return [
    { name: "Tumor core", colour: "bg-tumor", ml: volumes.tumor_core_ml },
    { name: "Edema", colour: "bg-edema", ml: null },
    { name: "Whole tumor", ml: volumes.whole_tumor_ml },
  ];
}

/**
 * A 3D result with a tumor has two views, the slices and the 3D model (D217); any other has only the
 * first, without tabs. Both stay in the page once opened, so nothing is fetched twice.
 */
function Views({ client, scan }: { client: ApiClient; scan: Scan }) {
  const scans = useMemo(() => scansApi(client), [client]);
  const [opened, setOpened] = useState(false);
  const { id } = scan;
  const load = useCallback(
    async (signal: AbortSignal) => {
      try {
        return await readMesh(await scans.mesh(id, signal));
      } catch (error) {
        const missing = error instanceof ApiError && error.status === 404;
        throw new Error(
          missing ? "There is no 3D model for this scan yet. The slices show the same outline." : imageProblem(error),
          { cause: error },
        );
      }
    },
    [scans, id],
  );
  if (scan.input_type !== "3d_volume" || !scan.facts?.mask_file) return <Viewer client={client} scan={scan} />;
  const content = "mt-0 flex min-w-0 flex-1 flex-col gap-3.5 data-[state=inactive]:hidden";
  return (
    <Tabs asChild defaultValue="slices" onValueChange={(tab) => tab === "model" && setOpened(true)}>
      <div className="flex min-w-0 flex-1 flex-col">
        <ViewerFrame>
          <TabsList aria-label="Views" className="z-10 xl:absolute xl:top-5.5 xl:left-5.5">
            <TabsTrigger value="slices">Slices</TabsTrigger>
            <TabsTrigger value="model">3D view</TabsTrigger>
          </TabsList>
          <TabsContent value="slices" forceMount className={content}>
            <Viewer client={client} scan={scan} />
          </TabsContent>
          <TabsContent value="model" forceMount className={content}>
            {opened ? (
              <ModelViewer load={load} oriented={scan.orientation_warning === null} legend={modelLegend(scan)} />
            ) : null}
          </TabsContent>
        </ViewerFrame>
      </div>
    </Tabs>
  );
}

function Result({ client, scan, reportProblem }: { client: ApiClient; scan: Scan; reportProblem: string | null }) {
  const { user } = useSession();
  const noOutline = noOutlineText(scan.facts);
  return (
    <div className="grid gap-4">
      <PageHeader
        title="Analysis result"
        large
        note={scanSummary(scan)}
        actions={
          <>
            {canOpenReportTrail(user) ? (
              <Button asChild variant="soft" size="xl">
                <Link href={`/report-trail?analysis=${scan.id}`}>Report trail</Link>
              </Button>
            ) : null}
            <NewAnalysisButton />
            <DeleteButton client={client} scan={scan} />
          </>
        }
      />
      <TestBanner text={scan.test_banner} />
      {reportProblem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">The report was not written. {reportProblem}</AlertDescription>
        </Alert>
      ) : null}

      {scan.uncertain ? (
        <Alert tone="warning">
          <AlertTitle>{scan.uncertain}</AlertTitle>
          <AlertDescription className="text-text">
            {scan.uncertain_reason ??
              (scan.study?.t2_warning
                ? "Without a usable T2, this result cannot stand on its own."
                : "The model is not confident enough for this result to stand on its own.")}
          </AlertDescription>
        </Alert>
      ) : null}

      {scan.study?.t2_warning ? (
        <Alert tone="warning">
          <AlertDescription className="text-text">{scan.study.t2_warning}</AlertDescription>
        </Alert>
      ) : null}

      {/* Both sides end level: the picture and the last card take the height that is left. */}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_21rem] xl:grid-cols-[minmax(0,1fr)_24.375rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Views client={client} scan={scan} />
          {noOutline ? (
            <p className="text-13 text-text" data-testid="no-outline">
              {noOutline}
            </p>
          ) : null}
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          {scan.facts ? (
            <FactsPanel
              facts={scan.facts}
              disclaimer={scan.disclaimer}
              orientationWarning={scan.orientation_warning ?? scan.analyzer?.location_note ?? null}
              volumes={scan.analyzer?.volumes ?? null}
              classification={classificationLine(scan.analyzer?.classes, scan.uncertain)}
              outlineArea={scan.analyzer?.outline_area_percent ?? null}
              disagree={scan.checks_disagree ?? null}
            />
          ) : null}
          <TestModelNotice scan={scan} />
          {scan.study?.match_warning ? (
            <Alert tone="info">
              <AlertTitle>Same examination not confirmed</AlertTitle>
              <AlertDescription className="text-text">{scan.study.match_warning}</AlertDescription>
            </Alert>
          ) : null}
          {scan.burned_in_text_warning ? (
            <Alert tone="info">
              <AlertTitle>Text in the image</AlertTitle>
              <AlertDescription className="text-text">{scan.burned_in_text_warning}</AlertDescription>
            </Alert>
          ) : null}
          <NextStep report={scan.report} approves={canOpenReportTrail(user)}>
            <ReportButton client={client} scan={scan} />
          </NextStep>
        </div>
      </div>
    </div>
  );
}

/**
 * Refused, but the image is kept so it can be looked at: the gatekeeper could not confirm a brain
 * MRI (D156), or the skull is missing (D188). About 0.8% of real brain MRIs are not confirmed, so
 * that is not a final verdict. There is no result and no way to analyse it anyway. The scores are
 * in the audit log, not here (owner's rule).
 */
function Refused({ client, scan }: { client: ApiClient; scan: Scan }) {
  return (
    <div className="grid gap-4">
      <PageHeader title="Scan not accepted" large />
      <TestBanner text={scan.test_banner} />
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <StoppedCard client={client} scan={scan} reason={scan.error}>
          {scan.refusal === "not_brain_mri" ? (
            <p className="text-muted">
              About 1 in 125 real brain MRIs is not confirmed. If this is a brain MRI, a specialist should review the
              image.
            </p>
          ) : null}
          <p className="text-muted">There is no result for this scan.</p>
          <TestModelNotice scan={scan} />
          <p className="text-text">{scan.disclaimer}</p>
        </StoppedCard>
        <div className="flex min-w-0 flex-col gap-4">
          <Viewer client={client} scan={scan} />
        </div>
      </div>
    </div>
  );
}

/** Why there is no result, and what to do next (D233). The page's title says which of the two it is. */
function StoppedCard({ client, scan, reason, children }: {
  client: ApiClient;
  scan: Scan;
  reason: string | null;
  children: ReactNode;
}) {
  const Icon = scan.status === "rejected" ? Ban : TriangleAlert;
  return (
    <div className="flex min-w-0 flex-col gap-4 rounded-lg border border-border bg-surface p-6.5 text-sm sm:flex-row sm:gap-4.5">
      <span
        aria-hidden="true"
        className="flex size-13 shrink-0 items-center justify-center rounded-full bg-error-bg text-error"
      >
        <Icon className="size-6" />
      </span>
      <div className="grid min-w-0 flex-1 gap-3.5">
        <p className="text-muted sm:flex sm:min-h-13 sm:items-center">{scanSummary(scan)}</p>
        <Alert tone="error">
          <AlertDescription className="text-sm text-text">{reason}</AlertDescription>
        </Alert>
        {children}
        <div className="flex flex-wrap gap-2.5 pt-1">
          <Button asChild size="xl">
            <Link href="/analyses/new">New analysis</Link>
          </Button>
          <DeleteButton client={client} scan={scan} />
        </div>
      </div>
    </div>
  );
}

function Stopped({ client, scan }: { client: ApiClient; scan: Scan }) {
  const rejected = scan.status === "rejected";
  if (rejected && scan.refusal) return <Refused client={client} scan={scan} />;
  return (
    <div className="max-w-3xl">
      <PageHeader title={rejected ? "Scan not accepted" : "Analysis failed"} large />
      <StoppedCard
        client={client}
        scan={scan}
        reason={scan.error ?? "The scan could not be processed. Check the file and upload it again."}
      >
        <p className="text-muted">There is no result for this scan.</p>
        <TestModelNotice scan={scan} />
        {scan.facts ? <p className="text-text">{scan.disclaimer}</p> : null}
      </StoppedCard>
    </div>
  );
}

const ANNOUNCED: Record<Scan["status"], string> = {
  awaiting_files: "Waiting for the T2 file",
  choosing_series: "Choose the series to analyse",
  queued: "Waiting to be analysed",
  processing: "Analysing the scan",
  done: "Analysis finished",
  failed: "Analysis failed",
  rejected: "Scan not accepted",
};

/** What is happening now: the worker's step while it runs, otherwise the state. */
function stepText(scan: Scan): string {
  return (scan.status === "processing" && scan.progress) || ANNOUNCED[scan.status];
}

/** One scan from upload to result (DESIGN.md: viewer on the left, facts on the right). */
export function AnalysisResult({ id }: { id: string }) {
  const { client } = useSession();
  const [state, retry] = useScan(client, id);
  const [follow, setFollow] = useState(() => isReportWanted(id));
  const [reportProblem, setReportProblem] = useState<string | null>(null);
  const endReport = useCallback(
    (problem: string | null) => {
      forgetReport(id);
      setFollow(false);
      setReportProblem(problem);
      retry(); // the scan again, now with the state of its report
    },
    [id, retry],
  );
  // A scan that was not accepted, or is gone, gets no report.
  const status = state.state === "ready" ? state.value.status : state.state;
  useEffect(() => {
    if (status === "rejected" || status === "failed" || status === "missing") forgetReport(id);
  }, [status, id]);

  let content: ReactNode;
  if (state.state === "loading") {
    content = (
      <>
        <PageHeader title="Analysis" />
        <p className="text-13 text-muted">Loading the analysis</p>
      </>
    );
  } else if (state.state === "missing") {
    content = (
      <PageMessage title="Scan not found">
        <p className="text-sm text-muted">
          There is no scan at this address, or it belongs to another account. Check the address, or upload the
          scan again.
        </p>
        <NewAnalysisButton primary />
      </PageMessage>
    );
  } else if (state.state === "problem") {
    content = (
      <PageMessage title="Analysis result">
        <Alert tone="error" className="w-full">
          <AlertTitle>The analysis could not be loaded</AlertTitle>
          <AlertDescription className="text-text">{state.message}</AlertDescription>
        </Alert>
        <Button onClick={retry}>Try again</Button>
      </PageMessage>
    );
  } else if (state.value.status === "choosing_series") {
    content = (
      <SeriesPicker client={client} id={id} onChosen={retry}>
        <DeleteButton client={client} scan={state.value} />
      </SeriesPicker>
    );
  } else if (isRunning(state.value)) {
    content = <Waiting scan={state.value} problem={state.problem} follow={follow} />;
  } else if (state.value.status === "done" && follow) {
    content = <ReportPhase client={client} scan={state.value} onEnd={endReport} />;
  } else if (state.value.status === "done") {
    content = <Result client={client} scan={state.value} reportProblem={reportProblem} />;
  } else {
    content = <Stopped client={client} scan={state.value} />;
  }

  return (
    <>
      {/* Stays in the page while its content changes, so screen readers hear each step once. */}
      <p role="status" className="sr-only">
        {state.state === "ready" ? stepText(state.value) : ""}
      </p>
      {content}
    </>
  );
}
