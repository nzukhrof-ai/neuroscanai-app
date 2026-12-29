"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { PasswordField } from "@/components/auth/field";
import { PasswordMeter, usePasswordStrength } from "@/components/auth/password-meter";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/errors";
import { takeLinkToken } from "@/lib/auth/link-token";
import { errorText } from "@/lib/auth/messages";
import { MIN_LENGTH } from "@/lib/auth/password-strength";
import { useAuthApi } from "@/lib/auth/use-auth-api";
import { useSession } from "@/lib/session/session-provider";

const NO_TOKEN = "This link is incomplete. Open the link from the email again, or ask for a new one.";

/**
 * Opens from the email link /reset-password#token=.... The token is kept in memory only. A refused
 * password (422) leaves the link usable for another try; a bad link (400) needs a new one.
 */
export function ResetPasswordForm() {
  const auth = useAuthApi();
  const { reload } = useSession();
  const taken = useRef(false);
  const [token, setToken] = useState<string | null>(null);
  const [linkProblem, setLinkProblem] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // The server checks the password against the account's email too; the meter cannot know it.
  const strength = usePasswordStrength(password);

  useEffect(() => {
    if (taken.current) return;
    taken.current = true;
    void Promise.resolve()
      .then(takeLinkToken)
      .then((found) => (found ? setToken(found) : setLinkProblem(NO_TOKEN)));
  }, []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!token) return;
    if (password.normalize("NFKC").length < MIN_LENGTH) {
      setFieldError(`Use at least ${MIN_LENGTH} characters.`);
      return;
    }
    if (strength && !strength.acceptable) {
      setFieldError("This password is too easy to guess. A longer phrase of unrelated words works well.");
      return;
    }
    setFieldError(null);
    setBusy(true);
    setProblem(null);
    try {
      setDone((await auth.confirmPasswordReset(token, password)).message);
      void reload(); // every session ended, this browser's included
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        setFieldError(error.fieldErrors.password ?? error.message);
      } else if (error instanceof ApiError && error.status === 400) {
        setLinkProblem(error.message);
      } else {
        setProblem(errorText(error));
      }
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <AuthCard title="Password changed" description={done}>
        <Button asChild size="xl" className="w-full">
          <Link href="/sign-in">Sign in</Link>
        </Button>
      </AuthCard>
    );
  }

  if (linkProblem) {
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
            <AlertDescription className="text-text">{linkProblem}</AlertDescription>
          </Alert>
          <Button asChild variant="soft" size="xl" className="w-full">
            <Link href="/forgot-password">Ask for a new link</Link>
          </Button>
        </div>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Choose a new password"
      description="After the change you are signed out everywhere, and you sign in with the new password."
    >
      <form method="post" noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{problem}</AlertDescription>
          </Alert>
        ) : null}
        <PasswordField
          label="New password"
          name="password"
          autoComplete="new-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={fieldError}
          hint={<PasswordMeter strength={strength} />}
          disabled={!token}
        />
        <Button type="submit" size="xl" className="w-full" loading={busy} disabled={!token}>
          Change password
        </Button>
      </form>
    </AuthCard>
  );
}
