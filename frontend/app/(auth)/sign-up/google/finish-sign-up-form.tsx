"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";

import { AuthCard, textLink } from "@/components/auth/auth-card";
import { GoogleStepEnded } from "@/components/auth/google-step-ended";
import { CONSENT_MISSING, ConsentField, RoleField } from "@/components/auth/role-consent";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { SelfServiceRole } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { errorText } from "@/lib/auth/messages";
import { useAuthApi } from "@/lib/auth/use-auth-api";
import { isGoogleStepExpired, useGooglePending } from "@/lib/auth/use-google-pending";
import { SessionLoading } from "@/lib/session/guards";
import { useSession } from "@/lib/session/session-provider";

const TITLE = "Finish creating your account";

/**
 * After Google, when no account has that email (D47): the account is created only here, after
 * the privacy consent and the role. It has no password; a password reset can add one.
 */
export function GoogleFinishSignUpForm() {
  const auth = useAuthApi();
  const { signedIn } = useSession();
  const [step, setStep] = useGooglePending("sign_up");
  const [role, setRole] = useState<SelfServiceRole>("clinician");
  const [consent, setConsent] = useState(false);
  const [consentError, setConsentError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [taken, setTaken] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!consent) {
      setConsentError(CONSENT_MISSING);
      return;
    }
    setConsentError(null);
    setProblem(null);
    setBusy(true);
    try {
      signedIn(await auth.googleSignUp(role)); // the page guard goes on to "/"
    } catch (error) {
      if (isGoogleStepExpired(error)) {
        setStep({ state: "expired", message: errorText(error) });
      } else {
        // 409: the address was registered in the meantime; the step is over (sign in instead).
        setTaken(error instanceof ApiError && error.status === 409);
        setProblem(errorText(error));
      }
      setBusy(false);
    }
  }

  if (step.state === "loading") return <SessionLoading />;
  if (step.state !== "ready") return <GoogleStepEnded title={TITLE} message={step.message} />;

  return (
    <AuthCard
      title={TITLE}
      description={
        <>
          You are signing up with Google as{" "}
          <span className="font-medium text-text">{step.email}</span>.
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
            <AlertDescription className="text-text">
              {problem}
              {taken ? (
                <>
                  {" "}
                  <Link href="/sign-in" className={textLink}>
                    Sign in
                  </Link>
                </>
              ) : null}
            </AlertDescription>
          </Alert>
        ) : null}
        <RoleField value={role} onChange={setRole} />
        <ConsentField checked={consent} onChange={setConsent} error={consentError} />
        <Button type="submit" size="xl" className="w-full" loading={busy} disabled={taken}>
          Create account
        </Button>
      </form>
    </AuthCard>
  );
}
