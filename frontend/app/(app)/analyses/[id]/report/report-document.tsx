import { Check } from "lucide-react";
import { useId, type ReactNode } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import type { ApiClient } from "@/lib/api/client";
import type { ScanReport, SentenceStatus, ShownCheck, ShownSentence } from "@/lib/api/scans";
import { cn } from "@/lib/utils";

import { KeyImage } from "./key-image";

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

/**
 * Whether any sentence has a mark (verified, contradicted, cannot verify). Without one there is no
 * column of dashes and nothing to explain (D236): a 2D image, or no tumor. The PDF does the same.
 */
export const hasMarks = ({ document }: ScanReport) =>
  document !== null &&
  [...document.findings, ...document.impression].some(({ check }) => check && check.status !== "no_location_claim");

/** A coloured box (contradicted, cannot verify) needs the space of a section above it, not only its text. */
const startsWithBox = (sentences: ShownSentence[]) =>
  ["contradicted", "cannot_verify"].includes(sentences[0]?.check?.status ?? "");

/** `lowered`: the title stands level with the text inside a coloured box beside it. */
function Section({ title, lowered = false, children }: { title: string; lowered?: boolean; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="grid gap-x-5 gap-y-1.5 md:grid-cols-[8.75rem_minmax(0,1fr)]">
      <h2 id={id} className={cn("text-sm text-muted", lowered && "md:pt-3")}>
        {title}
      </h2>
      <div className="grid min-w-0 gap-2">{children}</div>
    </section>
  );
}

function Sentences({ sentences, marks }: { sentences: ShownSentence[]; marks: boolean }) {
  return (
    <ul className={startsWithBox(sentences) ? undefined : "md:-mt-3"}>
      {sentences.map(({ text, check }, index) => (
        <li
          key={index}
          data-status={check?.status}
          className={cn(
            "grid gap-x-5 gap-y-1 border-b border-border px-3.5 py-3",
            marks && "sm:grid-cols-[minmax(0,1fr)_12.5rem]",
            check?.status === "contradicted" && "rounded-md bg-error-bg",
            check?.status === "cannot_verify" && "rounded-md bg-unverifiable-bg",
          )}
        >
          <div className="min-w-0">
            <p className="text-sm break-words text-text">{text}</p>
            {check?.reason ? <p className="mt-0.5 text-13 break-words text-muted">{check.reason}</p> : null}
            {check && check.claims.length > 0 ? (
              <ul aria-label="Claims in this sentence" className="mt-0.5 text-13 break-words text-muted">
                {check.claims.map((claim, claimIndex) => (
                  <li key={claimIndex}>Claim: {claim}</li>
                ))}
              </ul>
            ) : null}
          </div>
          {check && marks ? <Status check={check} /> : null}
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

/** A finished report, set like a radiology report (DESIGN.md). What its marks mean stands beside it (MarksCard). */
export function ReportDocument({ id, data, client }: { id: string; data: ScanReport; client: ApiClient }) {
  const { document } = data;
  if (!document) return null;
  const marks = hasMarks(data);
  return (
    <article aria-label="Report" className="grid min-w-0 gap-4.5">
      <KeyImage client={client} id={id}>
        <dl className="grid min-w-0 grid-cols-[repeat(auto-fit,minmax(min(100%,9.5rem),1fr))] gap-x-5 gap-y-3.5 text-sm">
          {document.header.map(({ label, value, missing }) => (
            <div key={label} className="min-w-0">
              <dt className="text-13 text-muted">{label}</dt>
              <dd className={cn("[overflow-wrap:anywhere]", missing ? "text-subtle" : "font-medium text-text")}>{value}</dd>
            </div>
          ))}
        </dl>
      </KeyImage>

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
      <Section title="Findings" lowered={startsWithBox(document.findings)}>
        <Sentences sentences={document.findings} marks={marks} />
      </Section>
      <Section title="Impression" lowered={startsWithBox(document.impression)}>
        <Sentences sentences={document.impression} marks={marks} />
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
        <p className="text-sm font-semibold text-text">{data.disclaimer}</p>
      </Section>
      <p className="text-xs break-all text-subtle">Scan reference: {id}</p>
    </article>
  );
}
