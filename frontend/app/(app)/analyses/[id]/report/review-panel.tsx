"use client";

import { useId, useState, type FormEvent } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import { scansApi, type ScanReport, type SentencePlace, type ShownSentence } from "@/lib/api/scans";
import { cn } from "@/lib/utils";

import { Status } from "./report-document";

const MAX_SENTENCE = 500;
const PART = { findings: "Findings", impression: "Impression" } as const;
type Editable = ShownSentence & { place: SentencePlace };

function isDoubtful({ check }: ShownSentence): boolean {
  return check?.status === "contradicted" || check?.status === "cannot_verify";
}

interface SentenceProps {
  client: ApiClient;
  id: string;
  version: string;
  place: SentencePlace;
  /** Loads the report again. */
  onChanged: () => Promise<void>;
}

/** Saves one change. A warning is shown first; the same change is then sent again, confirmed. */
function useSaving({ client, id, version, place, onChanged }: SentenceProps, onSaved?: () => void) {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);

  async function save(text: string | null, confirm = false) {
    if (busy) return;
    setBusy(true);
    setProblem(null);
    setWarnings([]);
    try {
      const { section, index } = place;
      const answer = await scansApi(client).editReport(id, { section, index, text, version, confirm });
      if (answer.saved) {
        onSaved?.();
        await onChanged();
      } else {
        setWarnings(answer.warnings);
      }
    } catch (error) {
      setProblem(`The change was not saved. ${problemText(error)}`);
    }
    setBusy(false);
  }
  return { busy, problem, warnings, save, forget: () => setWarnings([]) };
}

function Answer({
  problem,
  warnings,
  busy,
  onAnyway,
}: {
  problem: string | null;
  warnings: string[];
  busy: boolean;
  onAnyway: () => void;
}) {
  return (
    <>
      {problem ? (
        <Alert tone="error">
          <AlertDescription className="text-text">{problem}</AlertDescription>
        </Alert>
      ) : null}
      {warnings.length > 0 ? (
        <Alert tone="warning" className="grid justify-items-start gap-2">
          <AlertDescription className="text-text">
            {warnings.map((warning) => (
              <p key={warning}>{warning}</p>
            ))}
          </AlertDescription>
          <Button size="sm" variant="secondary" loading={busy} onClick={onAnyway}>
            Save anyway
          </Button>
        </Alert>
      ) : null}
    </>
  );
}

