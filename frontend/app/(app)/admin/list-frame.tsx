"use client";

import type { ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

export const HEAD = "sticky top-0 z-10 bg-surface-muted px-4 py-2 text-left font-medium text-muted xl:top-(--bar-height)";
export const CELL = "h-10 px-4 py-1";

/** The box around a table that grows with "Show more", and what stands there without rows. */
export function ListFrame({
  list,
  label,
  empty,
  status,
  children,
}: {
  list: {
    rows: readonly unknown[] | null;
    problem: string | null;
    hasMore: boolean;
    loadingMore: boolean;
    loadMore: () => void;
    reload: () => void;
  };
  label: string;
  empty: string;
  status: string;
  /** The head and body of the table. */
  children: ReactNode;
}) {
  const { rows, problem } = list;
  return (
    <>
      {problem ? (
        <div className="grid justify-items-start gap-3">
          <Alert tone="error">
            <AlertDescription className="text-text">The list could not be loaded. {problem}</AlertDescription>
          </Alert>
          {rows === null ? (
            <Button variant="secondary" onClick={list.reload}>
              Try again
            </Button>
          ) : null}
        </div>
      ) : null}
      {rows !== null || !problem ? (
        <div className="min-w-0 overflow-clip rounded-lg border border-border bg-surface">
          {rows?.length ? (
            <div className="relative overflow-x-auto xl:overflow-visible">
              <table aria-label={label} className="w-full whitespace-nowrap text-13 text-text">
                {children}
              </table>
            </div>
          ) : (
            <p className="px-4 py-8 text-13 text-muted">{rows ? empty : "Loading"}</p>
          )}
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-4">
        {list.hasMore ? (
          <Button variant="secondary" loading={list.loadingMore} onClick={list.loadMore}>
            Show more
          </Button>
        ) : null}
        <p role="status" className="text-13 text-muted">
          {status}
        </p>
      </div>
    </>
  );
}
