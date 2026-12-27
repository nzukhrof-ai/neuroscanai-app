import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { Progress } from "@/components/ui/progress";
import { formatBytes } from "@/lib/upload/formats";
import { cn } from "@/lib/utils";

/**
 * The bar pinned to the bottom of the page: what is chosen, how the upload goes, and the button
 * that sends it (`children`). It is shown in `place`, after everything else on the page. Its own
 * ground has the page's colour, so nothing shows through beside and under the rounded bar.
 */
export function AnalyseBar({
  place,
  chosen,
  messages,
  status,
  progress,
  children,
}: {
  place: HTMLElement | null;
  chosen: string | null;
  /** What went wrong, or what the server still waits for. */
  messages?: ReactNode;
  /** The step, read out once. The numbers would be read out many times a second. */
  status: string;
  progress?: { label: string; done: number; total: number } | null;
  children: ReactNode;
}) {
  const bar = useRef<HTMLElement>(null);
  // The bar grows with its messages. What the Tab key brings into view must stay above it, with room for
  // the rest of a text box: the browser only brings the line with the cursor into view.
  useEffect(() => {
    if (!place || !bar.current || typeof ResizeObserver === "undefined") return;
    const root = document.documentElement;
    const observer = new ResizeObserver(([entry]) => {
      root.style.setProperty("--clear-bottom", `${Math.ceil(entry!.target.getBoundingClientRect().height) + 52}px`);
    });
    observer.observe(bar.current);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--clear-bottom");
    };
  }, [place]);

  if (!place) return null;
  return createPortal(
    <section
      ref={bar}
      aria-label="Analyse"
      data-bottom-bar
      className="sticky bottom-0 z-20 -mx-6 mt-auto -mb-6 bg-page px-6 pt-2 pb-3"
    >
      <div className="send-bar grid gap-2 rounded-lg bg-send py-2 pr-2 pl-4 text-send-text sm:pl-6 dark:rounded-[28px]">
        <div className="grid gap-2 pt-1 pr-2 empty:hidden">{messages}</div>
        <div className="flex min-h-11 flex-wrap items-center gap-x-6 gap-y-2">
          <div className={cn("flex min-w-0 flex-1 basis-40 flex-col", progress && "flex-col-reverse sm:max-w-80")}>
            <p
              data-testid="chosen"
              className={cn("truncate", progress ? "text-13 text-send-muted" : "text-sm")}
              title={chosen ?? undefined}
            >
              {chosen ?? "No file chosen yet"}
            </p>
            <p
              role="status"
              className={cn("empty:sr-only", progress ? "text-sm font-medium" : "text-13 text-send-muted")}
            >
              {status}
            </p>
          </div>
          {progress ? (
            <>
              <div className="min-w-0 flex-1 basis-48">
                <Progress value={progress.total > 0 ? progress.done / progress.total : 0} label={progress.label} />
              </div>
              <p className="pr-2 text-sm whitespace-nowrap sm:pr-0">
                {formatBytes(progress.done)} of {formatBytes(progress.total)}
              </p>
            </>
          ) : null}
          {children}
        </div>
      </div>
    </section>,
    place,
  );
}
