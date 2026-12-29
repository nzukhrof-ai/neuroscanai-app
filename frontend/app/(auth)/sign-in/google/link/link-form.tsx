"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field, PasswordField } from "@/components/auth/field";
import { GoogleStepEnded } from "@/components/auth/google-step-ended";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { errorText } from "@/lib/auth/messages";
import { SLOW_AFTER_MS, useAuthApi } from "@/lib/auth/use-auth-api";
import { isGoogleStepExpired, useGooglePending } from "@/lib/auth/use-google-pending";
import { SessionLoading } from "@/lib/session/guards";
import { useSession } from "@/lib/session/session-provider";

const TITLE = "Link your Google account";

/**
 * After Google, when an account with the same email already exists (D47): its password, once,
 * links Google to it. A wrong password counts toward the sign-in lockout; the account owner gets
 * an email when linking succeeds. With two-factor on, the code step follows.
 */
export function GoogleLinkForm() {
  const auth = useAuthApi();
  const { signedIn } = useSession();
  const router = useRouter();
  const [step, setStep] = useGooglePending("link");
  const [password, setPassword] = useState("");
  const [missing, setMissing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!password) {
      setMissing("Enter the password of your account.");
      return;
    }
    setMissing(null);
    setProblem(null);
    setBusy(true);
    // After several failed attempts the API answers more slowly on purpose (docs/api.md).
    const timer = setTimeout(() => setSlow(true), SLOW_AFTER_MS);
    try {
      const result = await auth.googleLink(password);
      if (result.kind === "signed_in") signedIn(result.user); // the page guard goes on to "/"
      else router.push("/sign-in/code");
    } catch (error) {
      if (isGoogleStepExpired(error)) {
        setStep({ state: "expired", message: errorText(error) });
      } else {
        setProblem(errorText(error));
      }
      setBusy(false);
    } finally {
      clearTimeout(timer);
      setSlow(false);
    }
  }

  if (step.state === "loading") return <SessionLoading />;
  if (step.state !== "ready") return <GoogleStepEnded title={TITLE} message={step.message} />;

  return (
    <AuthCard
      title={TITLE}
      description={
        <>
          An account for <span className="font-medium text-text">{step.email}</span> already
          exists. Enter its password once to sign in with Google from now on.
        </>
      }
      footer={
        <Link href="/sign-in" className={textLink}>
          Back to sign in
        </Link>
      }
    >
      <form method="post" noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{problem}</AlertDescription>
          </Alert>
        ) : null}
        {/* The email, read-only, so password managers know which account this is. */}
        <Field label="Email" type="email" name="email" autoComplete="username" value={step.email} readOnly />
        <PasswordField
          label="Password"
          name="password"
          autoComplete="current-password"
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          error={missing}
        />
        <Button type="submit" size="xl" className="w-full" loading={busy}>
          Link and sign in
        </Button>
        {slow ? (
          <p role="status" className="text-xs text-muted">
            Still checking. After several failed attempts each try takes longer.
          </p>
        ) : null}
        <p className="text-13 text-muted">
          Forgot the password?{" "}
          <Link href="/forgot-password" className={textLink}>
            Reset it
          </Link>
          , then sign in with Google again.
        </p>
      </form>
    </AuthCard>
  );
}
