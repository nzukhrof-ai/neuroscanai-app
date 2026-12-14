"use client";

import { useEffect, useState } from "react";

import { loadScorer, strengthOf, type Strength } from "@/lib/auth/password-strength";
import { cn } from "@/lib/utils";

/** Loads zxcvbn when the page opens and scores as the user types. Null until loaded. */
export function usePasswordStrength(password: string, email?: string): Strength | null {
  const [measure, setMeasure] = useState<((password: string, email?: string) => Strength) | null>(
    null,
  );
  useEffect(() => {
    let current = true;
    loadScorer().then(
      (score) => current && setMeasure(() => strengthOf(score)),
      () => undefined, // the server still checks; the meter is only advice
    );
    return () => {
      current = false;
    };
  }, []);
  return measure ? measure(password, email) : null;
}

const SEGMENTS = 4;

/**
 * Four bars and a line of text. The colour supports the text, never replaces it (DESIGN.md);
 * the text is announced politely to screen readers.
 */
export function PasswordMeter({ strength }: { strength: Strength | null }) {
  const filled = strength?.score == null ? 0 : Math.max(1, strength.score);
  const tone = !strength?.label
    ? "bg-border"
    : strength.acceptable
      ? "bg-verified"
      : strength.score == null
        ? "bg-border-strong"
        : "bg-error";
  return (
    <div className="grid gap-1.5">
      <div className="grid grid-cols-4 gap-1" aria-hidden="true">
        {Array.from({ length: SEGMENTS }, (_, index) => (
          <span key={index} className={cn("h-1 rounded-sm", index < filled ? tone : "bg-border")} />
        ))}
      </div>
      <p aria-live="polite" className="min-h-4 text-xs text-muted">
        {strength?.label || "At least 12 characters. A phrase of unrelated words works well."}
      </p>
    </div>
  );
}
