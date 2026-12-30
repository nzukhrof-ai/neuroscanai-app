"use client";

import { ChevronDown } from "lucide-react";
import { Accordion } from "radix-ui";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import { scansApi, type ReportTrail as Trail, type SentenceStatus, type TrailSentence } from "@/lib/api/scans";
import { cn } from "@/lib/utils";
import type { Evidence } from "@/lib/viewer/evidence";

import { evidenceLoader, EvidenceSlice } from "./evidence-slice";
import { Status } from "./report-document";
import { SeenImage } from "./seen-image";

// Every text comes ready-made from the API (backend/app/reports/trail.py) and is shown as plain text.

const PART = { findings: "Findings", impression: "Impression", background: "Background" } as const;

const count = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

function StatusOf({ status, label }: { status: SentenceStatus; label: string }) {
  return <Status check={{ status, label, reason: null, claims: [] }} />;
}

function Note({ children }: { children: ReactNode }) {
  return <p className="text-13 text-muted">{children}</p>;
}

function Facts({ title, facts }: { title: string; facts: { label: string; value: string }[] }) {
  if (facts.length === 0) return null;
  return (
    <div className="grid gap-1.5">
      <h3 className="text-13 font-medium text-text">{title}</h3>
      <dl className="grid grid-cols-[repeat(auto-fit,minmax(10rem,1fr))] gap-x-5 gap-y-3 text-sm">
        {facts.map(({ label, value }) => (
          <div key={label} className="min-w-0">
            <dt className="text-13 text-muted">{label}</dt>
            <dd className="font-medium break-words text-text">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Passages({ passages }: { passages: Trail["passages"]["passages"] }) {
  if (passages.length === 0) return null;
  return (
    <ul className="grid gap-4">
      {passages.map(({ title, year, page, excerpt, used_for }, index) => (
        <li key={index} className="grid gap-1 border-l-2 border-border pl-3">
          <p className="text-sm font-medium break-words text-text">{title}</p>
          <p className="text-13 text-muted">
            {year}, page {page}
          </p>
          {excerpt ? <p className="max-w-[70ch] text-13 break-words text-text">&ldquo;{excerpt}&rdquo;</p> : null}
          {used_for.length > 0 ? (
            <div className="mt-1 text-13">
              <p className="font-medium text-text">Used for this background sentence</p>
              {used_for.map((sentence) => (
                <p key={sentence} className="break-words text-text">
                  {sentence}
                </p>
              ))}
            </div>
          ) : (
            <p className="text-13 text-muted">Not used</p>
          )}
        </li>
      ))}
    </ul>
  );
}

function Lines<T extends { section: keyof typeof PART }>({ items, children }: { items: T[]; children: (item: T) => ReactNode }) {
  if (items.length === 0) return null;
  return (
    <ul className="border-t border-border">
      {items.map((item, index) => (
        <li key={index} className="grid gap-0.5 border-b border-border py-2">
          <p className="text-xs text-muted">{PART[item.section]}</p>
          {children(item)}
        </li>
      ))}
    </ul>
  );
}

/** What was compared: a name on the left, its value on the right. */
const EVIDENCE =
  "min-w-0 flex-1 self-start text-sm [&>div]:flex [&>div]:min-h-11 [&>div]:items-center [&>div]:justify-between [&>div]:gap-5 " +
  "[&>div]:border-t [&>div]:border-border [&>div]:py-2 [&_dt]:shrink-0 [&_dt]:text-muted [&_dd]:min-w-0 [&_dd]:text-right " +
  "[&_dd]:font-medium [&_dd]:break-words [&_dd]:text-text";

function CheckedSentence({ sentence, load }: { sentence: TrailSentence; load: () => Promise<Evidence> }) {
  const { text, status, label, reason, claims } = sentence;
  const [open, setOpen] = useState(false);
  if (claims.length === 0) {
    return (
      <li className="grid gap-x-5 gap-y-1 border-b border-border px-3.5 py-3 sm:grid-cols-[minmax(0,1fr)_12.5rem]">
        <p className="min-w-0 text-sm break-words text-text">{text}</p>
        <StatusOf status={status} label={label} />
      </li>
    );
  }
  return (
    <li
      className={cn(
        "border-b border-border",
        open && "rounded-md bg-surface-muted",
        status === "contradicted" && "rounded-md bg-error-bg",
        status === "cannot_verify" && "rounded-md bg-unverifiable-bg",
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="group grid w-full gap-x-5 gap-y-1 rounded-md px-3.5 py-3 text-left sm:grid-cols-[minmax(0,1fr)_12.5rem]"
      >
        <span className="flex min-w-0 items-start gap-1.5 text-sm text-text">
          <ChevronDown aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0 text-muted", !open && "-rotate-90")} />
          <span className="min-w-0 break-words">
            <span className="group-hover:underline">{text}</span>
            {reason ? <span className="mt-0.5 block text-13 text-muted">{reason}</span> : null}
          </span>
        </span>
        <StatusOf status={status} label={label} />
      </button>
      {open ? (
        <ul className="grid gap-5 px-3.5 pt-1 pb-4 sm:pl-9">
          {claims.map(({ quote, said, status: verdict, label: words, measured, atlas_labels }, index) => (
            <li key={index} className="flex flex-col gap-x-5 gap-y-3 md:flex-row">
              <dl className={EVIDENCE}>
                <div>
                  <dt>Words found</dt>
                  <dd>&ldquo;{quote}&rdquo;</dd>
                </div>
                <div>
                  <dt>The report said</dt>
                  <dd>{said}</dd>
                </div>
                <div>
                  <dt>Measured</dt>
                  <dd>
                    {measured.map((line) => (
                      <p key={line}>{line}</p>
                    ))}
                  </dd>
                </div>
                <div>
                  <dt>Verdict</dt>
                  <dd>
                    <StatusOf status={verdict} label={words} />
                  </dd>
                </div>
              </dl>
              {atlas_labels.length > 0 ? (
                <div className="w-full shrink-0 md:w-60 xl:w-75">
                  <EvidenceSlice load={load} labels={atlas_labels} place={said.replace(/^not in the |, worded as possible$/g, "")} />
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function Final({ final }: { final: Trail["final"] }) {
  return (
    <>
      <p className="text-sm font-medium break-words text-text">{final.status}</p>
      <ul className="border-t border-border">
        {final.sentences.map(({ section, text, original, status, label }, index) => (
          <li
            key={index}
            className="grid gap-x-5 gap-y-1 border-b border-border px-3.5 py-3 sm:grid-cols-[minmax(0,1fr)_12.5rem]"
          >
            <div className="min-w-0">
              <p className="text-xs text-muted">{PART[section]}</p>
              <p className="text-sm break-words text-text">{text ?? "Removed by the clinician"}</p>
              {original ? <p className="mt-0.5 text-13 break-words text-muted">The AI wrote: {original}</p> : null}
            </div>
            {status && label ? <StatusOf status={status} label={label} /> : null}
          </li>
        ))}
      </ul>
      <div className="grid gap-2">
        <h3 className="text-13 font-medium text-text">Changes by the clinician</h3>
        {final.history.length === 0 ? <Note>No sentence was changed.</Note> : null}
        <ol className="grid gap-3">
          {final.history.map((edit) => (
            <li key={edit.number} className="grid gap-1 border-l-2 border-border pl-3 text-13">
              <p className="break-words text-muted">
                {edit.at}, {edit.by}, {PART[edit.section].toLowerCase()}
              </p>
              <p className="break-words text-text">Before: {edit.old ?? "(removed)"}</p>
              <p className="break-words text-text">After: {edit.new ?? "(removed)"}</p>
              <p className="text-muted">
                Status: {edit.status_before}, then {edit.status_after}
              </p>
              {edit.warnings.map((warning) => (
                <p key={warning} className="break-words text-text">
                  Saved after this warning: {warning}
                </p>
              ))}
            </li>
          ))}
        </ol>
      </div>
      {final.approval_warnings.length > 0 ? (
        <div className="grid gap-2">
          <h3 className="text-13 font-medium text-text">Warnings before approving</h3>
          <ol className="grid gap-3">
            {final.approval_warnings.map(({ at, by, warnings, choice }, index) => (
              <li key={index} className="grid gap-1 border-l-2 border-border pl-3 text-13">
                <p className="break-words text-muted">
                  {at}, {by}
                </p>
                {warnings.map((warning) => (
                  <p key={warning} className="break-words text-text">
                    {warning}
                  </p>
                ))}
                <p className="text-text">Choice: {choice}</p>
              </li>
            ))}
          </ol>
        </div>
      ) : null}
    </>
  );
}

/** How the API starts the one line for steps 2 to 4 of a report with fixed sentences (D236). */
const FIXED = "Written from fixed sentences";

/** Steps 2 to 4 as one line. A draft that was refused can still be read under it. */
function FixedSentences({ trail, line }: { trail: Trail; line: string }) {
  const { passages, draft, safety_filter: filter } = trail;
  if (draft.sentences.length === 0 && !draft.reply) {
    return (
      <div className="flex min-w-0 items-center gap-3.5 rounded-lg border border-border bg-surface px-4 py-4.5 sm:px-5.5">
        <StepNumber number="2\u20134" />
        <p className="min-w-0 flex-1 text-sm text-text">{line}</p>
      </div>
    );
  }
  const reasons = new Map(filter.removed.map(({ text, reason }) => [text, reason]));
  return (
    <Step name="fixed" number="2\u20134" title={line} summary="" plain>
      <Note>The AI draft, which is not in the report:</Note>
      <Lines items={draft.sentences}>
        {({ text }) => (
          <>
            <p className="text-sm break-words text-text">{text}</p>
            {reasons.has(text) ? <p className="text-13 break-words text-muted">Removed: {reasons.get(text)}</p> : null}
          </>
        )}
      </Lines>
      {draft.reply ? <p className="text-sm break-words whitespace-pre-wrap text-text">{draft.reply}</p> : null}
      {passages.passages.length > 0 ? <Note>Reference passages it was given:</Note> : null}
      <Passages passages={passages.passages} />
    </Step>
  );
}

function StepNumber({ number }: { number: number | string }) {
  return (
    <span
      className={cn(
        "flex size-8.5 shrink-0 items-center justify-center rounded-full border text-sm font-semibold",
        number === MAIN_STEP
          ? "border-transparent bg-accent text-on-accent"
          : "border-control-border bg-control text-control-text",
      )}
    >
      {/* Read and copied once, as "1. " before the name (D243). The dot has no size instead of being
          hidden: a hidden one is a block of its own, and is read as "1 . ". */}
      <span>
        {number}
        <span className="text-[0px]">. </span>
      </span>
    </span>
  );
}

/** The heart of the trail: its number has the accent (D234). */
const MAIN_STEP = 5;

function Step({ name, number, title, summary, plain = false, children }: {
  name: string;
  /** One step, or the first and last of several shown as one. */
  number: number | string;
  title: string;
  summary: string;
  /** The title is a sentence, not a name. */
  plain?: boolean;
  children: ReactNode;
}) {
  return (
    <Accordion.Item value={name} className="min-w-0 rounded-lg border border-border bg-surface">
      <Accordion.Header asChild>
        <h2>
          <Accordion.Trigger className="group flex w-full items-center gap-3.5 rounded-lg px-4 py-4.5 text-left sm:px-5.5">
            <StepNumber number={number} />
            <span className={cn("min-w-0 flex-1 text-text group-hover:underline", plain ? "text-sm" : "text-base font-semibold")}>
              {title}
            </span>
            <span className="text-right text-sm text-muted">{summary}</span>
            <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-muted group-data-[state=open]:rotate-180" />
          </Accordion.Trigger>
        </h2>
      </Accordion.Header>
      <Accordion.Content className="grid gap-4 px-4 pt-1 pb-5.5 sm:pr-5.5 sm:pl-17.5">{children}</Accordion.Content>
    </Accordion.Item>
  );
}

function Steps({ trail, load, client, id }: { trail: Trail; load: () => Promise<Evidence>; client: ApiClient; id: string }) {
  const { facts, passages, draft, safety_filter: filter, check, final } = trail;
  const fixed = draft.note?.startsWith(FIXED) ? draft.note : null;
  const used = passages.passages.filter((passage) => passage.used_for.length > 0).length;
  const wrong = check.sentences.filter((sentence) => sentence.status === "contradicted").length;
  const changed = final.sentences.filter((sentence) => sentence.original !== null).length;
  return (
    <Accordion.Root
      type="multiple"
      defaultValue={["facts"]}
      className="grid grid-cols-1 gap-2.5"
      aria-label="Report trail"
      role="region"
    >
      <Step name="facts" number={1} title="Measured facts" summary="">
        <Facts title="Given to the report writer" facts={facts.given} />
        {facts.limit ? <Note>{facts.limit}</Note> : null}
        <Note>{facts.note}</Note>
        <Facts title="Also measured, not given to the report writer" facts={facts.also_measured} />
        {facts.image_note ? <SeenImage client={client} id={id} note={facts.image_note} /> : null}
      </Step>
      {fixed ? (
        <FixedSentences trail={trail} line={fixed} />
      ) : (
        <>
          <Step
            name="passages"
            number={2} title="Reference passages"
            summary={passages.passages.length > 0 ? `${passages.passages.length} given, ${used} used` : ""}
          >
            {passages.note ? <Note>{passages.note}</Note> : null}
            <Passages passages={passages.passages} />
          </Step>
          <Step
            name="draft"
            number={3} title="First draft"
            summary={draft.sentences.length > 0 ? count(draft.sentences.length, "sentence") : ""}
          >
            {draft.note ? <Note>{draft.note}</Note> : <Note>As written, before the safety filter and the check.</Note>}
            <Lines items={draft.sentences}>{({ text }) => <p className="text-sm break-words text-text">{text}</p>}</Lines>
            {draft.reply ? <p className="text-sm break-words whitespace-pre-wrap text-text">{draft.reply}</p> : null}
          </Step>
          <Step
            name="filter"
            number={4} title="Safety filter"
            summary={filter.removed.length > 0 ? `${filter.removed.length} removed` : ""}
          >
            {filter.note ? <Note>{filter.note}</Note> : null}
            <Lines items={filter.removed}>
              {({ text, reason }) => (
                <>
                  <p className="text-sm break-words text-text">{text}</p>
                  <p className="text-13 break-words text-muted">Removed: {reason}</p>
                </>
              )}
            </Lines>
          </Step>
        </>
      )}
      <Step name="check" number={5} title="Location and size check" summary={wrong > 0 ? `${wrong} contradicted` : ""}>
        {check.note ? <Note>{check.note}</Note> : <Note>Choose a sentence to see what was compared.</Note>}
        {check.sentences.length > 0 ? (
          <ul className="border-t border-border">
            {check.sentences.map((sentence, index) => (
              <CheckedSentence key={index} sentence={sentence} load={load} />
            ))}
          </ul>
        ) : null}
      </Step>
      <Step name="final" number={6} title="Final report" summary={changed > 0 ? `${changed} changed` : ""}>
        <Final final={final} />
      </Step>
    </Accordion.Root>
  );
}

/** How this report was made, step by step (D211). Loaded each time the tab is opened. */
export function ReportTrail({ client, id }: { client: ApiClient; id: string }) {
  const [trail, setTrail] = useState<Trail | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const load = useMemo(() => evidenceLoader(client, id), [client, id]);

  useEffect(() => {
    const leaving = new AbortController();
    scansApi(client)
      .trail(id, leaving.signal)
      .then(
        (value) => {
          if (!leaving.signal.aborted) setTrail(value);
        },
        (error: unknown) => {
          if (!leaving.signal.aborted) setProblem(problemText(error));
        },
      );
    return () => leaving.abort();
  }, [client, id, attempt]);

  const retry = useCallback(() => {
    setProblem(null);
    setAttempt((n) => n + 1);
  }, []);

  if (trail) return <Steps trail={trail} load={load} client={client} id={id} />;
  if (!problem) {
    return (
      <p role="status" className="text-13 text-muted">
        Loading the report trail
      </p>
    );
  }
  return (
    <div className="grid justify-items-start gap-3">
      <Alert tone="error" className="w-full">
        <AlertDescription className="text-text">{problem}</AlertDescription>
      </Alert>
      <Button onClick={retry}>Try again</Button>
    </div>
  );
}
