import { Panel } from "@/components/ui/panel";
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
  const type = facts.tumor_type;
  if (!type) return null;
  const confidence = type.confidence === null ? null : percent(type.confidence);
  const location = locationFacts(facts, volumes, outlineArea);

  return (
    <Panel title="Result">
      <div className="grid gap-3 p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          <p className="text-xl font-medium text-text" data-testid="tumor-type">
            {disagree ? disagree.headline : TUMOR_NAMES[type.label]}
          </p>
          {/* The line below says it when there is one. */}
          {type.uncertain && (disagree || !classification) ? <p className="text-13 font-medium text-uncertain">Uncertain</p> : null}
        </div>
        {disagree ? (
          <p className="text-13 text-text" data-testid="resembles">
            {disagree.resembles}
          </p>
        ) : confidence === null ? (
          <p className="text-13 text-text">There is no type and no confidence for this result.</p>
        ) : (
        <div className="grid gap-1.5">
          <div className="flex justify-between text-13">
            <span className="text-muted">Model confidence</span>
            <span className="font-medium text-text">{confidence}%</span>
          </div>
          <div
            role="meter"
            aria-label="Model confidence"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={confidence}
            aria-valuetext={`${confidence}%${type.uncertain ? ", uncertain" : ""}`}
            className="h-1.5 overflow-hidden rounded-sm bg-border"
          >
            <div
              className={cn("h-full", type.uncertain ? "bg-uncertain" : "bg-accent")}
              style={{ width: `${confidence}%` }}
            />
          </div>
        </div>
        )}
        {classification && !disagree ? (
          <p className="text-13 text-text" data-testid="classification">
            {classification}
          </p>
        ) : null}
        {facts.tumor_present ? null : (
          <p className="text-13 text-muted">
            The model found no tumor in this scan, so there is no outline, location or volume. It can miss one.
          </p>
        )}
      </div>

      <p className="border-t border-border bg-surface-muted px-4 py-3 text-13 font-medium text-text">{disclaimer}</p>

      {location.length > 0 ? (
        <div className="border-t border-border">
          {/* Not "verified": that is the word of the report check. These are measurements. */}
          <h3 className="px-4 pt-3 text-13 font-medium text-text">Measured from the outline</h3>
          <dl>
            {location.map(({ term, value }) => (
              <div
                key={term}
                className="flex min-h-10 items-center justify-between gap-4 border-b border-border px-4 py-2 text-13 last:border-b-0"
              >
                <dt className="text-muted">{term}</dt>
                <dd className="text-right text-text">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : null}
      {facts.tumor_present && facts.input_type === "2d_image" ? (
        <p className="border-t border-border px-4 py-3 text-13 text-muted">
          Location and volume need a 3D scan. A single 2D image cannot confirm them.
        </p>
      ) : facts.tumor_present && orientationWarning ? (
        <p className="border-t border-border px-4 py-3 text-13 text-muted">{orientationWarning}</p>
      ) : null}
    </Panel>
  );
}
