"use client";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { safeNext, signInPath } from "@/lib/navigation/safe-next";

import { useSession } from "./session-provider";

function currentPath(): string {
  return `${window.location.pathname}${window.location.search}${window.location.hash}`;
}

/** Shown while the session is being checked. Announced to screen readers, no layout jump. */
export function SessionLoading() {
  return (
    <div role="status" aria-live="polite" className="p-8 text-13 text-muted">
      Loading
    </div>
  );
}

function Unavailable({ problem, retry }: { problem: string | null; retry: () => void }) {
  return (
    <div className="mx-auto max-w-160 p-8">
      <Alert tone="error">
        <AlertTitle>The server is not answering</AlertTitle>
        <AlertDescription>{problem}</AlertDescription>
      </Alert>
      <Button className="mt-4" variant="secondary" onClick={retry}>
        Try again
      </Button>
    </div>
  );
}

/** Pages for signed-in users. Others go to sign-in and come back here afterwards. */
export function RequireSession({ children }: { children: ReactNode }) {
  const { status, reason, problem, reload } = useSession();
  const router = useRouter();

  useEffect(() => {
    if (status === "signed_out") {
      router.replace(signInPath(currentPath(), reason ?? undefined));
    }
  }, [status, reason, router]);

  if (status === "signed_in") return <>{children}</>;
  if (status === "unavailable") return <Unavailable problem={problem} retry={() => void reload()} />;
  return <SessionLoading />;
}

/** Sign-in and sign-up pages: someone already signed in goes on to where they were heading. */
export function RedirectWhenSignedIn({ children }: { children: ReactNode }) {
  const { status } = useSession();
  const router = useRouter();

  useEffect(() => {
    if (status === "signed_in") {
      router.replace(safeNext(new URLSearchParams(window.location.search).get("next")));
    }
  }, [status, router]);

  if (status === "signed_in") return <SessionLoading />;
  return <>{children}</>;
}
