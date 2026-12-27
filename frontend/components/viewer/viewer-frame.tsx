"use client";

import { createContext, useContext, type ReactNode } from "react";

import { cn } from "@/lib/utils";

const InFrame = createContext(false);

/**
 * The box around every viewer state. Always dark, whatever the page's theme (DESIGN.md):
 * data-theme gives everything inside the dark colours, controls included; on a light page they are
 * dark blue (D234). It fills the height it gets. A viewer inside another frame draws no second one:
 * the slices and the 3D view share the frame with their tabs.
 */
export function ViewerFrame({ children }: { children: ReactNode }) {
  const className = "flex min-w-0 flex-1 flex-col gap-3.5";
  if (useContext(InFrame)) return <div className={className}>{children}</div>;
  return (
    <InFrame.Provider value={true}>
      <section
        aria-label="Image viewer"
        data-theme="dark"
        className={cn(className, "relative rounded-lg border border-transparent bg-surface p-3.5 text-text sm:p-5.5")}
      >
        {children}
      </section>
    </InFrame.Provider>
  );
}

/** With tabs in the frame, the first row of controls stands beside them on a wide screen. */
export const useBesideTabs = () => useContext(InFrame);

/** The picture itself: at least this tall, and taller when the column beside the viewer is. */
export const VIEWPORT = "relative flex min-h-80 flex-1 overflow-hidden rounded-xl bg-viewer sm:min-h-125";

/** A viewer without an image: loading, failed, or nothing to show yet. */
export function ViewerMessage({ children }: { children: ReactNode }) {
  return (
    <ViewerFrame>
      <div className="grid min-h-80 flex-1 content-center justify-items-center gap-3 p-6 text-center text-13 sm:min-h-125">
        {children}
      </div>
    </ViewerFrame>
  );
}
