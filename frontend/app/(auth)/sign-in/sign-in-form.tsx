"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field, PasswordField } from "@/components/auth/field";
import { GoogleButton } from "@/components/auth/google-button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { errorText, googleErrorText, isUnconfirmedEmail } from "@/lib/auth/messages";
import { SLOW_AFTER_MS, useAuthApi } from "@/lib/auth/use-auth-api";
import { safeNext } from "@/lib/navigation/safe-next";
import { useSession } from "@/lib/session/session-provider";

/** Where the code step lives, keeping the page to return to afterwards. */
export function codeStepPath(next: string | null): string {
  const target = safeNext(next);
  return target === "/" ? "/sign-in/code" : `/sign-in/code?next=${encodeURIComponent(target)}`;
}

export function SignInForm({
  next,
  sessionEnded,
  idle = false,
  accountDeleted = false,
  googleError,
}: {
  next: string | null;
  sessionEnded: boolean;
  /** Signed out after 30 minutes without activity (D251). */
  idle?: boolean;
  accountDeleted?: boolean;
  googleError: string | null;
}) {
  const auth = useAuthApi();
  const { signedIn } = useSession();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [missing, setMissing] = useState<{ email?: string; password?: string }>({});
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [unconfirmed, setUnconfirmed] = useState(false);
  const google = googleErrorText(googleError);

  // After several failed attempts the API answers more slowly on purpose (docs/api.md).
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    return () => {
      clearTimeout(timer);
      setSlow(false);
    };
  }, [busy]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const empty = {
      email: email.trim() ? undefined : "Enter your email address.",
      password: password ? undefined : "Enter your password.",
    };
    setMissing(empty);
    if (empty.email || empty.password) return;

    setBusy(true);
    setProblem(null);
    setUnconfirmed(false);
    try {
      const result = await auth.login(email.trim(), password);
      if (result.kind === "signed_in") {
        signedIn(result.user); // the page guard goes on to `next`
      } else {
        router.push(codeStepPath(next));
      }
    } catch (error) {
      setProblem(errorText(error));
      setUnconfirmed(isUnconfirmedEmail(error));
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Sign in"
      footer={
        <>
          No account?{" "}
          <Link href="/sign-up" className={textLink}>
            Create one
          </Link>
        </>
      }
    >
      <div className="grid gap-4">
        {sessionEnded && !problem ? (
          <Alert tone="info">
            <AlertDescription className="text-text">Your session has ended. Sign in again.</AlertDescription>
          </Alert>
        ) : null}
        {idle && !problem ? (
          <Alert tone="info">
            <AlertDescription className="text-text">
              You were signed out after 30 minutes without activity. Sign in again.
            </AlertDescription>
          </Alert>
        ) : null}
        {accountDeleted && !problem ? (
          <Alert tone="success">
            <AlertDescription className="text-text">
              Your account was deleted, with its scans, results and reports.
            </AlertDescription>
          </Alert>
        ) : null}
        {google && !problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{google}</AlertDescription>
          </Alert>
        ) : null}
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">
              {problem}
              {unconfirmed ? (
                <>
                  {" "}
                  <Link href="/check-email" className={textLink}>
                    Get a new link
                  </Link>
                </>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}

        <form method="post" noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
          <Field
            label="Email"
            type="email"
            name="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            error={missing.email}
          />
          <PasswordField
            label="Password"
            name="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            error={missing.password}
            labelAside={
              <Link href="/forgot-password" className="text-13 text-accent-text hover:underline">
                Forgot password?
              </Link>
            }
          />
          <Button type="submit" size="xl" className="w-full" loading={busy}>
            Sign in
          </Button>
          {slow ? (
            <p role="status" className="text-xs text-muted">
              Still checking. After several failed attempts each try takes longer.
            </p>
          ) : null}
        </form>

        <div className="flex items-center gap-3 text-xs text-subtle" aria-hidden="true">
          <span className="h-px flex-1 bg-border" />
          or
          <span className="h-px flex-1 bg-border" />
        </div>
        <GoogleButton />
      </div>
    </AuthCard>
  );
}
