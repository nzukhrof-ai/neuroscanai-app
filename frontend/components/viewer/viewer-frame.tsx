"use client";

import { createContext, useContext, useRef, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { useViewerHeight } from "./use-viewer-height";

const InFrame = createContext(false);

/**
 * The box around every viewer state. Always dark, whatever the page's theme (DESIGN.md):
 * data-theme gives everything inside the dark colours, controls included; on a light page they are
 * dark blue (D234). Its height follows the window (D236), except on a phone; in a low window its
 * buttons are smaller. A viewer inside another frame draws no second one: the slices and the 3D view
 * share the frame with their tabs.
 */
export function ViewerFrame({ children }: { children: ReactNode }) {
  const frame = useRef<HTMLElement>(null);
  const height = useViewerHeight(frame);
  const className = "flex min-w-0 flex-col gap-3.5 short:gap-2.5";
  if (useContext(InFrame)) return <div className={cn(className, "min-h-0 flex-1")}>{children}</div>;
  return (
    <InFrame.Provider value={true}>
      <section
        ref={frame}
        style={height}
        aria-label="Image viewer"
        data-theme="dark"
        className={cn(
          className,
          "relative rounded-lg border border-transparent bg-surface p-3.5 text-text sm:p-5.5 short:sm:p-3.5",
          "sm:h-(--viewer-height) sm:min-h-min short:[&_button:not([role=checkbox])]:h-9",
        )}
      >
        {children}
      </section>
    </InFrame.Provider>
  );
}

/** With tabs in the frame, the first row of controls stands beside them on a wide screen. */
export const useBesideTabs = () => useContext(InFrame);

/** The picture itself: what the controls leave of the frame, and never too small to read. */
export const VIEWPORT = "relative flex min-h-80 flex-1 overflow-hidden rounded-xl bg-viewer sm:min-h-50";

/** A viewer without an image: loading, failed, or nothing to show yet. */
export function ViewerMessage({ children }: { children: ReactNode }) {
  return (
    <ViewerFrame>
      <div className="grid min-h-80 flex-1 content-center justify-items-center gap-3 p-6 text-center text-13 sm:min-h-50">
        {children}
      </div>
    </ViewerFrame>
  );
}
