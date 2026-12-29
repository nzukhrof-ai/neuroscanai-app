"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field } from "@/components/auth/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { errorText } from "@/lib/auth/messages";
import { useAuthApi } from "@/lib/auth/use-auth-api";

// The API gives the same answer for every address, so the page never says whether an account exists.
export function ForgotPasswordForm() {
  const auth = useAuthApi();
  const [email, setEmail] = useState("");
  const [missing, setMissing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!email.trim()) {
      setMissing("Enter your email address.");
      return;
    }
    setMissing(null);
    setBusy(true);
    setProblem(null);
    try {
      setSent((await auth.requestPasswordReset(email.trim())).message);
    } catch (error) {
      setProblem(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  const footer = (
    <Link href="/sign-in" className={textLink}>
      Back to sign in
    </Link>
  );

  if (sent) {
    return (
      <AuthCard title="Check your email" footer={footer}>
        <Alert tone="success">
          <AlertDescription className="text-text">{sent}</AlertDescription>
        </Alert>
        <p className="mt-4 text-13 text-muted">The link works once, for 30 minutes.</p>
      </AuthCard>
    );
  }

  return (
    <AuthCard
      title="Reset your password"
      description="Enter the email address of your account. We will send you a link to choose a new password."
      footer={footer}
    >
      <form method="post" noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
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
        <Button type="submit" size="xl" className="w-full" loading={busy}>
          Send reset link
        </Button>
      </form>
    </AuthCard>
  );
}
