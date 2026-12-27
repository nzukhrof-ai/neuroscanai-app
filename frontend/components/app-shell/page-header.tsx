"use client";

import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * The places under the top bar that a page fills. `undefined`: the page is not inside the frame;
 * `null`: the frame is there, its places are not in the page yet.
 */
export interface HeaderSlots {
  title: HTMLElement | null;
  actions: HTMLElement | null;
}
export const HeaderSlotsContext = createContext<HeaderSlots | undefined>(undefined);

/** One more action beside the page's others, from a part of the page that knows of it only later. */
export function PageAction({ children }: { children: ReactNode }) {
  const slots = useContext(HeaderSlotsContext);
  if (!slots) return children;
  return slots.actions ? createPortal(children, slots.actions) : null;
}

/**
 * The page's title and its main action. Written inside the page, shown in the row under the
 * top bar (DESIGN.md). `large`, with an optional line under the title, is for New analysis and the
 * pages after it (D233). Without the frame around it, both stand where they were written.
 */
export function PageHeader({
  title,
  actions,
  large = false,
  note,
}: {
  title: string;
  actions?: ReactNode;
  large?: boolean;
  note?: ReactNode;
}) {
  const slots = useContext(HeaderSlotsContext);
  const under = note ? <p className="mt-1.5 text-sm text-muted">{note}</p> : null;
  if (!slots) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text">{title}</h1>
          {under}
        </div>
        {actions}
      </div>
    );
  }
  return (
    <>
      {slots.title
        ? createPortal(
            <>
              <h1
                title={title}
                className={
                  large
                    ? "text-2xl font-semibold tracking-tight text-text md:text-headline"
                    : "truncate text-base font-semibold text-text md:text-xl"
                }
              >
                {title}
              </h1>
              {under}
            </>,
            slots.title,
          )
        : null}
      {slots.actions && actions ? createPortal(actions, slots.actions) : null}
    </>
  );
}
