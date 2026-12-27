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

/**
 * The page's title and its main action. Written inside the page, shown in the row under the
 * top bar (DESIGN.md). Without the frame around it, both stand where they were written.
 */
export function PageHeader({ title, actions }: { title: string; actions?: ReactNode }) {
  const slots = useContext(HeaderSlotsContext);
  if (!slots) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-xl font-semibold text-text">{title}</h1>
        {actions}
      </div>
    );
  }
  return (
    <>
      {slots.title
        ? createPortal(
            <h1 title={title} className="truncate text-base font-semibold text-text md:text-xl">
              {title}
            </h1>,
            slots.title,
          )
        : null}
      {slots.actions && actions ? createPortal(actions, slots.actions) : null}
    </>
  );
}
