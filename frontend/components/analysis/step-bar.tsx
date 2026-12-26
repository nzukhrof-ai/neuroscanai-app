import { Check } from "lucide-react";

import { cn } from "@/lib/utils";

const STEPS = ["Scan type", "Upload", "Patient details", "Analyse"] as const;
export type AnalysisStep = (typeof STEPS)[number];

/** Where a new analysis is, from the scan type to the running analysis. Steps before `current` are done. */
export function StepBar({ current }: { current: AnalysisStep }) {
  const now = STEPS.indexOf(current);
  return (
    <ol aria-label="Steps of a new analysis" className="flex items-center gap-2 text-13">
      {STEPS.map((name, index) => {
        const done = index < now;
        return (
          <li
            key={name}
            aria-current={index === now ? "step" : undefined}
            className={cn("flex items-center gap-2", index > 0 && "flex-1 sm:flex-initial")}
          >
            {index > 0 ? <span aria-hidden="true" className="h-px flex-1 bg-border-strong sm:w-8 sm:flex-none" /> : null}
            <span
              aria-hidden="true"
              className={cn(
                "flex size-6 shrink-0 items-center justify-center rounded-full border text-xs font-medium",
                index === now
                  ? "border-accent bg-accent text-on-accent"
                  : done
                    ? "border-info-border bg-info-bg text-info"
                    : "border-border-strong bg-surface text-muted",
              )}
            >
              {done ? <Check className="size-3.5" /> : index + 1}
            </span>
            {/* On a phone only the current step has room for its name; screen readers get all of them. */}
            <span className={cn(index === now ? "font-medium text-text" : "text-muted max-sm:sr-only")}>{name}</span>
            {done ? <span className="sr-only">, done</span> : null}
          </li>
        );
      })}
    </ol>
  );
}
