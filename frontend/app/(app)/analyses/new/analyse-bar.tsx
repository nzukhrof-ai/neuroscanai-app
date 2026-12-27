import type { ReactNode } from "react";

import { Progress } from "@/components/ui/progress";
import { formatBytes } from "@/lib/upload/formats";

/**
 * The bar pinned to the bottom of the page: what is chosen, how the upload goes, and the button
 * that sends it (`children`). It reaches the edges of the page's padding.
 */
export function AnalyseBar({
  chosen,
  messages,
  status,
  progress,
  children,
}: {
  chosen: string | null;
  /** What went wrong, or what the server still waits for. */
  messages?: ReactNode;
  /** The step, read out once. The numbers would be read out many times a second. */
  status: string;
  progress?: { label: string; done: number; total: number } | null;
  children: ReactNode;
}) {
  return (
    <section
      aria-label="Analyse"
      data-bottom-bar
      className="sticky bottom-0 z-20 -mx-6 mt-auto -mb-6 grid gap-3 border-t border-border bg-surface px-6 py-3"
    >
      <div className="grid gap-3 empty:hidden">{messages}</div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-52">
          <p data-testid="chosen" className="truncate text-sm text-text" title={chosen ?? undefined}>
            {chosen ?? "No file chosen yet"}
          </p>
          <p role="status" className="text-13 text-muted empty:sr-only">
            {status}
          </p>
        </div>
        {children}
      </div>
      {progress ? (
        <div className="grid gap-1.5">
          <Progress value={progress.total > 0 ? progress.done / progress.total : 0} label={progress.label} />
          <p className="text-13 text-muted">
            {formatBytes(progress.done)} of {formatBytes(progress.total)}
          </p>
        </div>
      ) : null}
    </section>
  );
}
