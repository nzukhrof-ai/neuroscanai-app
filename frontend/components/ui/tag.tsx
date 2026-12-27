import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

const TONES = {
  red: "border-error-border bg-error-bg text-error",
  blue: "border-info-border bg-info-bg text-info",
  grey: "border-unverifiable-border bg-unverifiable-bg text-unverifiable",
  purple: "border-pituitary-border bg-pituitary-bg text-pituitary",
  green: "border-verified-border bg-verified-bg text-verified",
  amber: "border-uncertain-border bg-uncertain-bg text-uncertain",
} as const;
export type TagTone = keyof typeof TONES;

/** A short word in a coloured box, in tables. The colour repeats what the word says. */
export function Tag({ tone, children }: { tone: TagTone; children: ReactNode }) {
  return (
    <span className={cn("inline-block rounded-tag border px-2 py-px text-xs font-medium", TONES[tone])}>{children}</span>
  );
}
