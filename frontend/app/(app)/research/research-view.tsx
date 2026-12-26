"use client";

import { useCallback, useEffect, useState } from "react";

import { PageHeader } from "@/components/app-shell/page-header";
import { PlaceholderPage } from "@/components/placeholder-page";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import type { ApiClient } from "@/lib/api/client";
import { problemText } from "@/lib/api/errors";
import {
  evaluationsApi,
  type BenchmarkResult,
  type Evaluations,
  type Metric,
  type MetricName,
  type ModelCard,
} from "@/lib/api/evaluations";
import { canOpenResearch } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

// The only page that names the models (D219). Every text and figure comes from docs/benchmarks/.

const TITLE = "Research: model evaluations";
const HEAD = "bg-surface-muted px-4 py-2 text-left align-bottom font-medium text-muted";
const CELL = "px-4 py-2 align-top";

export const METRIC_NAMES: Record<MetricName, string> = {
  balanced_accuracy: "Balanced accuracy",
  accuracy: "Accuracy",
  ece_before: "Calibration error (ECE), before",
  ece: "Calibration error (ECE), after",
  accept_rate: "Brain MRI accepted",
  reject_rate: "Other images refused",
  missed_tumor: "Tumor called no tumor",
  no_tumor_recall: "No tumor recognised",
  dice: "Dice, all",
  dice_glioma: "Dice, glioma",
  dice_meningioma: "Dice, meningioma",
  dice_pituitary: "Dice, pituitary",
  dice_whole_tumor: "Dice, whole tumor",
  dice_tumor_core: "Dice, tumor core",
  precision: "Precision",
  recall: "Recall",
  f1: "F1",
  mistakes_caught: "Mistakes caught",
  correct_flagged: "Correct sentences flagged",
  claims_contradicted: "Statements contradicted",
  claims_cannot_verify: "Statements that cannot be verified",
  final_claims_flagged: "Contradicted in the finished report",
  median_seconds: "Median time",
};
const ORDER = Object.keys(METRIC_NAMES) as MetricName[];

const count = new Intl.NumberFormat("en-GB");

/** Shares as percentages with their counts; Dice and the calibration error as they are usually written. */
export function metricText(name: MetricName, { value, count: n, total }: Metric): string {
  if (name === "median_seconds") return `${value.toFixed(1)} s`;
  if (name.startsWith("dice")) return value.toFixed(3);
  if (name.startsWith("ece")) return value.toFixed(4);
  const share = `${(value * 100).toFixed(1)}%`;
  return n === null || total === null ? share : `${share} (${count.format(n)} of ${count.format(total)})`;
}

/** "2026-12-15" as "15 Dec 2026", the same day wherever the reader is. */
export function dayText(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { dateStyle: "medium", timeZone: "UTC" });
}

type State =
  | { state: "loading" }
  | { state: "problem"; message: string }
  | { state: "ready"; value: Evaluations };

