import { Check } from "lucide-react";
import { useId, type ReactNode } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { sourceLine, type ScanReport, type SentenceStatus, type ShownCheck } from "@/lib/api/scans";
import { cn } from "@/lib/utils";

// The same words, order and notices as the PDF; the words beside a sentence come from the API
// (backend/app/reports/wording.py). Every text from a
// report writer is untrusted and rendered as plain text by React (SECURITY.md section 7).

const COLOUR: Record<Exclude<SentenceStatus, "no_location_claim">, string> = {
  verified: "text-verified",
  contradicted: "text-error",
  cannot_verify: "text-unverifiable",
};

const NOT_CHECKED: ShownCheck = {
  status: "cannot_verify",
  label: "Cannot verify",
  reason: "This sentence was not checked.",
  claims: [],
};

function Status({ check }: { check: ShownCheck }) {
  if (check.status === "no_location_claim") {
    return (
      <p className="text-13 text-text" title="No location claim">
        <span aria-hidden="true">{check.label}</span>
        <span className="sr-only">No location claim</span>
      </p>
    );
  }
  return (
    <p className={cn("flex items-start gap-1.5 text-13 font-medium", COLOUR[check.status])}>
      {check.status === "verified" ? <Check aria-hidden="true" className="mt-0.5 size-4 shrink-0" /> : null}
      <span className="min-w-0">{check.label}</span>
    </p>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="grid gap-2">
      <h2 id={id} className="text-base font-medium text-text">
        {title}
      </h2>
      {children}
    </section>
  );
}

function Sentences({ sentences, checks }: { sentences: string[]; checks: ShownCheck[] }) {
  return (
    <ul className="border-t border-border">
      {sentences.map((sentence, index) => {
        // The API promises one check per sentence. A missing one must never look like a good one.
        const check = checks[index] ?? NOT_CHECKED;
        return (
          <li
            key={index}
            data-status={check.status}
            className={cn(
              "grid gap-x-6 gap-y-1 border-b border-border px-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_12rem]",
              check.status === "contradicted" && "bg-error-bg",
              check.status === "cannot_verify" && "bg-unverifiable-bg",
            )}
          >
            <div className="min-w-0">
              <p className="text-sm break-words text-text">{sentence}</p>
              {check.reason ? <p className="mt-0.5 text-13 break-words text-muted">{check.reason}</p> : null}
              {check.claims.length > 0 ? (
                <ul aria-label="Claims in this sentence" className="mt-0.5 text-13 break-words text-muted">
                  {check.claims.map((claim, claimIndex) => (
                    <li key={claimIndex}>Claim: {claim}</li>
                  ))}
                </ul>
              ) : null}
            </div>
            <Status check={check} />
          </li>
        );
      })}
    </ul>
  );
}

function Note({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <Alert tone="info" role="note">
      {title ? <AlertTitle>{title}</AlertTitle> : null}
      <AlertDescription className="text-text">{children}</AlertDescription>
    </Alert>
  );
}

/** A finished report, set like a radiology report (DESIGN.md). */
export function ReportDocument({ id, data }: { id: string; data: ScanReport }) {
  const { report, shown } = data;
  if (!report || !shown) return null;
  // Sources with details are shown under their background sentence; only the others are listed.
  const listed = report.sources.filter((source) => !report.source_details.some((d) => d.id === source));
  return (
    <article aria-label="Report" className="grid gap-6 rounded-md border border-border bg-surface p-5 sm:p-8">
      <div className="grid gap-3 empty:hidden">
        {data.uncertain ? (
          <Alert tone="warning">
            <AlertTitle>{data.checks_disagree?.headline ?? data.uncertain}</AlertTitle>
            {data.checks_disagree ? (
              <AlertDescription className="text-text">
                <p>{data.checks_disagree.resembles}</p>
                <p>{data.uncertain}</p>
              </AlertDescription>
            ) : null}
            {data.uncertain_reason ? (
              <AlertDescription className="text-text">{data.uncertain_reason}</AlertDescription>
            ) : null}
          </Alert>
        ) : null}
        {data.t2_warning ? (
          <Alert tone="warning">
            <AlertDescription className="text-text">{data.t2_warning}</AlertDescription>
          </Alert>
        ) : null}
        {data.contradicted ? (
          <Alert tone="error">
            <AlertTitle>{data.contradicted}</AlertTitle>
            <AlertDescription className="text-text">
              Do not rely on the sentences marked red below.
            </AlertDescription>
          </Alert>
        ) : null}
        {data.test_fault ? <Note title="Deliberate test mistake">{data.test_fault}</Note> : null}
        {data.fallback ? <Note title="Written without the language model">{data.fallback}</Note> : null}
        {data.test_model ? <Note title="Test model">{data.test_model}</Note> : null}
        {data.location_warning ? <Note>{data.location_warning}</Note> : null}
      </div>

      <Section title="Clinical information">
        <div className="text-sm text-text">
          {data.clinical_information.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      </Section>
      <Section title="Findings">
        <Sentences sentences={report.findings} checks={shown.findings} />
      </Section>
      <Section title="Impression">
        <Sentences sentences={report.impression} checks={shown.impression} />
      </Section>
      {report.background.length > 0 ? (
        <Section title={data.background_title}>
          <p className="text-13 text-muted">{data.background_note}</p>
          <ul className="grid gap-3">
            {report.background.map((item, index) => {
              const detail = report.source_details.find((d) => d.id === item.source);
              return (
                <li key={index} className="grid gap-0.5">
                  <p className="text-sm text-text">{item.text}</p>
                  {detail ? <p className="text-13 text-muted">{sourceLine(detail)}</p> : null}
                </li>
              );
            })}
          </ul>
        </Section>
      ) : null}

      <div className="grid gap-3">
        <p className="rounded-md bg-surface-muted px-4 py-3 text-sm font-medium text-text">{data.disclaimer}</p>
        <p className="text-13 text-muted">{data.verified_note}</p>
        {data.checker_notice ? <p className="text-13 text-muted">{data.checker_notice}</p> : null}
      </div>

      {listed.length > 0 ? (
        <Section title="Sources">
          <ul className="text-13 break-all text-muted">
            {listed.map((source, index) => (
              <li key={index}>{source}</li>
            ))}
          </ul>
        </Section>
      ) : null}
      <p className="text-xs break-all text-subtle">Scan reference: {id}</p>
    </article>
  );
}
