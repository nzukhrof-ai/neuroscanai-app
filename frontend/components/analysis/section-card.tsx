import { useId, type ReactNode } from "react";

import { cn } from "@/lib/utils";

/** A card with a larger title and no line under it, on New analysis and the pages after it (D233). */
export function SectionCard({ title, className, children }: { title: string; className?: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className={cn("min-w-0 rounded-lg border border-border bg-surface p-5.5", className)}>
      <h2 id={id} className="text-title font-semibold text-text">
        {title}
      </h2>
      {children}
    </section>
  );
}
