"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { AccountCard } from "@/components/dashboard/account-card";
import { DoctorCard } from "@/components/dashboard/doctor-card";
import { LatestScan } from "@/components/dashboard/latest-scan";
import { NumberCard } from "@/components/dashboard/number-card";
import { RecentAnalyses } from "@/components/dashboard/recent-analyses";
import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import { scansApi, type ScanSummary } from "@/lib/api/scans";
import { useDashboard } from "@/lib/results/use-dashboard";
import { useSession } from "@/lib/session/session-provider";

// Only facts the app really has.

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

/** Without a name (D228). By the clock of this computer. */
export function greeting(hour: number): string {
  if (hour >= 5 && hour < 12) return "Good morning";
  return hour >= 12 && hour < 18 ? "Good afternoon" : "Good evening";
}

export function Dashboard() {
  const { user, client } = useSession();
  const summary = useSummary(client);
  const dashboard = useDashboard(client);
  if (!user) return null;

  return (
    <div className="grid grid-cols-1 gap-4 min-[75rem]:grid-cols-[minmax(0,4fr)_minmax(0,5fr)]">
      <div className="flex flex-col justify-between gap-4 pb-1">
        <div>
          <h1 className="text-[36px] leading-10 font-semibold tracking-tight text-text sm:text-greeting">
            {greeting(new Date().getHours())}
          </h1>
          <p className="mt-1.5 text-subtle">Brain MRI analysis, with every report checked against the tumor outline.</p>
        </div>
        <div className="flex gap-2.5">
          <Button asChild variant="secondary" className="h-12 px-5.5">
            <Link href="/history">History</Link>
          </Button>
          <Button asChild className="h-12 px-5.5 font-semibold">
            <Link href="/analyses/new">New analysis</Link>
          </Button>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-3">
        <NumberCard label="Analyses this month" value={summary?.analysed_since} href="/history?status=done" look="first" />
        <NumberCard label="Waiting or being analysed" value={summary?.active} href="/history?status=active" look="active" />
        <NumberCard label="Uncertain results" value={summary?.uncertain} href="/history?uncertain=true" look="uncertain" />
      </div>

      <LatestScan dashboard={dashboard} client={client} />
      <RecentAnalyses dashboard={dashboard} />
      <DoctorCard
        user={user}
        summary={summary}
        latestPatient={dashboard.state === "ready" ? (dashboard.data.latest_3d?.patient ?? null) : null}
      />
      <AccountCard user={user} />
    </div>
  );
}
