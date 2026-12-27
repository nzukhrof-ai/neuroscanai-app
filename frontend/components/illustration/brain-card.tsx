"use client";

import { useState } from "react";

import { TurningBrain } from "./turning-brain";

/**
 * The turning brain in a card of its own, beside a running analysis (D233). Only decoration: its picture
 * is a background, so when it is slow or missing the card stays empty and the page around it is complete.
 */
export function BrainCard({ className = "" }: { className?: string }) {
  const [controls, setControls] = useState<HTMLElement | null>(null);
  return (
    <section
      aria-label="Brain illustration"
      className={`stage relative flex overflow-hidden min-w-0 flex-col items-center justify-center gap-3.5 rounded-lg border border-transparent p-7 text-sm text-stage-text [--focus:var(--stage-focus)] ${className}`}
    >
      <div ref={setControls} className="absolute top-4 right-4 z-10" />
      <TurningBrain controls={controls} className="max-w-72 lg:max-w-100" />
    </section>
  );
}
