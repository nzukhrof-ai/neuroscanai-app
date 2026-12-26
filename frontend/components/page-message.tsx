import type { ReactNode } from "react";

import { PageHeader } from "@/components/app-shell/page-header";

/** A page with only a message and what to do next. */
export function PageMessage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid max-w-160 justify-items-start gap-4">
      <PageHeader title={title} />
      {children}
    </div>
  );
}
