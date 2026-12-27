import { Check, Circle, Loader2, Minus, X } from "lucide-react";

import { SectionCard } from "@/components/analysis/section-card";
import type { StepState, TrailStep } from "@/lib/results/trail-steps";
import { cn } from "@/lib/utils";

const WORDS: Record<StepState, string> = {
  waiting: "Waiting",
  running: "Running",
  done: "Done",
  skipped: "Skipped",
  stopped: "Stopped",
};
const ICONS = { waiting: Circle, running: Loader2, done: Check, skipped: Minus, stopped: X };

/** The steps so far on the Report trail page, each with its number. */
export function LiveSteps({ steps }: { steps: TrailStep[] }) {
  return steps.length === 0 ? null : <StepsCard steps={steps} announce numbered />;
}

/**
 * The steps in a card with a title: beside the brain on the page of a running analysis (D233), and on the
 * Report trail page (D234). Every state is a word too, never only a colour or an icon. Without `announce` the
 * page around it tells screen readers what runs now.
 */
export function StepsCard({ steps, announce, numbered = false }: {
  steps: TrailStep[];
  announce: boolean;
  /** The number stays before the name, also when the step is done: the trail's cards have the same six. */
  numbered?: boolean;
}) {
  const running = steps.find((step) => step.state === "running");
  return (
    <SectionCard title="Steps" className="flex-1">
      {announce ? (
        <p role="status" className="sr-only">
          {running ? `Now: ${running.name}` : ""}
        </p>
      ) : null}
      <ol aria-label="Steps" className="-mx-4 mt-2.5 text-sm">
        {steps.map(({ name, state, note }, index) => {
          const Icon = ICONS[state];
          const quiet = state === "waiting" || state === "skipped";
          return (
            <li
              key={name}
              className={cn("flex min-h-13 items-center gap-3.5 rounded-md px-4 py-2", state === "running" && "bg-surface-muted")}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "flex size-6.5 shrink-0 items-center justify-center rounded-full text-13 font-semibold",
                  state === "running" && "text-accent",
                  state === "done" && "bg-step-done text-verified",
                  state === "stopped" && "bg-error-bg text-error",
                  quiet && "bg-step-idle text-muted",
                )}
              >
                {state === "waiting" && !numbered ? (
                  index + 1
                ) : (
                  <Icon className={state === "running" ? "size-5.5 motion-safe:animate-spin" : "size-3.5"} />
                )}
              </span>
              <span className={cn("flex-1", quiet ? "text-muted" : "text-text", state === "running" && "font-semibold")}>
                {numbered ? `${index + 1}. ` : ""}
                {name}
              </span>
              <span
                className={cn(
                  "text-right",
                  state === "done" ? "text-verified" : state === "stopped" ? "text-error" : "text-muted",
                )}
              >
                {WORDS[state]}
                {note ? `: ${note}` : ""}
              </span>
            </li>
          );
        })}
      </ol>
    </SectionCard>
  );
}
