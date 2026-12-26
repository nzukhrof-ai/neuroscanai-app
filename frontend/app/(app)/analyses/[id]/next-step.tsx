import { Panel } from "@/components/ui/panel";
import type { Scan } from "@/lib/api/scans";

/** What to do with this result. The buttons are in the top bar; approving is done on the report page. */
export function NextStep({ report, approves }: { report: Scan["report"]; approves: boolean }) {
  const none = report === null || report === "failed";
  const steps = [
    ...(none ? ["Write the report"] : []),
    ...(approves ? ["Review the report", "Add patient details", "Approve"] : ["Read the report"]),
  ];
  return (
    <Panel title="Next step">
      <div className="grid gap-2 p-4 text-13">
        <ol className="grid list-decimal gap-1 pl-5 text-text">
          {steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        <p className="text-muted">
          {report === "done"
            ? "The report is ready."
            : report === "failed"
              ? "The last report could not be written."
              : none
                ? "There is no report yet."
                : "The report is being written."}
          {approves ? " Approving needs the patient's name and ID." : ""}
        </p>
      </div>
    </Panel>
  );
}
