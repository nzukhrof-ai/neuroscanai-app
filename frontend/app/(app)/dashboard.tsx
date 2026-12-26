"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { PageHeader } from "@/components/app-shell/page-header";
import { ScansTable } from "@/components/scans/scans-table";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import type { ApiClient } from "@/lib/api/client";
import { scansApi, type ScanSummary } from "@/lib/api/scans";
import { useScanList } from "@/lib/results/use-scan-list";
import { roleLabel } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";
import { cn } from "@/lib/utils";

// Only facts the app really has.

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

const EDGES = { blue: "border-t-edge-blue", sky: "border-t-edge-sky", amber: "border-t-edge-amber" };

function Count({
  label,
  value,
  href,
  edge,
}: {
  label: string;
  value: number | undefined;
  href: string;
  edge: keyof typeof EDGES;
}) {
  return (
    <Link
      href={href}
      className={cn("rounded-lg border border-t-3 border-border bg-surface px-4 py-3 hover:bg-surface-hover", EDGES[edge])}
    >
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
      <Button asChild variant="secondary" className="mt-3">
        <Link href="/analyses/new">New analysis</Link>
      </Button>
    </div>
  );
}

/** No name: an account has only an email address (D228). By the clock of this computer. */
export function greeting(hour: number): string {
  if (hour >= 5 && hour < 12) return "Good morning";
  return hour >= 12 && hour < 18 ? "Good afternoon" : "Good evening";
}

export function Dashboard() {
  const { user, client } = useSession();
  const summary = useSummary(client);
  if (!user) return null;

  return (
    <div className="grid grid-cols-1 gap-6">
      <PageHeader title={greeting(new Date().getHours())} />

      <div className="grid gap-4 sm:grid-cols-3">
        <Count label="Analyses this month" value={summary?.analysed_since} href="/history?status=done" edge="blue" />
        <Count
          label="Waiting or being analysed"
          value={summary?.active}
          href="/history?status=active"
          edge="sky"
        />
        <Count
          label="Uncertain results"
          value={summary?.uncertain}
          href="/history?uncertain=true"
          edge="amber"
        />
      </div>

      <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0">
          <Panel
            title="Recent analyses"
            action={
              <Link href="/history" className="text-13 text-accent-text hover:underline">
                View all in History
              </Link>
            }
          >
            <RecentAnalyses client={client} />
          </Panel>
        </div>

        <div className="grid min-w-0 gap-6">
          <Panel title="Quick actions">
            <div className="grid gap-2 p-4">
              <Button asChild size="lg">
                <Link href="/analyses/new">New analysis</Link>
              </Button>
              <Button asChild size="lg" variant="secondary">
                <Link href="/history">History</Link>
              </Button>
            </div>
          </Panel>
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
    </div>
  );
}
