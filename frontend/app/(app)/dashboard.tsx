"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { ScansTable } from "@/components/scans/scans-table";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import type { ApiClient } from "@/lib/api/client";
import { scansApi, type AnalyzersInfo, type ScanSummary } from "@/lib/api/scans";
import { useScanList } from "@/lib/results/use-scan-list";
import { roleLabel } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

// Only facts the app really has. The test-model notice follows the API, not the build (D85).

const RECENT = 5;
const NO_FILTERS = {};

function Row({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex min-h-10 items-center justify-between gap-4 border-b border-border px-4 py-2 last:border-b-0">
      <dt className="text-13 text-muted">{term}</dt>
      <dd className="min-w-0 truncate text-right text-13 text-text">{children}</dd>
    </div>
  );
}

/** Which analyzers the API runs; null until known, or when it cannot be asked. */
function useAnalyzer(client: ApiClient): AnalyzersInfo | null {
  const [info, setInfo] = useState<AnalyzersInfo | null>(null);
  useEffect(() => {
    let current = true;
    scansApi(client)
      .analyzer()
      .then(
        (answer) => current && setInfo(answer),
        () => undefined, // no notice rather than a guess; the results pages show their own
      );
    return () => {
      current = false;
    };
  }, [client]);
  return info;
}

/** Counts since the start of this month, here where the user is; null until known. */
function useSummary(client: ApiClient): ScanSummary | null {
  const [summary, setSummary] = useState<ScanSummary | null>(null);
  useEffect(() => {
    let current = true;
    const now = new Date();
    scansApi(client)
      .summary(new Date(now.getFullYear(), now.getMonth(), 1))
      .then(
        (answer) => current && setSummary(answer),
        () => undefined, // a dash rather than a wrong number
      );
    return () => {
      current = false;
    };
  }, [client]);
  return summary;
}

function Count({ label, value, href }: { label: string; value: number | undefined; href: string }) {
  return (
    <Link href={href} className="rounded-md border border-border bg-surface px-4 py-3 hover:bg-surface-hover">
      <p className="text-13 text-muted">{label}</p>
      <p className="mt-1 text-2xl font-medium text-text">
        {value ?? (
          <>
            <span aria-hidden="true">-</span>
            <span className="sr-only">Not available</span>
          </>
        )}
      </p>
    </Link>
  );
}

function RecentAnalyses({ client }: { client: ApiClient }) {
  const list = useScanList(client, NO_FILTERS, RECENT);
  if (list.state === "loading") return <p className="px-4 py-8 text-13 text-muted">Loading your analyses</p>;
  if (list.state === "problem") {
    return (
      <div className="px-4 py-8">
        <p role="alert" className="text-sm text-text">
          The list could not be loaded. {list.problem}
        </p>
        <Button variant="secondary" className="mt-3" onClick={list.reload}>
          Try again
        </Button>
      </div>
    );
  }
  if (list.scans.length > 0) return <ScansTable scans={list.scans} label="Recent analyses" />;
  return (
    <div className="px-4 py-8">
      <p className="text-sm text-muted">No analyses yet.</p>
      <Button asChild className="mt-3">
        <Link href="/analyses/new">New analysis</Link>
      </Button>
    </div>
  );
}

/** Names the kinds of upload a stand-in model still analyses (D85); nothing when none does. */
export function TestModelNotice({ analyzers }: { analyzers: AnalyzersInfo }) {
  const { image_2d: images, volume_3d: volumes } = analyzers;
  let text: string | null = null;
  if (images.mock && volumes.mock) {
    text = `Analyses currently use a test model (${volumes.name}). Its results have no medical meaning.`;
  } else if (volumes.mock) {
    text = `3D scans currently use a test model (${volumes.name}). Its results have no medical meaning. 2D images use the trained models.`;
  } else if (images.mock) {
    text = `2D images currently use a test model (${images.name}). Its results have no medical meaning.`;
  }
  if (!text) return null;
  return (
    <Alert tone="info">
      <AlertDescription className="text-text">{text}</AlertDescription>
    </Alert>
  );
}

export function Dashboard() {
  const { user, client } = useSession();
  const analyzer = useAnalyzer(client);
  const summary = useSummary(client);
  if (!user) return null;

  return (
    <div className="grid grid-cols-1 gap-6">
      <h1 className="text-xl font-semibold text-text">Dashboard</h1>

      {analyzer ? <TestModelNotice analyzers={analyzer} /> : null}

      <div className="grid gap-4 sm:grid-cols-3">
        <Count label="Analyses this month" value={summary?.analysed_since} href="/history?status=done" />
        <Count label="Waiting or being analysed" value={summary?.active} href="/history?status=active" />
        <Count label="Uncertain results" value={summary?.uncertain} href="/history?uncertain=true" />
      </div>

      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-3">
        <div className="min-w-0 lg:col-span-2">
          <Panel
            title="Recent analyses"
            action={
              <Link href="/history" className="text-13 text-accent-text hover:underline">
                View history
              </Link>
            }
          >
            <RecentAnalyses client={client} />
          </Panel>
        </div>

        <Panel title="Account">
          <dl>
            <Row term="Email">{user.email}</Row>
            <Row term="Role">{roleLabel(user.role)}</Row>
            {/* has_password says nothing about a linked Google account, so only the password is named. */}
            <Row term="Password">{user.has_password ? "Set" : "None, signs in with Google"}</Row>
            <Row term="Two-factor authentication">
              {user.two_factor_enabled ? (
                "On"
              ) : (
                <span className="inline-flex items-center gap-2">
                  Off
                  <Link href="/settings/security" className="text-accent-text hover:underline">
                    Turn on
                  </Link>
                </span>
              )}
            </Row>
          </dl>
        </Panel>
      </div>
    </div>
  );
}
