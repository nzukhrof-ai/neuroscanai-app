import { Check, Circle, Loader2, Minus, X } from "lucide-react";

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

/** The steps so far. Every state is a word too, never only a colour or an icon. */
export function LiveSteps({ steps }: { steps: TrailStep[] }) {
  if (steps.length === 0) return null;
  const running = steps.find((step) => step.state === "running");
  return (
    <>
      <p role="status" className="sr-only">
        {running ? `Now: ${running.name}` : ""}
      </p>
      <ol aria-label="Steps" className="rounded-md border border-border bg-surface">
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
                  state === "running" ? "text-accent motion-safe:animate-spin" : "text-muted",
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
