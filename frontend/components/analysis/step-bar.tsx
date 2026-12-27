import { Check } from "lucide-react";

import { cn } from "@/lib/utils";

const STEPS = ["Scan type", "Upload", "Patient details", "Analyse"] as const;
export type AnalysisStep = (typeof STEPS)[number];

/** Where a new analysis is, from the scan type to the running analysis. Steps before `current` are done. */
export function StepBar({ current }: { current: AnalysisStep }) {
  const now = STEPS.indexOf(current);
  return (
    <ol aria-label="Steps of a new analysis" className="flex flex-wrap items-center gap-x-3 gap-y-3 text-sm sm:gap-x-9">
      {STEPS.map((name, index) => {
        const done = index < now;
        return (
          <li
            key={name}
            aria-current={index === now ? "step" : undefined}
            className="flex items-center gap-2.5"
          >
            <span
              aria-hidden="true"
              className={cn(
                "flex size-8 shrink-0 items-center justify-center rounded-full font-semibold",
                index === now
                  ? "bg-accent text-on-accent"
                  : done
                    ? "bg-step-done text-verified"
                    : "bg-step-idle text-muted",
              )}
            >
              {done ? <Check className="size-4" /> : index + 1}
            </span>
            {/* On a phone only the current step has room for its name; screen readers get all of them. */}
            <span className={cn(index === now ? "font-semibold text-text" : "text-muted max-sm:sr-only")}>{name}</span>
            {done ? <span className="sr-only">, done</span> : null}
          </li>
        );
      })}
    </ol>
  );
}
