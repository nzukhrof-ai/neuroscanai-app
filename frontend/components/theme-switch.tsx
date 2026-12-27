"use client";

import { SEGMENT_GROUP, SEGMENT_ITEM } from "@/components/ui/segment";
import { THEMES } from "@/lib/theme";
import { THEME_LABELS, useThemeChoice } from "@/lib/theme-choice";
import { cn } from "@/lib/utils";

/** System, Light or Dark as three buttons: on the Settings page, and small at the top of the pages before sign-in (D235). */
export function ThemeSwitch({ small = false, className }: { small?: boolean; className?: string }) {
  const { theme, choose } = useThemeChoice();
  return (
    <div role="group" aria-label="Theme" className={cn(SEGMENT_GROUP, small && "shrink-0 flex-nowrap border border-nav-border bg-nav p-0.5", className)}>
      {THEMES.map((value) => (
        <button
          key={value}
          type="button"
          aria-pressed={theme === value}
          className={cn(SEGMENT_ITEM, small && "h-8 px-2 text-13 sm:px-3")}
          onClick={() => choose(value)}
        >
          {THEME_LABELS[value]}
        </button>
      ))}
    </div>
  );
}
