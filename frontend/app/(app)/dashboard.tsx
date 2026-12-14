"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { ApiClient } from "@/lib/api/client";
import { scansApi, type AnalyzerInfo } from "@/lib/api/scans";
import { roleLabel } from "@/lib/session/access";
import { useSession } from "@/lib/session/session-provider";

// Only facts the app really has. There is no list of analyses in the API until M7, so "Recent
// analyses" shows the empty state; it is filled in when that endpoint exists, and summary cards
// are added then (owner's review). The test-model notice follows the API, not the build (D85).

function Panel({
  title,
  action,
  children,
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  const id = `panel-${title.toLowerCase().replace(/\s+/g, "-")}`;
  return (
    <section aria-labelledby={id} className="rounded-md border border-border bg-surface">
      <div className="flex h-11 items-center justify-between border-b border-border px-4">
        <h2 id={id} className="text-sm font-medium text-text">
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function Row({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div className="flex min-h-10 items-center justify-between gap-4 border-b border-border px-4 py-2 last:border-b-0">
      <dt className="text-13 text-muted">{term}</dt>
      <dd className="min-w-0 truncate text-right text-13 text-text">{children}</dd>
    </div>
  );
}

/** Which analyzer the API runs; null until known, or when it cannot be asked. */
function useAnalyzer(client: ApiClient): AnalyzerInfo | null {
  const [info, setInfo] = useState<AnalyzerInfo | null>(null);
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

export function Dashboard() {
  const { user, client } = useSession();
  const analyzer = useAnalyzer(client);
  if (!user) return null;

  return (
    <div className="grid gap-6">
      <h1 className="text-xl font-semibold text-text">Dashboard</h1>

      {analyzer?.mock ? (
        <Alert tone="info">
          <AlertDescription className="text-text">
            Analyses currently use a test model ({analyzer.name}). Its results have no medical
            meaning.
          </AlertDescription>
        </Alert>
      ) : null}

      <div className="grid items-start gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Panel
            title="Recent analyses"
            action={
              <Link href="/history" className="text-13 text-accent-text hover:underline">
                View history
              </Link>
            }
          >
            <div className="px-4 py-8">
              <p className="text-sm text-muted">No analyses yet.</p>
              <Button asChild className="mt-3">
                <Link href="/analyses/new">New analysis</Link>
              </Button>
            </div>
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
                  <Link href="/settings" className="text-accent-text hover:underline">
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
