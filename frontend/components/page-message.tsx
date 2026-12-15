import type { ReactNode } from "react";

/** A page with only a message and what to do next. */
export function PageMessage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid max-w-160 justify-items-start gap-4">
      <h1 className="text-xl font-semibold text-text">{title}</h1>
      {children}
    </div>
  );
}
