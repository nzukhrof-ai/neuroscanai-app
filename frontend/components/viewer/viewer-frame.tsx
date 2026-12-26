import type { ReactNode } from "react";

import { cn } from "@/lib/utils";

/**
 * The box around every viewer state. Always dark, whatever the page's theme (DESIGN.md):
 * data-theme gives everything inside the dark colours, controls included.
 */
export function ViewerFrame({ children }: { children: ReactNode }) {
  return (
    <section
      aria-label="Image viewer"
      data-theme="dark"
      className="overflow-hidden rounded-lg border border-border bg-viewer text-text"
    >
      {children}
    </section>
  );
}

/** Tall enough to read an image, short enough to leave the controls on the screen. */
export const VIEWPORT_HEIGHT = "h-[clamp(18rem,calc(100dvh-25rem),56rem)]";

/** The slice viewer has two more rows of controls. */
export const STACK_VIEWPORT_HEIGHT = "h-[clamp(18rem,calc(100dvh-31.5rem),56rem)]";

/** A viewer without an image: loading, failed, or nothing to show yet. */
export function ViewerMessage({ children }: { children: ReactNode }) {
  return (
    <ViewerFrame>
      <div className={cn("grid content-center justify-items-center gap-3 p-6 text-center text-13", VIEWPORT_HEIGHT)}>
        {children}
      </div>
    </ViewerFrame>
  );
}
