"use client";

import { useEffect, useId, useMemo, useRef, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import type { Scan } from "@/lib/api/scans";
import { locationFacts, noOutlineText, noteFor2d } from "@/lib/results/texts";
import { useScan } from "@/lib/results/use-scan";
import { useScanImage, type ScanPicture } from "@/lib/results/use-scan-image";
import { imagePicture, slicePicture, type OutlinedPicture, type SlicePicture } from "@/lib/viewer/slice-picture";

const WELL = "relative grid min-h-56 content-center overflow-hidden rounded-xl bg-viewer";

function Problem({ text, onRetry }: { text: string; onRetry: () => void }) {
  return (
    <div className="grid justify-items-center gap-3 p-4 text-center text-13">
      <p role="status">{text}</p>
      <Button variant="soft" onClick={onRetry}>
        Try again
      </Button>
    </div>
  );
}

/** What the colours in this picture are. Only colours that are really in it are named. */
function legend(parts: OutlinedPicture["shown"], divided: boolean): string {
  if (!divided) return parts.core ? "Cyan line: measured tumor." : "";
  return [parts.core ? "Cyan line: tumor core." : "", parts.edema ? "Yellow line: edema." : ""].filter(Boolean).join(" ");
}

function Drawn({ picture, scan }: { picture: ScanPicture; scan: Scan }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const divided = picture.kind === "3d" && Boolean(scan.analyzer?.volumes);
  const drawn: OutlinedPicture & Partial<SlicePicture> = useMemo(
    () =>
      picture.kind === "3d"
        ? slicePicture(picture.volume, picture.mask, "axial", divided, false)
        : imagePicture(picture.image, picture.mask),
    [picture, divided],
  );
  const { width, height, pixelRatio, pixels, shown, index, count } = drawn;
  useEffect(() => {
    canvas.current?.getContext("2d")?.putImageData(new ImageData(pixels, width, height), 0, 0);
  }, [pixels, width, height]);

  const slice = index === undefined ? null : `Axial slice ${index + 1} of ${count}`;
  const outlined = shown.core || shown.edema;
  // Without a recorded orientation, and on a 2D image, no edge is marked (D74, D104).
  const sides = picture.kind === "3d" && scan.orientation_warning === null;
  return (
    <figure className="grid gap-3.5">
      <div className={WELL}>
        <canvas
          ref={canvas}
          width={width}
          height={height}
          role="img"
          aria-label={`Key image: ${slice ?? "the uploaded image"}${outlined ? ", with the tumor outline" : ""}`}
          className="mx-auto block"
          // As wide as the card, but never taller than 22.5rem.
          style={{
            width: `min(100%, ${(22.5 * width) / (height * pixelRatio)}rem)`,
            aspectRatio: `${width} / ${height * pixelRatio}`,
          }}
        />
        {sides ? (
          <>
            <span aria-hidden="true" className="absolute top-1/2 left-1.5 -translate-y-1/2 text-xs font-medium">
              R
            </span>
            <span aria-hidden="true" className="absolute top-1/2 right-1.5 -translate-y-1/2 text-xs font-medium">
              L
            </span>
          </>
        ) : null}
      </div>
      <figcaption className="text-13 text-muted">
        {[
          slice ? `${slice}.` : "",
          legend(shown, divided),
          scan.facts?.tumor_present === false ? "No tumor found, so there is no outline." : (noOutlineText(scan.facts) ?? ""),
        ]
          .filter(Boolean)
          .join(" ")}
      </figcaption>
    </figure>
  );
}

function Picture({ client, scan }: { client: ApiClient; scan: Scan }) {
  const [state, retry] = useScanImage(client, scan);
  if (state.state === "loading") {
    return (
      <div className={WELL}>
        <p role="status" className="p-4 text-center text-13 text-muted">
          Loading the image
        </p>
      </div>
    );
  }
  if (state.state === "failed") {
    return (
      <div className={WELL}>
        <Problem text={`The image could not be shown. ${state.message}`} onRetry={retry} />
      </div>
    );
  }
  return (
    <>
      <Drawn picture={state.picture} scan={scan} />
      {state.maskProblem ? (
        <Problem text={`The tumor outline is missing from this image. ${state.maskProblem}`} onRetry={retry} />
      ) : null}
    </>
  );
}

/**
 * The slice where the outline is largest, or the 2D image, with the measured values (D234). It is asked for
 * after the report is on the page, and nothing on the page waits for it. No region is coloured: that would
 * need the report trail, which has its own evidence slices.
 */
export function KeyImage({ client, id }: { client: ApiClient; id: string }) {
  const [state, retry] = useScan(client, id);
  const title = useId();
  const scan = state.state === "ready" ? state.value : null;
  let content: ReactNode;
  if (scan) {
    content = <Picture client={client} scan={scan} />;
  } else {
    content = (
      <div className={WELL}>
        {state.state === "problem" || state.state === "missing" ? (
          <Problem
            text={`The image could not be shown.${state.state === "problem" ? ` ${state.message}` : ""}`}
            onRetry={retry}
          />
        ) : (
          <p role="status" className="p-4 text-center text-13 text-muted">
            Loading the image
          </p>
        )}
      </div>
    );
  }
  const facts = scan?.facts
    ? locationFacts(scan.facts, scan.analyzer?.volumes ?? null, scan.analyzer?.outline_area_percent ?? null)
    : [];
  const note = scan?.facts ? noteFor2d(scan.facts, Boolean(scan.checks_disagree)) : null;
  return (
    <section
      aria-labelledby={title}
      data-theme="dark"
      className="grid min-w-0 content-start gap-3.5 rounded-lg border border-transparent bg-surface p-5.5 text-text"
    >
      <h2 id={title} className="text-title font-semibold">
        Key image
      </h2>
      {content}
      {facts.length > 0 ? (
        <dl className="text-sm">
          {facts.map(({ term, value }) => (
            <div key={term} className="flex min-h-11 items-center justify-between gap-4 border-t border-border py-2">
              <dt className="text-muted">{term}</dt>
              <dd className="text-right font-medium">{value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {note ? <p className="text-13 text-muted">{note}</p> : null}
    </section>
  );
}
