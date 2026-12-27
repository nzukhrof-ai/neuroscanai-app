"use client";

import { Layers, PanelLeft } from "lucide-react";
import Link from "next/link";
import { useId, useState, type ReactNode } from "react";

import type { ApiClient } from "@/lib/api/client";
import type { DashboardData, Scan } from "@/lib/api/scans";
import { percent, scanSummary, TUMOR_NAMES } from "@/lib/results/texts";
import type { DashboardState } from "@/lib/results/use-dashboard";
import { cn } from "@/lib/utils";

import { patientLine } from "./patient-text";
import { RealSlice, type ShownPlane } from "./real-slice";
import { BrainThumbnail, TurningBrain } from "@/components/illustration/turning-brain";

const CONTROL =
  "inline-flex h-11 items-center justify-center rounded-button bg-stage-control px-5.5 font-medium text-stage-text hover:bg-stage-control-hover";

/** Where the model's confidence lies between low and high. Never drawn without a number. */
function ConfidenceScale({ confidence, uncertain }: { confidence: number | null; uncertain: boolean }) {
  if (confidence === null) {
    return <p className="w-18.5 shrink-0 self-center text-center text-13 text-stage-muted">No confidence value for this result</p>;
  }
  return (
    <div
      role="meter"
      aria-label="Model confidence"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={confidence}
      aria-valuetext={`${confidence}%${uncertain ? ", uncertain" : ""}`}
      className="flex w-18.5 shrink-0 flex-col items-center justify-center gap-2 text-center text-13 text-stage-muted"
    >
      <span>High</span>
      <span className="confidence-scale relative h-50 w-2 rounded-sm">
        <span
          data-testid="confidence-mark"
          className="absolute -left-[5px] -mt-0.5 h-1 w-4.5 rounded-xs bg-stage-text"
          style={{ top: `${100 - confidence}%` }}
        />
      </span>
      <span>Low</span>
      <span className="font-medium text-stage-text">{confidence}%</span>
      <span>Model confidence</span>
    </div>
  );
}

function PictureButton({ label, pressed, onClick, children }: { label: string; pressed: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        "flex size-18 flex-col items-center justify-center gap-1 overflow-hidden rounded-xl border-2 bg-viewer text-xs text-white",
        pressed ? "border-stage-selected" : "border-stage-edge",
      )}
    >
      {children}
    </button>
  );
}

/** "Model confidence 75%, whole tumor 52.7 ml" */
function measuredLine(scan: Scan, confidence: number | null): string {
  const whole = scan.analyzer?.volumes?.whole_tumor_ml;
  const core = scan.facts?.volume_ml;
  const parts = [
    ...(confidence === null ? [] : [`model confidence ${confidence}%`]),
    ...(!scan.facts?.tumor_present
      ? []
      : typeof whole === "number"
        ? [`whole tumor ${whole.toFixed(1)} ml`]
        : typeof core === "number"
          ? [`tumor core ${core.toFixed(1)} ml`]
          : ["volume not reported"]),
  ];
  const line = parts.join(", ");
  return line && line[0]!.toUpperCase() + line.slice(1);
}

