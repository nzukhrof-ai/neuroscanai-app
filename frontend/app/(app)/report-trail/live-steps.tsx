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

/**
 * The steps so far. Every state is a word too, never only a colour or an icon. Without `announce` the
 * page around it tells screen readers what runs now.
 */
export function LiveSteps({ steps, announce = true }: { steps: TrailStep[]; announce?: boolean }) {
  if (steps.length === 0) return null;
  const running = steps.find((step) => step.state === "running");
  return (
    <>
      {announce ? (
        <p role="status" className="sr-only">
          {running ? `Now: ${running.name}` : ""}
        </p>
      ) : null}
      <ol aria-label="Steps" className="rounded-lg border border-border bg-surface">
        {steps.map(({ name, state, note }, index) => {
          const Icon = ICONS[state];
          const quiet = state === "waiting" || state === "skipped";
          return (
            <li key={name} className="flex min-h-10 items-center gap-3 border-b border-border px-4 py-2 last:border-b-0">
              <Icon
                aria-hidden="true"
                strokeWidth={1.75}
                className={cn(
                  "size-4 shrink-0",
                  state === "running" ? "text-info motion-safe:animate-spin" : "text-muted",
                  state === "done" && "text-verified",
                  state === "stopped" && "text-error",
                )}
              />
              <span className={cn("flex-1 text-sm", quiet ? "text-muted" : "text-text", state === "running" && "font-medium")}>
                {index + 1}. {name}
              </span>
              <span className={cn("text-right text-13", state === "stopped" ? "text-error" : "text-muted")}>
                {WORDS[state]}
                {note ? `: ${note}` : ""}
              </span>
            </li>
          );
        })}
      </ol>
    </>
  );
}

/** The same steps in a card with a title, beside the brain on the page of a running analysis (D233). */
export function StepsCard({ steps, announce }: { steps: TrailStep[]; announce: boolean }) {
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
                {state === "waiting" ? (
                  index + 1
                ) : (
                  <Icon className={state === "running" ? "size-5.5 motion-safe:animate-spin" : "size-3.5"} />
                )}
              </span>
              <span className={cn("flex-1", quiet ? "text-muted" : "text-text", state === "running" && "font-semibold")}>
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
