"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import { problemText } from "@/lib/api/errors";
import { evaluationsApi, type BenchmarkResult, type Evaluations, type MetricName } from "@/lib/api/evaluations";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

const HEAD = "sticky top-0 z-10 bg-surface px-4 py-2 text-left align-bottom font-medium text-muted xl:top-12";
const CELL = "px-4 py-2 align-top";

export const METRIC_NAMES: Record<MetricName, string> = {
  balanced_accuracy: "Balanced accuracy",
  macro_f1: "Macro F1",
  ece: "Calibration error (ECE)",
  accept_rate: "Brain MRI accepted",
  reject_rate: "Other images refused",
  missed_tumor: "Tumor called no tumor",
  no_tumor_recall: "No tumor recognised",
};
const ORDER = Object.keys(METRIC_NAMES) as MetricName[];

/** Shares as percentages; the calibration error as a plain number, as it is usually written. */
export function metricText(name: MetricName, value: number): string {
  return name === "ece" ? value.toFixed(3) : `${(value * 100).toFixed(1)}%`;
}

/** "2026-12-15" as "15 Dec 2026", the same day wherever the reader is. */
export function dayText(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { dateStyle: "medium", timeZone: "UTC" });
}

const count = new Intl.NumberFormat("en-GB");

type State =
  | { state: "loading" }
  | { state: "problem"; message: string }
  | { state: "ready"; value: Evaluations };

function ResultsTable({ label, results }: { label: string; results: BenchmarkResult[] }) {
  return (
    <div className="relative overflow-x-auto xl:overflow-visible">
      <table aria-label={label} className="w-full text-13 text-text">
        <thead>
          <tr className="border-b border-border">
            <th className={HEAD}>Task and model</th>
            <th className={HEAD}>Dataset</th>
            <th className={cn(HEAD, "text-right")}>Cases</th>
            <th className={cn(HEAD, "text-right")}>Result</th>
            <th className={HEAD}>Measured</th>
          </tr>
        </thead>
        <tbody>
          {results.map((result) => (
            <tr key={result.id} className="border-b border-border last:border-b-0">
              <td className={cn(CELL, "min-w-56")}>
                <p className="text-muted">{result.task}</p>
                <p className="font-medium">{result.model}</p>
                {result.note ? <p className="mt-1 text-12 text-muted">{result.note}</p> : null}
              </td>
              <td className={cn(CELL, "min-w-56")}>
                <p>{result.dataset}</p>
                {result.n_per_class ? (
                  <p className="mt-1 text-12 text-muted">
                    {Object.entries(result.n_per_class)
                      .map(([name, n]) => `${name} ${count.format(n)}`)
                      .join(", ")}
                  </p>
                ) : null}
              </td>
              <td className={cn(CELL, "text-right tabular-nums")}>{count.format(result.n_cases)}</td>
              <td className={cn(CELL, "text-right")}>
                <dl className="grid gap-0.5">
                  {ORDER.filter((name) => result.metrics[name] !== undefined).map((name) => (
                    <div key={name} className="flex justify-end gap-3 whitespace-nowrap">
                      <dt className="text-muted">{METRIC_NAMES[name]}</dt>
                      <dd className="tabular-nums">{metricText(name, result.metrics[name]!)}</dd>
                    </div>
                  ))}
                </dl>
              </td>
              <td className={cn(CELL, "min-w-64")}>
                <p className="whitespace-nowrap tabular-nums">{dayText(result.evaluated_on)}</p>
                <p className="mt-1 text-12 text-muted">{result.label}</p>
                {result.model_files.length ? (
                  <details className="mt-1 text-12">
                    <summary className="cursor-pointer text-accent">Model files (SHA-256)</summary>
                    <ul className="mt-1 grid gap-1">
                      {result.model_files.map((entry) => (
                        <li key={entry.file}>
                          <span className="text-text">{entry.file}</span>
                          <span className="block font-mono break-all text-muted">{entry.sha256}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Results({ data }: { data: Evaluations }) {
  const chosen = data.results.filter((result) => result.selected);
  const compared = data.results.filter((result) => !result.selected);
  const definitions = ORDER.filter((name) => data.metric_definitions[name]);
  return (
    <>
      <Alert tone="info">
        <AlertTitle>{data.label}</AlertTitle>
        <AlertDescription className="text-text">
          {data.title}, recorded {data.recorded_on ? dayText(data.recorded_on) : "on an unknown date"}. The figures
          were measured on test sets before the models were put into the app. They describe those sets, not any
          single result shown in this app.
        </AlertDescription>
      </Alert>
      {chosen.length ? (
        // min-w-0: the box keeps the page's width and the table scrolls inside it.
        <div className="min-w-0">
          <Panel title="Models chosen for the app">
            <ResultsTable label="Models chosen for the app" results={chosen} />
          </Panel>
        </div>
      ) : null}
      {compared.length ? (
        <div className="min-w-0">
          <Panel title="Compared, not chosen">
            <ResultsTable label="Compared, not chosen" results={compared} />
          </Panel>
        </div>
      ) : null}
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel title="Limitations">
          <ul className="grid list-disc gap-2 py-3 pr-4 pl-8 text-sm text-text">
            {data.limitations.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </Panel>
        <Panel title="What the figures mean">
          <dl className="grid gap-3 px-4 py-3 text-sm">
            {definitions.map((name) => (
              <div key={name}>
                <dt className="font-medium text-text">{METRIC_NAMES[name]}</dt>
                <dd className="text-muted">{data.metric_definitions[name]}</dd>
              </div>
            ))}
          </dl>
        </Panel>
      </div>
    </>
  );
}

/** Offline results on held-out test sets (docs/benchmarks/), with the model files the app runs. */
export function BenchmarksView() {
  const { client } = useSession();
  const [state, setState] = useState<State>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const leaving = new AbortController();
    evaluationsApi(client)
      .get(leaving.signal)
      .then((value) => {
        if (!leaving.signal.aborted) setState({ state: "ready", value });
      })
      .catch((error: unknown) => {
        if (!leaving.signal.aborted) setState({ state: "problem", message: problemText(error) });
      });
    return () => leaving.abort();
  }, [client, attempt]);

  const retry = useCallback(() => {
    setState({ state: "loading" });
    setAttempt((n) => n + 1);
  }, []);

  let content;
  if (state.state === "loading") {
    content = <p className="text-13 text-muted">Loading the benchmark results</p>;
  } else if (state.state === "problem") {
    content = (
      <div className="grid max-w-160 justify-items-start gap-3">
        <Alert tone="error" className="w-full">
          <AlertTitle>The benchmark results could not be loaded</AlertTitle>
          <AlertDescription className="text-text">{state.message}</AlertDescription>
        </Alert>
        <Button onClick={retry}>Try again</Button>
      </div>
    );
  } else if (!state.value.available) {
    content = (
      <div className="max-w-160">
        <p className="text-sm text-muted">No benchmark results yet.</p>
        <Button asChild variant="secondary" className="mt-4">
          <Link href="/">Go to dashboard</Link>
        </Button>
      </div>
    );
  } else {
    content = <Results data={state.value} />;
  }

  return (
    <div className="grid grid-cols-1 gap-4">
      <h1 className="text-xl font-semibold text-text">Benchmarks</h1>
      {content}
    </div>
  );
}
