import type { ReactNode } from "react";

import { SectionCard } from "@/components/analysis/section-card";
import type { Scan } from "@/lib/api/scans";

/** What to do with this result, ending with the button for it. Approving is done on the report page. */
export function NextStep({ report, approves, children }: {
  report: Scan["report"];
  approves: boolean;
  children: ReactNode;
}) {
  const none = report === null || report === "failed";
  const steps = [
    ...(none ? ["Write the report"] : []),
    ...(approves ? ["Review the report", "Add patient details", "Approve"] : ["Read the report"]),
  ];
  return (
    <SectionCard title="Next step" className="flex flex-1 flex-col">
      <ol className="mt-2.5 grid list-decimal gap-1.5 pl-5 text-sm text-text">
        {steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      <p className="mt-2.5 mb-4 text-13 text-muted">
        {report === "done"
          ? "The report is ready."
          : report === "failed"
            ? "The last report could not be written."
            : none
              ? "There is no report yet."
              : "The report is being written."}
        {approves ? " Approving needs the patient's name and ID." : ""}
      </p>
      <div className="mt-auto grid gap-3">{children}</div>
    </SectionCard>
  );
}
