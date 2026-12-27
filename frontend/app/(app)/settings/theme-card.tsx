"use client";

import { SectionCard } from "@/components/analysis/section-card";
import { SEGMENT_GROUP, SEGMENT_ITEM } from "@/components/ui/segment";
import { THEME_LABELS, useThemeChoice } from "@/lib/theme-choice";
import { THEMES } from "@/lib/theme";

/** The same choice as in the account menu (D235). */
export function ThemeCard({ className }: { className?: string }) {
  const { theme, choose } = useThemeChoice();
  return (
    <SectionCard title="Theme" className={className}>
      <p className="mt-3.5 text-sm text-muted">Used on this device.</p>
      <div role="group" aria-label="Theme" className={`${SEGMENT_GROUP} mt-3.5`}>
        {THEMES.map((value) => (
          <button key={value} type="button" aria-pressed={theme === value} className={SEGMENT_ITEM} onClick={() => choose(value)}>
            {THEME_LABELS[value]}
          </button>
        ))}
      </div>
    </SectionCard>
  );
}
