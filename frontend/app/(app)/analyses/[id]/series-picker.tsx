"use client";

import { ImageOff } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import { SectionCard } from "@/components/analysis/section-card";
import { PageHeader } from "@/components/app-shell/page-header";
import { PageMessage } from "@/components/page-message";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import { scansApi, type SeriesItem, type SeriesList, type StudySequence } from "@/lib/api/scans";
import { cn } from "@/lib/utils";

const NAMES: Record<StudySequence, string> = { t1c: "T1C", t2: "T2" };
type Choice = Partial<Record<StudySequence, number>>;

const titleOf = (series: SeriesItem) => series.description ?? `Series ${series.number}, no description`;

/** "MR, 24 images, 1 Mar 2024" */
function factsOf({ modality, images, date }: SeriesItem): string {
  const day = date
    ? new Date(`${date}T00:00:00Z`).toLocaleDateString("en-GB", { dateStyle: "medium", timeZone: "UTC" })
    : null;
  return [modality, `${images.toLocaleString("en")} ${images === 1 ? "image" : "images"}`, day]
    .filter(Boolean)
    .join(", ");
}

/** The middle slice. Without one (or while it loads) the place stays the same size. */
function Preview({ client, id, series }: { client: ApiClient; id: string; series: SeriesItem }) {
  const [url, setUrl] = useState<string | null>(null);
  const { number, has_preview } = series;
  useEffect(() => {
    if (!has_preview) return;
    const leaving = new AbortController();
    let made: string | null = null;
    scansApi(client)
      .seriesPreview(id, number, leaving.signal)
      .then((picture) => {
        if (leaving.signal.aborted) return;
        made = URL.createObjectURL(new Blob([picture], { type: "image/png" }));
        setUrl(made);
      })
      .catch(() => undefined); // the list works without it
    return () => {
      leaving.abort();
      if (made) URL.revokeObjectURL(made);
    };
  }, [client, id, number, has_preview]);

  return (
    <div className="flex size-20 shrink-0 items-center justify-center overflow-hidden rounded-md bg-black">
      {url ? (
        // eslint-disable-next-line @next/next/no-img-element -- a private picture, held in memory only
        <img src={url} alt={`Middle slice of ${titleOf(series)}`} className="size-full object-contain" />
      ) : (
        <ImageOff className="size-4 text-white/60" aria-hidden="true" />
      )}
    </div>
  );
}

/**
 * The upload holds several series: the user picks the T1C, the T2 or both (D227). The server deletes
 * the others with the choice. `onChosen` is called when the study goes on; `children` go under the
 * button.
 */
export function SeriesPicker({
  client,
  id,
  onChosen,
  children,
}: {
  client: ApiClient;
  id: string;
  onChosen: () => void;
  children?: ReactNode;
}) {
  const scans = useMemo(() => scansApi(client), [client]);
  const [list, setList] = useState<SeriesList | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [choice, setChoice] = useState<Choice>({});
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const leaving = new AbortController();
    scans
      .series(id, leaving.signal)
      .then((found) => {
        if (!leaving.signal.aborted) setList(found);
      })
      .catch((error: unknown) => {
        if (!leaving.signal.aborted) setProblem(problemText(error));
      });
    return () => leaving.abort();
  }, [scans, id, attempt]);

  if (!list) {
    return (
      <PageMessage title="Choose series">
        {problem ? (
          <>
            <Alert tone="error" className="w-full">
              <AlertDescription className="text-text">{problem}</AlertDescription>
            </Alert>
            <Button
              onClick={() => {
                setProblem(null);
                setAttempt((n) => n + 1);
              }}
            >
              Try again
            </Button>
          </>
        ) : (
          <p className="text-13 text-muted">Loading the series</p>
        )}
      </PageMessage>
    );
  }

  const wanted = list.choose.map((role) => NAMES[role]).join(" and the ");
  const complete = list.choose.every((role) => choice[role] !== undefined);
  const chosen = (role: StudySequence) => list.series.find(({ number }) => number === choice[role]);

  function pick(role: StudySequence, number: number) {
    setProblem(null);
    setChoice((current) => {
      const next: Choice = {};
      for (const one of list!.choose) if (current[one] !== number) next[one] = current[one]; // never one series twice
      if (current[role] === number) delete next[role];
      else next[role] = number;
      return next;
    });
  }

  async function send() {
    setBusy(true);
    setProblem(null);
    try {
      await scans.chooseSeries(id, choice);
      onChosen();
    } catch (error) {
      setProblem(problemText(error));
      setBusy(false);
    }
  }

  const until = new Date(list.expires_at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return (
    <>
      <PageHeader
        title="Choose series"
        large
        note={`This upload holds ${list.series.length} series. Pick the ${wanted} to analyse.`}
      />
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_21.25rem]">
        <ul aria-label="Series" className="grid min-w-0 gap-2.5">
          {list.series.map((series) => (
            <li
              key={series.number}
              className="flex flex-wrap items-center gap-x-4.5 gap-y-3 rounded-lg border border-border bg-surface p-3.5 sm:pr-5"
            >
              <Preview client={client} id={id} series={series} />
              <div className="min-w-40 flex-1">
                <p className="text-[15px] font-semibold break-words text-text">{titleOf(series)}</p>
                <p className="mt-0.5 text-sm text-muted">{factsOf(series)}</p>
                {series.problem ? (
                  <p className="mt-0.5 text-sm text-text">Cannot be analysed: {series.problem}</p>
                ) : null}
              </div>
              <div className="flex gap-2">
                {list.choose
                  .filter((role) => series.roles.includes(role))
                  .map((role) => {
                    const on = choice[role] === series.number;
                    return (
                      <Button
                        key={role}
                        size="xl"
                        variant={on ? "primary" : "soft"}
                        aria-pressed={on}
                        aria-label={`Use ${titleOf(series)} as ${NAMES[role]}`}
                        disabled={busy}
                        onClick={() => pick(role, series.number)}
                      >
                        {NAMES[role]}
                      </Button>
                    );
                  })}
              </div>
            </li>
          ))}
        </ul>

        {/* Beside a long list it stays in view; on a narrow screen it comes after the list. */}
        <SectionCard title="Your choice" className="lg:sticky lg:top-[calc(var(--bar-height)+8px)]">
          <dl role="status" className="mt-3.5 grid gap-2.5">
            {list.choose.map((role) => {
              const series = chosen(role);
              return (
                <div key={role} className="rounded-md bg-surface-muted px-4 py-3">
                  <dt className="text-13 text-muted">{NAMES[role]}</dt>
                  <dd className={cn("text-sm break-words", series ? "font-semibold text-text" : "text-muted")}>
                    {series ? titleOf(series) : "Not chosen yet"}
                  </dd>
                </div>
              );
            })}
          </dl>
          <p className="my-4.5 text-sm text-muted">
            The other series are deleted as soon as you continue. Without a choice, the whole upload is deleted at{" "}
            {until}.
          </p>

          {problem ? (
            <Alert tone="error" className="mb-4">
              <AlertDescription className="text-text">{problem}</AlertDescription>
            </Alert>
          ) : null}

          <div className="grid gap-2.5">
            <Button size="xl" onClick={() => void send()} disabled={!complete} loading={busy}>
              Continue with {list.choose.length === 1 ? "this series" : "these series"}
            </Button>
            {children}
          </div>
        </SectionCard>
      </div>
    </>
  );
}
