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
      <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[14rem_minmax(0,1fr)]">
        {facts.map(({ label, value }) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className="mb-1 min-w-0 break-words text-text sm:mb-0">{value}</dd>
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

function CheckedSentence({ sentence, load }: { sentence: TrailSentence; load: () => Promise<Evidence> }) {
  const { text, status, label, claims } = sentence;
  const [open, setOpen] = useState(false);
  if (claims.length === 0) {
    return (
      <li className="grid gap-x-6 gap-y-1 border-b border-border px-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_12rem]">
        <p className="min-w-0 text-sm break-words text-text">{text}</p>
        <StatusOf status={status} label={label} />
      </li>
    );
  }
  return (
    <li
      className={cn(
        "border-b border-border",
        status === "contradicted" && "bg-error-bg",
        status === "cannot_verify" && "bg-unverifiable-bg",
      )}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="grid w-full gap-x-6 gap-y-1 px-2 py-2.5 text-left hover:bg-surface-hover sm:grid-cols-[minmax(0,1fr)_12rem]"
      >
        <span className="flex min-w-0 items-start gap-1.5 text-sm text-text">
          <ChevronDown aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0 text-muted", !open && "-rotate-90")} />
          <span className="min-w-0 break-words">{text}</span>
        </span>
        <StatusOf status={status} label={label} />
      </button>
      {open ? (
        <ul className="grid gap-5 px-2 pt-1 pb-4 sm:pl-7.5">
          {claims.map(({ quote, said, status: verdict, label: words, measured, atlas_labels }, index) => (
            <li key={index} className="grid gap-3">
              <dl className="grid gap-x-6 gap-y-1 text-13 sm:grid-cols-[9rem_minmax(0,1fr)]">
                <dt className="text-muted">Words found</dt>
                <dd className="break-words text-text">&ldquo;{quote}&rdquo;</dd>
                <dt className="text-muted">The report said</dt>
                <dd className="break-words text-text">{said}</dd>
                <dt className="text-muted">Measured</dt>
                <dd className="text-text">
                  {measured.map((line) => (
                    <p key={line} className="break-words">
                      {line}
                    </p>
                  ))}
                </dd>
                <dt className="text-muted">Verdict</dt>
                <dd>
                  <StatusOf status={verdict} label={words} />
                </dd>
              </dl>
              {atlas_labels.length > 0 ? (
                <EvidenceSlice load={load} labels={atlas_labels} place={said.replace(/^not in the |, worded as possible$/g, "")} />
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
            className="grid gap-x-6 gap-y-1 border-b border-border px-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_12rem]"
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
    </>
  );
}

function Step({ name, title, summary, children }: { name: string; title: string; summary: string; children: ReactNode }) {
  return (
    <Accordion.Item value={name} className="border-b border-border last:border-b-0">
      <Accordion.Header asChild>
        <h2>
          <Accordion.Trigger className="group flex w-full items-center gap-2 px-4 py-3 text-left hover:bg-surface-hover">
            <ChevronDown
              aria-hidden="true"
              className="size-4 shrink-0 -rotate-90 text-muted group-data-[state=open]:rotate-0"
            />
            <span className="min-w-0 flex-1 text-sm font-medium text-text">{title}</span>
            <span className="text-right text-13 text-muted">{summary}</span>
          </Accordion.Trigger>
        </h2>
      </Accordion.Header>
      <Accordion.Content className="grid gap-4 px-4 pt-1 pb-5 sm:pl-10">{children}</Accordion.Content>
    </Accordion.Item>
  );
}

function Steps({ trail, load }: { trail: Trail; load: () => Promise<Evidence> }) {
  const { facts, passages, draft, safety_filter: filter, check, final } = trail;
  const used = passages.passages.filter((passage) => passage.used_for.length > 0).length;
  const wrong = check.sentences.filter((sentence) => sentence.status === "contradicted").length;
  const changed = final.sentences.filter((sentence) => sentence.original !== null).length;
  return (
    <Accordion.Root
      type="multiple"
      defaultValue={["facts"]}
      className="rounded-md border border-border bg-surface"
      aria-label="Report trail"
      role="region"
    >
      <Step name="facts" title="1. Measured facts" summary="">
        <Facts title="Given to the report writer" facts={facts.given} />
        <Note>{facts.note}</Note>
        <Facts title="Also measured, not given to the report writer" facts={facts.also_measured} />
      </Step>
      <Step
        name="passages"
        title="2. Reference passages"
        summary={passages.passages.length > 0 ? `${passages.passages.length} given, ${used} used` : ""}
      >
        {passages.note ? <Note>{passages.note}</Note> : null}
        <Passages passages={passages.passages} />
      </Step>
      <Step
        name="draft"
        title="3. First draft"
        summary={draft.sentences.length > 0 ? count(draft.sentences.length, "sentence") : ""}
      >
        {draft.note ? <Note>{draft.note}</Note> : <Note>As written, before the safety filter and the check.</Note>}
        <Lines items={draft.sentences}>{({ text }) => <p className="text-sm break-words text-text">{text}</p>}</Lines>
        {draft.reply ? <p className="text-sm break-words whitespace-pre-wrap text-text">{draft.reply}</p> : null}
      </Step>
      <Step
        name="filter"
        title="4. Safety filter"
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
      <Step name="check" title="5. Location and size check" summary={wrong > 0 ? `${wrong} contradicted` : ""}>
        {check.note ? <Note>{check.note}</Note> : <Note>Choose a sentence to see what was compared.</Note>}
        {check.sentences.length > 0 ? (
          <ul className="border-t border-border">
            {check.sentences.map((sentence, index) => (
              <CheckedSentence key={index} sentence={sentence} load={load} />
            ))}
          </ul>
        ) : null}
      </Step>
      <Step name="final" title="6. Final report" summary={changed > 0 ? `${changed} changed` : ""}>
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

  if (trail) return <Steps trail={trail} load={load} />;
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
