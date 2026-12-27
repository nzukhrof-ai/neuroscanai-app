import { useId } from "react";

import type { ChecksDisagree, FactsCard } from "@/lib/api/scans";
import { locationFacts, percent, TUMOR_NAMES } from "@/lib/results/texts";
import { cn } from "@/lib/utils";

/** The facts card, with the disclaimer inside it: nobody sees the result without it. */
export function FactsPanel({
  facts,
  disclaimer,
  orientationWarning,
  volumes = null,
  classification = null,
  outlineArea = null,
  disagree = null,
}: {
  facts: FactsCard;
  disclaimer: string;
  /** Why the location of a 3D scan cannot be verified, or null when it can. */
  orientationWarning: string | null;
  /** The real 3D models' volumes: the whole tumor is shown beside the tumor core (D178). */
  volumes?: { tumor_core_ml: number; whole_tumor_ml: number } | null;
  /** The most likely type and the runner-up in words (D175). */
  classification?: string | null;
  /** The real 2D models: how much of the image is outlined, in percent (D186). */
  outlineArea?: number | null;
  /** The two checks disagree: this is the headline, and no confidence is shown (D191). */
  disagree?: ChecksDisagree | null;
}) {
  const id = useId();
  const type = facts.tumor_type;
  if (!type) return null;
  const confidence = type.confidence === null ? null : percent(type.confidence);
  const location = locationFacts(facts, volumes, outlineArea);

  return (
    <section aria-labelledby={id} className="min-w-0 rounded-lg border border-border bg-surface p-5.5 text-sm">
      <div className="grid gap-3.5">
        <div>
          <div className="flex flex-wrap items-baseline justify-between gap-x-3">
            <h2 id={id} className="text-muted">
              Result
            </h2>
            {/* The line below says it when there is one. */}
            {type.uncertain && (disagree || !classification) ? <p className="font-medium text-uncertain">Uncertain</p> : null}
          </div>
          {/* A sentence as the headline is set smaller than a type. */}
          <p
            className={cn("mt-0.5 font-semibold text-text", disagree ? "text-xl" : "text-result")}
            data-testid="tumor-type"
          >
            {disagree ? disagree.headline : TUMOR_NAMES[type.label]}
          </p>
        </div>
        {disagree ? (
          <p className="text-text" data-testid="resembles">
            {disagree.resembles}
          </p>
        ) : confidence === null ? (
          <p className="text-text">There is no type and no confidence for this result.</p>
        ) : (
        <div className="grid gap-2">
          <div className="flex justify-between">
            <span className="text-muted">Model confidence</span>
            <span className="font-semibold text-text">{confidence}%</span>
          </div>
          <div
            role="meter"
            aria-label="Model confidence"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={confidence}
            aria-valuetext={`${confidence}%${type.uncertain ? ", uncertain" : ""}`}
            className="ticks relative h-4 overflow-hidden text-tick-off"
          >
            <div
              // Blue for every type, also without a tumor: orange looks like "uncertain", green like "all clear" (D234).
              className={cn("ticks h-4", type.uncertain ? "text-tick-uncertain" : "text-tick-active")}
              style={{ width: `${confidence}%` }}
            />
          </div>
        </div>
        )}
        {classification && !disagree ? (
          <p className="text-text" data-testid="classification">
            {classification}
          </p>
        ) : null}
        {facts.tumor_present ? null : (
          <p className="text-text">
            The model found no tumor in this scan, so there is no outline, location or volume. It can miss one.
          </p>
        )}
        <p className="rounded-md bg-surface-muted px-4 py-3 font-medium text-text">{disclaimer}</p>
      </div>

      {location.length > 0 ? (
        <div className="mt-5">
          {/* Not "verified": that is the word of the report check. These are measurements. */}
          <h3 className="mb-2.5 font-semibold text-text">Measured from the outline</h3>
          <dl>
            {location.map(({ term, value }) => (
              <div
                key={term}
                className="flex min-h-11 items-center justify-between gap-4 border-t border-border py-2"
              >
                <dt className="text-muted">{term}</dt>
                <dd className="text-right font-medium text-text">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}
      {facts.tumor_present && facts.input_type === "2d_image" ? (
        <p className="border-t border-border pt-3 text-13 text-muted">
          Location and volume need a 3D scan. A single 2D image cannot confirm them.
        </p>
      ) : facts.tumor_present && orientationWarning ? (
        <p className="border-t border-border pt-3 text-13 text-muted">{orientationWarning}</p>
      ) : null}
    </section>
  );
}