function Result({ latest, client, controls }: { latest: NonNullable<DashboardData["latest_3d"]>; client: ApiClient; controls: HTMLElement | null }) {
  const { scan } = latest;
  const [view, setView] = useState<"brain" | ShownPlane>("brain");
  // Set by the first click on a slice. After that the scan stays loaded, also behind the brain.
  const [plane, setPlane] = useState<ShownPlane | null>(null);
  const show = (next: ShownPlane) => {
    setPlane(next);
    setView(next);
  };

  const type = scan.facts?.tumor_type ?? null;
  const disagree = scan.checks_disagree ?? null;
  // Checks that disagree get no type and no confidence (D191).
  const confidence = disagree || typeof type?.confidence !== "number" ? null : percent(type.confidence);

  return (
    <>
      <div className="flex flex-1 flex-wrap items-stretch justify-center gap-3.5 sm:flex-nowrap">
        <div role="group" aria-label="Picture" className="flex w-full justify-center gap-3 sm:w-auto sm:flex-col">
          <PictureButton label="Show the brain illustration" pressed={view === "brain"} onClick={() => setView("brain")}>
            <BrainThumbnail />
          </PictureButton>
          {/* Icons, never a sample slice: it would look like this patient's. */}
          <PictureButton label="Show the axial slice of this scan" pressed={view === "axial"} onClick={() => show("axial")}>
            <Layers className="size-5" strokeWidth={1.75} aria-hidden="true" />
            Axial
          </PictureButton>
          <PictureButton label="Show the sagittal slice of this scan" pressed={view === "sagittal"} onClick={() => show("sagittal")}>
            <PanelLeft className="size-5" strokeWidth={1.75} aria-hidden="true" />
            Sagittal
          </PictureButton>
        </div>
        <div className="flex min-w-0 flex-1 flex-col items-center justify-center gap-2.5">
          {view === "brain" ? <TurningBrain controls={controls} /> : null}
          {plane ? (
            <div className={cn("grid w-full justify-items-center gap-3", view === "brain" && "hidden")}>
              <RealSlice client={client} scan={scan} plane={plane} />
            </div>
          ) : null}
        </div>
        <ConfidenceScale confidence={confidence} uncertain={type?.uncertain ?? false} />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="min-w-0 flex-1 basis-56">
          <p className="text-name font-semibold" data-testid="latest-result">
            {disagree ? disagree.headline : type ? TUMOR_NAMES[type.label] : "No result"}
          </p>
          {disagree ? <p className="text-stage-muted">{disagree.resembles}</p> : null}
          <p className="text-stage-muted">{measuredLine(scan, confidence)}</p>
          {scan.facts?.tumor_present === false ? <p className="text-stage-muted">The model can miss a tumor.</p> : null}
          {scan.uncertain ? <p className="font-medium text-stage-uncertain">{scan.uncertain}</p> : null}
          {scan.uncertain_reason ? <p className="text-13 text-stage-muted">{scan.uncertain_reason}</p> : null}
        </div>
        <Link href={`/analyses/${scan.id}`} className={CONTROL}>
          Open result
        </Link>
      </div>
    </>
  );
}

/** The newest finished 3D scan: an illustration, the model's confidence, the result, and its real slices on request. */
export function LatestScan({ dashboard, client }: { dashboard: DashboardState; client: ApiClient }) {
  const id = useId();
  const [controls, setControls] = useState<HTMLElement | null>(null);
  const latest = dashboard.state === "ready" ? dashboard.data.latest_3d : null;
  return (
    <section
      aria-labelledby={id}
      className="stage flex min-h-120 min-w-0 flex-col gap-3 rounded-lg border border-transparent p-5.5 text-sm text-stage-text [--focus:var(--stage-focus)]"
    >
      <div className="flex min-h-11 items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={id} className="text-title font-semibold">
            Latest 3D scan
          </h2>
          {latest ? (
            <p className="mt-0.5 wrap-anywhere text-stage-muted">
              {patientLine(latest.patient)}
              <br />
              {scanSummary(latest.scan)}
            </p>
          ) : null}
        </div>
        <div ref={setControls} />
      </div>
      {latest ? (
        <Result key={latest.scan.id} latest={latest} client={client} controls={controls} />
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 text-center">
          {dashboard.state === "loading" ? (
            <p role="status">Loading your latest 3D scan</p>
          ) : dashboard.state === "problem" ? (
            <>
              <p>Your latest 3D scan could not be loaded. {dashboard.problem}</p>
              <button type="button" onClick={dashboard.reload} className={CONTROL}>
                Try again
              </button>
            </>
          ) : (
            <>
              <p>No finished 3D scan yet.</p>
              <Link href="/analyses/new" className={CONTROL}>
                New analysis
              </Link>
            </>
          )}
        </div>
      )}
    </section>
  );
}