function Sentence({ sentence, ...props }: SentenceProps & { sentence: Editable }) {
  const { text, check, edited, place } = sentence;
  const [draft, setDraft] = useState<string | null>(null);
  const { busy, problem, warnings, save, forget } = useSaving(props, () => setDraft(null));
  const box = useId();

  function submit(event: FormEvent) {
    event.preventDefault();
    if (draft !== null) void save(draft);
  }

  return (
    <li
      className={cn(
        "grid gap-2 border-b border-border px-2 py-3",
        check?.status === "contradicted" && "bg-error-bg",
        check?.status === "cannot_verify" && "bg-unverifiable-bg",
      )}
    >
      <div className="grid gap-x-6 gap-y-1 sm:grid-cols-[minmax(0,1fr)_12rem]">
        <div className="min-w-0">
          <p className="text-xs text-muted">{PART[place.section]}</p>
          <p className="text-sm break-words text-text">{text}</p>
          {edited ? <p className="mt-0.5 text-13 text-muted">Edited by the clinician.</p> : null}
          {check?.reason ? <p className="mt-0.5 text-13 break-words text-muted">{check.reason}</p> : null}
        </div>
        {check ? <Status check={check} /> : null}
      </div>
      {draft === null ? (
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" disabled={busy} aria-label={`Edit: ${text}`} onClick={() => setDraft(text)}>
            Edit
          </Button>
          <Button size="sm" variant="ghost" loading={busy} aria-label={`Remove: ${text}`} onClick={() => void save(null)}>
            Remove
          </Button>
        </div>
      ) : (
        <form onSubmit={submit} className="grid gap-2">
          <label htmlFor={box} className="text-13 font-medium text-text">
            New sentence
          </label>
          <textarea
            id={box}
            autoFocus
            rows={2}
            maxLength={MAX_SENTENCE}
            value={draft}
            disabled={busy}
            className={cn(
              "w-full rounded-md border border-border-strong bg-surface px-3 py-2 text-sm text-text",
              "focus-visible:border-focus focus-visible:outline-1 focus-visible:outline-offset-0",
            )}
            onChange={(event) => {
              setDraft(event.target.value);
              forget(); // the warning was about other words
            }}
          />
          <Answer problem={problem} warnings={warnings} busy={busy} onAnyway={() => void save(draft, true)} />
          <div className="flex gap-2">
            {warnings.length === 0 ? (
              <Button type="submit" size="sm" loading={busy} disabled={!draft.trim() || draft.trim() === text}>
                Save
              </Button>
            ) : null}
            <Button
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={() => {
                setDraft(null);
                forget();
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      )}
      {draft === null ? (
        <Answer problem={problem} warnings={[]} busy={busy} onAnyway={() => undefined} />
      ) : null}
    </li>
  );
}

function Removed({ text, ...props }: SentenceProps & { text: string }) {
  const { busy, problem, warnings, save } = useSaving(props);
  return (
    <li className="grid gap-2 border-b border-border px-2 py-3">
      <p className="text-sm break-words text-muted">{text}</p>
      <div>
        <Button size="sm" variant="secondary" loading={busy} aria-label={`Put back: ${text}`} onClick={() => void save(text)}>
          Put back
        </Button>
      </div>
      <Answer problem={problem} warnings={warnings} busy={busy} onAnyway={() => void save(text, true)} />
    </li>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="grid gap-2">
      <h3 id={id} className="text-sm font-medium text-text">
        {title}
      </h3>
      <ul className="border-t border-border">{children}</ul>
    </section>
  );
}

interface Props {
  client: ApiClient;
  id: string;
  data: ScanReport;
  onChanged: () => Promise<void>;
  onDone: () => void;
}

/** "Review and edit": the sentences that need a look first, then the others (D212). */
export function ReviewPanel({ client, id, data, onChanged, onDone }: Props) {
  const { document, review } = data;
  if (!document || !review) return null;
  const all = [...document.findings, ...document.impression].filter(
    (sentence): sentence is Editable => sentence.place !== null,
  );
  const shared = { client, id, version: review.version, onChanged };
  const row = (sentence: Editable) => {
    const { section, index } = sentence.place;
    return <Sentence key={`${section}-${index}`} sentence={sentence} place={sentence.place} {...shared} />;
  };
  const first = all.filter(isDoubtful);
  const others = all.filter((sentence) => !isDoubtful(sentence));
  return (
    <section aria-labelledby="review-title" className="grid gap-6 rounded-lg border border-border bg-surface p-5 sm:p-8">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-[60ch]">
          <h2 id="review-title" className="text-base font-medium text-text">
            Review and edit
          </h2>
          <p className="mt-1 text-13 text-muted">
            Each changed sentence is compared with the measured tumor again. The AI&apos;s own text stays stored with
            the report trail.
            {review.approved ? " A change removes the approval." : ""}
          </p>
        </div>
        <Button variant="secondary" onClick={onDone}>
          Done
        </Button>
      </div>
      {first.length > 0 ? <Group title="Look at these first">{first.map(row)}</Group> : null}
      {others.length > 0 ? <Group title="Other sentences">{others.map(row)}</Group> : null}
      {review.removed.length > 0 ? (
        <Group title="Removed sentences">
          {review.removed.map(({ section, index, text }) => (
            <Removed key={`${section}-${index}`} text={text} place={{ section, index }} {...shared} />
          ))}
        </Group>
      ) : null}
    </section>
  );
}
