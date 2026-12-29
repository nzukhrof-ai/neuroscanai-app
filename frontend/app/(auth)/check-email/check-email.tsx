"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field } from "@/components/auth/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { errorText, pendingEmailAddress } from "@/lib/auth/messages";
import { useAuthApi } from "@/lib/auth/use-auth-api";

// After sign-up, and from sign-in when the address is not confirmed yet. The API answers the same
// whether or not an account exists, so this page never says which it is.
export function CheckEmail() {
  const auth = useAuthApi();
  const [known] = useState(() => pendingEmailAddress());
  const [email, setEmail] = useState(known ?? "");
  const [missing, setMissing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function resend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim()) {
      setMissing("Enter your email address.");
      return;
    }
    setMissing(null);
    setBusy(true);
    setProblem(null);
    setSent(null);
    try {
      setSent((await auth.resendVerification(email.trim())).message);
    } catch (error) {
      setProblem(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Check your email"
      description={
        known ? (
          <>
            If the address can be used, we sent a confirmation link to{" "}
            <span className="font-medium text-text">{known}</span>. The link works for 24 hours.
          </>
        ) : (
          "Open the confirmation link we sent to your email address. The link works for 24 hours."
        )
      }
      footer={
        <Link href="/sign-in" className={textLink}>
          Back to sign in
        </Link>
      }
    >
      <form method="post" noValidate onSubmit={(event) => void resend(event)} className="grid gap-4">
        <p className="text-13 text-muted">No email? Check your spam folder, or ask for a new link.</p>
        {sent ? (
          <Alert tone="success">
            <AlertDescription className="text-text">{sent}</AlertDescription>
          </Alert>
        ) : null}
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">{problem}</AlertDescription>
          </Alert>
        ) : null}
        <Field
          label="Email"
          type="email"
          name="email"
          autoComplete="email"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          error={missing}
        />
        <Button type="submit" variant="soft" size="xl" className="w-full" loading={busy}>
          Send a new link
        </Button>
      </form>
    </AuthCard>
  );
}
