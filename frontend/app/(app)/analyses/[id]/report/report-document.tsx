import { useId, type ReactNode } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { sourceLine, type ClaimCheck, type ScanReport, type SentenceCheck, type SentenceStatus } from "@/lib/api/scans";
import { cn } from "@/lib/utils";

// The same words, order and notices as the PDF (backend/app/reports/pdf.py). Every text from a
// report writer is untrusted and rendered as plain text by React (SECURITY.md section 7).

const STATUS: Record<Exclude<SentenceStatus, "no_location_claim">, { label: string; colour: string }> = {
  verified: { label: "Location verified", colour: "text-verified" },
  contradicted: { label: "Location contradicted", colour: "text-error" },
  cannot_verify: { label: "Cannot verify", colour: "text-unverifiable" },
};

const NOT_CHECKED: SentenceCheck = {
  status: "cannot_verify",
  evidence: "This sentence was not checked.",
  claims: [],
};

/** 24.1 -> "24.1", 46 -> "46", as the PDF writes it. */
function number(value: number | null): string {
  return String(value ?? 0);
}

/** The same words as `claim_line` in backend/app/reports/pdf.py:
 *  '"left insula": location left, insula, hedged. Location verified.' */
export function claimLine(sentence: string, claim: ClaimCheck): string {
  let what: string;
  if (claim.type === "location") {
    what = `location ${[claim.side, claim.region].filter((part) => part !== null).join(", ")}`;
  } else if (claim.type === "volume") {
    what = `volume ${number(claim.value_ml)} ml`;
  } else if (claim.type === "size") {
    what = `largest diameter ${number(claim.max_diameter_mm)} mm`;
  } else {
    what = "crosses the midline";
  }
  const flags = [
    ...(claim.polarity === "negated" ? ["negated"] : []),
    ...(claim.certainty === "hedged" ? ["hedged"] : []),
  ];
  const flagged = flags.map((flag) => `, ${flag}`).join("");
  return `"${sentence.slice(claim.start, claim.end)}": ${what}${flagged}. ${STATUS[claim.status].label}.`;
}

function Status({ status }: { status: SentenceStatus }) {
  if (status === "no_location_claim") {
    return (
      <p className="text-13 text-text" title="No location claim">
        <span aria-hidden="true">{"–"}</span>
        <span className="sr-only">No location claim</span>
      </p>
    );
  }
  const { label, colour } = STATUS[status];
  return <p className={cn("text-13 font-medium", colour)}>{label}</p>;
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

function Sentences({ sentences, checks }: { sentences: string[]; checks: SentenceCheck[] }) {
  return (
    <ul className="border-t border-border">
      {sentences.map((sentence, index) => {
        // The API promises one check per sentence. A missing one must never look like a good one.
        const check = checks[index] ?? NOT_CHECKED;
        return (
          <li
            key={index}
            className={cn(
              "grid gap-x-6 gap-y-1 border-b border-border px-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_10rem]",
              check.status === "contradicted" && "bg-error-bg",
            )}
          >
            <div className="min-w-0">
              <p className="text-sm break-words text-text">{sentence}</p>
              {check.status === "no_location_claim" ? null : (
                <p className="mt-0.5 text-13 break-words text-muted">Check: {check.evidence}</p>
              )}
              {(check.claims ?? []).length > 0 ? (
                <ul aria-label="Claims in this sentence" className="mt-0.5 text-13 break-words text-muted">
                  {(check.claims ?? []).map((claim, claimIndex) => (
                    <li key={claimIndex}>Claim: {claimLine(sentence, claim)}</li>
                  ))}
                </ul>
              ) : null}
            </div>
            <Status status={check.status} />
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
  const { report, checks } = data;
  if (!report || !checks) return null;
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
              Do not rely on what is marked &quot;Location contradicted&quot; below.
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
        <Sentences sentences={report.findings} checks={checks.findings} />
      </Section>
      <Section title="Impression">
        <Sentences sentences={report.impression} checks={checks.impression} />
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
