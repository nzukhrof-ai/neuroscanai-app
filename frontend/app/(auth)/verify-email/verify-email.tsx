"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { errorText } from "@/lib/auth/messages";
import { takeLinkToken } from "@/lib/auth/link-token";
import { useAuthApi } from "@/lib/auth/use-auth-api";

type State =
  | { kind: "checking" }
  | { kind: "done" }
  | { kind: "failed"; message: string };

const NO_TOKEN = "This link is incomplete. Open the link from the email again, or ask for a new one.";

/** Opens from the email link /verify-email#token=...; sends the token once, automatically. */
export function VerifyEmail() {
  const auth = useAuthApi();
  const [state, setState] = useState<State>({ kind: "checking" });
  // A link works once: never send it twice (React runs effects twice in development).
  const sent = useRef(false);

  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    Promise.resolve()
      .then(takeLinkToken)
      .then((token) => {
        if (!token) throw new Error(NO_TOKEN);
        return auth.verifyEmail(token);
      })
      .then(
        () => setState({ kind: "done" }),
        (error: unknown) =>
          setState({
            kind: "failed",
            message: error instanceof Error && error.message === NO_TOKEN ? NO_TOKEN : errorText(error),
          }),
      );
  }, [auth]);

  if (state.kind === "checking") {
    return (
      <AuthCard title="Confirming your email">
        <p role="status" aria-live="polite" className="text-sm text-muted">
          Checking the link.
        </p>
      </AuthCard>
    );
  }

  if (state.kind === "done") {
    return (
      <AuthCard title="Email confirmed" description="Your email address is confirmed. You can sign in now.">
        <Button asChild size="xl" className="w-full">
          <Link href="/sign-in">Sign in</Link>
        </Button>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Link not accepted"
      footer={
        <Link href="/sign-in" className={textLink}>
          Back to sign in
        </Link>
      }
    >
      <div className="grid gap-4">
        <Alert tone="error">
          <AlertDescription className="text-text">{state.message}</AlertDescription>
        </Alert>
        <Button asChild variant="soft" size="xl" className="w-full">
          <Link href="/check-email">Get a new link</Link>
        </Button>
      </div>
    </AuthCard>
  );
}
