import { Check } from "lucide-react";
import { Fragment, useId, type ReactNode } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import type { ScanReport, SentenceStatus, ShownCheck, ShownSentence } from "@/lib/api/scans";
import { cn } from "@/lib/utils";

// The same words, order and notices as the PDF: the sections come ready-made from the API
// (backend/app/reports/layout.py and wording.py). Every text from a
// report writer is untrusted and rendered as plain text by React (SECURITY.md section 7).

const COLOUR: Record<Exclude<SentenceStatus, "no_location_claim">, string> = {
  verified: "text-verified",
  contradicted: "text-error",
  cannot_verify: "text-unverifiable",
};

export function Status({ check }: { check: ShownCheck }) {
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

function Sentences({ sentences }: { sentences: ShownSentence[] }) {
  return (
    <ul className="border-t border-border">
      {sentences.map(({ text, check, edited }, index) => (
        <li
          key={index}
          data-status={check?.status}
          className={cn(
            "grid gap-x-6 gap-y-1 border-b border-border px-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_12rem]",
            check?.status === "contradicted" && "bg-error-bg",
            check?.status === "cannot_verify" && "bg-unverifiable-bg",
          )}
        >
          <div className="min-w-0">
            <p className="text-sm break-words text-text">{text}</p>
            {edited ? <p className="mt-0.5 text-13 text-muted">Edited by the clinician.</p> : null}
            {check?.reason ? <p className="mt-0.5 text-13 break-words text-muted">{check.reason}</p> : null}
            {check && check.claims.length > 0 ? (
              <ul aria-label="Claims in this sentence" className="mt-0.5 text-13 break-words text-muted">
                {check.claims.map((claim, claimIndex) => (
                  <li key={claimIndex}>Claim: {claim}</li>
                ))}
              </ul>
            ) : null}
          </div>
          {check ? <Status check={check} /> : null}
        </li>
      ))}
    </ul>
  );
}

function Note({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Alert tone="info" role="note">
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription className="text-text">{children}</AlertDescription>
    </Alert>
  );
}

/** A finished report, set like a radiology report (DESIGN.md). */
export function ReportDocument({ id, data }: { id: string; data: ScanReport }) {
  const { document } = data;
  if (!document) return null;
  return (
    <article aria-label="Report" className="grid gap-6 rounded-lg border border-border bg-surface p-5 sm:p-8">
      <dl className="grid gap-x-6 gap-y-1.5 border-y border-border py-3 text-sm sm:grid-cols-[9rem_minmax(0,1fr)]">
        {document.header.map(({ label, value, missing }) => (
          <Fragment key={label}>
            <dt className="text-muted">{label}</dt>
            <dd className={cn("mb-1 min-w-0 break-words sm:mb-0", missing ? "text-subtle" : "text-text")}>{value}</dd>
          </Fragment>
        ))}
      </dl>

      <div className="grid gap-3 empty:hidden">
        {data.uncertain ? (
          <Alert tone="warning">
            <AlertTitle>{data.checks_disagree?.headline ?? data.type_line ?? data.uncertain}</AlertTitle>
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
      </div>

      <Section title="Examination">
        <p className="text-sm text-text">{document.examination}</p>
      </Section>
      <Section title="Technique">
        <p className="text-sm text-text">{document.technique.join(" ")}</p>
      </Section>
      <Section title="Clinical indication">
        <p className="text-sm break-words text-text">{document.indication}</p>
      </Section>
      <Section title="Findings">
        <Sentences sentences={document.findings} />
      </Section>
      <Section title="Impression">
        <Sentences sentences={document.impression} />
        <p className="text-13 text-muted">{data.verified_note}</p>
        {data.checker_notice ? <p className="text-13 text-muted">{data.checker_notice}</p> : null}
      </Section>
      <Section title="Limitations">
        <div className="text-sm text-text">
          {document.limitations.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      </Section>
      <Section title="Disclaimer">
        <p className="rounded-md bg-surface-muted px-4 py-3 text-sm font-medium text-text">{data.disclaimer}</p>
      </Section>
      <p className="text-xs break-all text-subtle">Scan reference: {id}</p>
    </article>
  );
}