function ResultsTable({ label, results }: { label: string; results: BenchmarkResult[] }) {
  return (
    // "relative" keeps hidden texts inside the box that scrolls, not the page.
    <div className="relative overflow-x-auto border-t border-border">
      <table aria-label={label} className="w-full text-13 text-text">
        <thead>
          <tr className="border-b border-border">
            <th className={HEAD}>Test</th>
            <th className={cn(HEAD, "text-right")}>Cases</th>
            <th className={cn(HEAD, "text-right")}>Result</th>
            <th className={HEAD}>Evaluated</th>
          </tr>
        </thead>
        <tbody>
          {results.map((result) => (
            <tr key={result.id} className="border-b border-border last:border-b-0">
              <td className={cn(CELL, "min-w-72")}>
                <p className="font-medium">{result.test}</p>
                <p className="mt-1 text-12 text-muted">Measured on: {result.data}</p>
                {result.n_per_class ? (
                  <p className="mt-1 text-12 text-muted">
                    {Object.entries(result.n_per_class)
                      .map(([name, n]) => `${name} ${count.format(n)}`)
                      .join(", ")}
                  </p>
                ) : null}
              </td>
              <td className={cn(CELL, "text-right whitespace-nowrap")}>
                {count.format(result.n_cases)} {result.unit}
              </td>
              <td className={cn(CELL, "text-right")}>
                <dl className="grid gap-0.5">
                  {ORDER.filter((name) => result.metrics[name] !== undefined).map((name) => (
                    <div key={name} className="flex justify-end gap-3 whitespace-nowrap">
                      <dt className="text-muted">{METRIC_NAMES[name]}</dt>
                      <dd>{metricText(name, result.metrics[name]!)}</dd>
                    </div>
                  ))}
                </dl>
              </td>
              <td className={cn(CELL, "min-w-56")}>
                <p className="whitespace-nowrap">
                  {result.evaluated_on ? dayText(result.evaluated_on) : "Date not recorded"}
                </p>
                <p className="mt-1 text-12 break-words text-muted">Source: {result.source}</p>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Card({ card, results }: { card: ModelCard; results: BenchmarkResult[] }) {
  const facts = [
    ["Model", card.model],
    ["What it does", card.does],
    ["Trained on", card.trained_on],
    ["Used for", card.used_for],
    ...(card.temperature === null ? [] : [["Calibration", `Temperature ${card.temperature}`]]),
  ];
  return (
    // min-w-0: the box keeps the page's width and the table scrolls inside it.
    <div className="min-w-0">
      <Panel title={card.name}>
        <dl className="grid gap-x-6 gap-y-1 px-4 py-3 text-sm sm:grid-cols-[8rem_minmax(0,1fr)]">
          {facts.map(([term, text]) => (
            <div key={term} className="contents">
              <dt className="text-muted">{term}</dt>
              <dd className="mb-1 max-w-[90ch] min-w-0 break-words text-text sm:mb-0">{text}</dd>
            </div>
          ))}
        </dl>
        {card.model_files.length ? (
          <details className="px-4 pb-3 text-13">
            <summary className="cursor-pointer text-accent-text">Model files (SHA-256)</summary>
            <ul className="mt-2 grid gap-1 text-12">
              {card.model_files.map((entry) => (
                <li key={entry.file}>
                  <span className="text-text">{entry.file}</span>
                  <span className="block font-mono break-all text-muted">{entry.sha256}</span>
                </li>
              ))}
            </ul>
          </details>
        ) : null}
        <ResultsTable label={`Results: ${card.name}`} results={results} />
      </Panel>
    </div>
  );
}

function Results({ data }: { data: Evaluations }) {
  const definitions = ORDER.filter((name) => data.metric_definitions[name]);
  return (
    <>
      <p className="max-w-[90ch] text-sm text-muted">
        {data.label}
        {data.recorded_on ? ` Recorded ${dayText(data.recorded_on)}.` : ""}
      </p>
      {data.cards.map((card) => (
        <Card key={card.id} card={card} results={data.results.filter((result) => result.card === card.id)} />
      ))}
      <Panel title="What the figures mean">
        <dl className="grid gap-x-8 gap-y-3 px-4 py-3 text-sm lg:grid-cols-2">
          {definitions.map((name) => (
            <div key={name}>
              <dt className="font-medium text-text">{METRIC_NAMES[name]}</dt>
              <dd className="text-muted">{data.metric_definitions[name]}</dd>
            </div>
          ))}
        </dl>
      </Panel>
    </>
  );
}

function Loaded({ client }: { client: ApiClient }) {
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

  if (state.state === "loading") return <p className="text-13 text-muted">Loading the results</p>;
  if (state.state === "problem") {
    return (
      <div className="grid max-w-160 justify-items-start gap-3">
        <Alert tone="error" className="w-full">
          <AlertTitle>The results could not be loaded</AlertTitle>
          <AlertDescription className="text-text">{state.message}</AlertDescription>
        </Alert>
        <Button onClick={retry}>Try again</Button>
      </div>
    );
  }
  if (!state.value.available) {
    return <p className="text-sm text-muted">The results file is not on this server.</p>;
  }
  return <Results data={state.value} />;
}

/** The models the app runs and how they were tested. The API refuses clinicians as well (D219). */
export function ResearchView() {
  const { user, client } = useSession();
  if (!canOpenResearch(user)) {
    return <PlaceholderPage title="Research" text="This page is for researchers and administrators." />;
  }
  return (
    <div className="grid grid-cols-1 gap-4">
      <PageHeader title={TITLE} />
      <Loaded client={client} />
    </div>
  );
}
