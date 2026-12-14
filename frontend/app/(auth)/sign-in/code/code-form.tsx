"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { Field } from "@/components/auth/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/errors";
import { errorText } from "@/lib/auth/messages";
import { useAuthApi } from "@/lib/auth/use-auth-api";
import { useSession } from "@/lib/session/session-provider";

/** The API's 401 when the challenge is gone (5 minutes, 5 wrong codes, a lock, a reset). */
function challengeEnded(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401 && /expired/i.test(error.message);
}

export function CodeForm() {
  const auth = useAuthApi();
  const { signedIn } = useSession();
  const [code, setCode] = useState("");
  const [missing, setMissing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [ended, setEnded] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!code.trim()) {
      setMissing("Enter the code from your authenticator app.");
      return;
    }
    setMissing(null);
    setBusy(true);
    setProblem(null);
    try {
      signedIn(await auth.loginCode(code.trim()));
    } catch (error) {
      setProblem(errorText(error));
      setEnded(challengeEnded(error));
      setBusy(false);
    }
  }

  return (
    <AuthCard
      title="Enter your code"
      description="Open your authenticator app and enter the 6-digit code for NeuroScanAI. A recovery code also works."
      footer={
        <Link href="/sign-in" className={textLink}>
          Back to sign in
        </Link>
      }
    >
      <form noValidate onSubmit={(event) => void submit(event)} className="grid gap-4">
        {problem ? (
          <Alert tone="error">
            <AlertDescription className="text-text">
              {problem}
              {ended ? (
                <>
                  {" "}
                  <Link href="/sign-in" className={textLink}>
                    Sign in again
                  </Link>
                </>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}
        <Field
          label="Code"
          name="code"
          autoComplete="one-time-code"
          autoCapitalize="characters"
          spellCheck={false}
          maxLength={32}
          value={code}
          onChange={(event) => setCode(event.target.value)}
          error={missing}
          disabled={ended}
          className="tracking-wider"
        />
        <Button type="submit" size="lg" className="w-full" loading={busy} disabled={ended}>
          Verify
        </Button>
      </form>
    </AuthCard>
  );
}
