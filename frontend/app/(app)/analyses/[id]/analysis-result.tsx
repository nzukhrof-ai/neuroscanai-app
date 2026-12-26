"use client";

import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { DeleteScanDialog } from "@/components/scans/delete-scan-dialog";
import { PageMessage } from "@/components/page-message";
import { TestBanner } from "@/components/test-banner";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ImageViewer } from "@/components/viewer/image-viewer";
import { ModelViewer, type ModelLegend } from "@/components/viewer/model-viewer";
import { SliceViewer } from "@/components/viewer/slice-viewer";
import { ViewerMessage } from "@/components/viewer/viewer-frame";
import type { ApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { scansApi, type Scan } from "@/lib/api/scans";
import { classificationLine, elapsedText, noOutlineText, scanSummary, whenText } from "@/lib/results/texts";
import { isRunning, useScan } from "@/lib/results/use-scan";
import { imageProblem, useScanImage } from "@/lib/results/use-scan-image";
import { useWriteReport } from "@/lib/results/use-write-report";
import { useSession } from "@/lib/session/session-provider";
import { readMesh } from "@/lib/viewer/mesh";
import { readSecondVolume, type GreyVolume } from "@/lib/viewer/volume-3d";

import { FactsPanel } from "./facts-panel";
import { SeriesPicker } from "./series-picker";

const SLOW_AFTER_MS = 2 * 60 * 1000;
/** A 3D study normally takes minutes, so it is called slow later. */
const SLOW_STUDY_AFTER_MS = 20 * 60 * 1000;

function NewAnalysisButton({ primary = false }: { primary?: boolean }) {
  return (
    <Button asChild variant={primary ? "primary" : "secondary"}>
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
      <Button variant="danger" onClick={() => setAsking(true)}>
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
 * "Write report" until there is one, then the way to it. A report is asked for by hand, never made
 * by itself after an analysis (owner's answer 2, M6).
 */
function ReportButton({ client, scan }: { client: ApiClient; scan: Scan }) {
  const router = useRouter();
  const page = `/analyses/${scan.id}/report`;
  const { busy, problem, write } = useWriteReport(client, scan.id, () => router.push(page));
  if (scan.report !== null) {
    return (
      <Button asChild>
        <Link href={page}>Open report</Link>
      </Button>
    );
  }
  return (
    <>
      <Button onClick={write} loading={busy}>
        Write report
      </Button>
      {problem ? (
        <Alert tone="error" className="order-last w-full">
          <AlertDescription className="text-text">The report was not started. {problem}</AlertDescription>
        </Alert>
      ) : null}
    </>
  );
}

function Waiting({ scan, problem }: { scan: Scan; problem: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const elapsed = now - Date.parse(scan.created_at); // from the server, so a reload does not restart it
  const queued = scan.status === "queued";
  const waitingForT2 = scan.status === "awaiting_files";
  const slow = elapsed > (scan.study ? SLOW_STUDY_AFTER_MS : SLOW_AFTER_MS);

  return (
    <PageMessage title={waitingForT2 ? "3D study waiting for its T2" : "Analysis in progress"}>
      <div className="grid w-full gap-2 rounded-md border border-border bg-surface p-4">
        <div className="flex items-center gap-2">
          <Loader2 className="size-4 shrink-0 text-muted motion-safe:animate-spin" aria-hidden="true" />
          <p className="text-sm font-medium text-text">
            {stepText(scan)}
          </p>
          {/* A timer is not read out every second; each step is announced by the page. */}
          <p role="timer" className="ml-auto text-13 text-muted">
            Elapsed time {elapsedText(elapsed)}
          </p>
        </div>
        {waitingForT2 ? (
          <p className="text-13 text-text">
            The T1C has arrived, the T2 has not. Without the T2 the study is deleted{" "}
            {scan.study?.wait_minutes ?? 30} minutes after the T1C was uploaded. To try again, start a new
            analysis with both files.
          </p>
        ) : (
          <p className="text-13 text-muted">
            {scan.study ? "A 3D study usually takes several minutes. " : ""}The result appears here by itself. You can also leave and open it from History later.
          </p>
        )}
        {slow && !waitingForT2 ? (
          <p className="text-13 text-text">
            {queued
              ? "This is taking longer than usual. A scan that has waited for an hour is deleted and must be uploaded again."
              : "This is taking longer than usual. Large scans need more time."}
          </p>
        ) : null}
      </div>
      {problem ? (
        <Alert tone="warning" className="w-full">
          <AlertDescription className="text-text">{problem} This page keeps checking.</AlertDescription>
        </Alert>
      ) : null}
    </PageMessage>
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
        <Alert tone="error" className="flex flex-wrap items-center justify-between gap-3">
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
  const content = "grid min-w-0 gap-4 data-[state=inactive]:hidden";
  return (
    <Tabs defaultValue="slices" onValueChange={(tab) => tab === "model" && setOpened(true)}>
      <TabsList aria-label="Views">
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
    </Tabs>
  );
}

function Result({ client, scan }: { client: ApiClient; scan: Scan }) {
  const noOutline = noOutlineText(scan.facts);
  return (
    <div className="grid gap-4">
      <TestBanner text={scan.test_banner} />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text">Analysis result</h1>
          <p className="mt-1 text-13 text-muted">{scanSummary(scan)}</p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          <DeleteButton client={client} scan={scan} />
          <NewAnalysisButton />
          <ReportButton client={client} scan={scan} />
        </div>
      </div>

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

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="grid min-w-0 gap-4">
          <Views client={client} scan={scan} />
          {noOutline ? (
            <p className="text-13 text-text" data-testid="no-outline">
              {noOutline}
            </p>
          ) : null}
        </div>
        <div className="grid gap-4">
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
      <TestBanner text={scan.test_banner} />
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text">Scan not accepted</h1>
          <p className="mt-1 text-13 text-muted">{scanSummary(scan)}</p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          <DeleteButton client={client} scan={scan} />
          <NewAnalysisButton primary />
        </div>
      </div>
      <Alert tone="error">
        <AlertDescription className="text-text">{scan.error}</AlertDescription>
      </Alert>
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="grid min-w-0 gap-4">
          <Viewer client={client} scan={scan} />
        </div>
        <div className="grid gap-3 text-13">
          {scan.refusal === "not_brain_mri" ? (
            <p className="text-muted">
              About 1 in 125 real brain MRIs is not confirmed. If this is a brain MRI, a specialist should review the
              image.
            </p>
          ) : null}
          <p className="text-muted">There is no result for this scan.</p>
          <TestModelNotice scan={scan} />
          <p className="text-text">{scan.disclaimer}</p>
        </div>
      </div>
    </div>
  );
}

function Stopped({ client, scan }: { client: ApiClient; scan: Scan }) {
  const rejected = scan.status === "rejected";
  if (rejected && scan.refusal) return <Refused client={client} scan={scan} />;
  return (
    <PageMessage title={rejected ? "Scan not accepted" : "Analysis failed"}>
      <p className="-mt-3 text-13 text-muted">{scanSummary(scan)}</p>
      <Alert tone="error" className="w-full">
        <AlertDescription className="text-text">
          {scan.error ?? "The scan could not be processed. Check the file and upload it again."}
        </AlertDescription>
      </Alert>
      <p className="text-13 text-muted">There is no result for this scan.</p>
      <TestModelNotice scan={scan} />
      {scan.facts ? <p className="text-13 text-text">{scan.disclaimer}</p> : null}
      <div className="flex flex-wrap gap-2">
        <NewAnalysisButton primary />
        <DeleteButton client={client} scan={scan} />
      </div>
    </PageMessage>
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

  let content: ReactNode;
  if (state.state === "loading") {
    content = <p className="text-13 text-muted">Loading the analysis</p>;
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
    content = <Waiting scan={state.value} problem={state.problem} />;
  } else if (state.value.status === "done") {
    content = <Result client={client} scan={state.value} />;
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
