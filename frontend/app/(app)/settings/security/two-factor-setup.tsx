"use client";

import { useState, type FormEvent } from "react";

import { Field, PasswordField } from "@/components/auth/field";
import { QrCode } from "@/components/security/qr-code";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { RecoveryCodes, TwoFactorSetup } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { groupSecret } from "@/lib/auth/qr-matrix";
import { errorText } from "@/lib/auth/messages";
import { useAuthApi } from "@/lib/auth/use-auth-api";

/** The API's 403 for accounts without a password that signed in more than 10 minutes ago. */
export function needsFreshSignIn(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && /sign in again/i.test(error.message);
}

/** Six digits, spaces allowed while typing ("123 456"). */
export function sixDigits(value: string): string | null {
  const digits = value.replace(/\s+/g, "");
  return /^\d{6}$/.test(digits) ? digits : null;
}

export function FreshSignInNotice({ message, onSignIn }: { message: string; onSignIn: () => void }) {
  return (
    <Alert tone="error">
      <AlertDescription className="text-text">
        {message}{" "}
        <Button variant="link" className="text-13" onClick={onSignIn}>
          Sign in again
        </Button>
      </AlertDescription>
    </Alert>
  );
}

/**
 * Turning on the authenticator app, in the page (D40, D42):
 * 1. the password again (accounts without one skip this and need a recent sign-in);
 * 2. the QR code, drawn here from the otpauth:// link, and the key for typing in by hand;
 * 3. a code from the app confirms it. The recovery codes that come back go to `onEnabled`.
 */
export function TwoFactorSetupFlow({
  hasPassword,
  onCancel,
  onEnabled,
  onSignInAgain,
}: {
  hasPassword: boolean;
  onCancel: () => void;
  onEnabled: (result: RecoveryCodes) => void;
  onSignInAgain: () => void;
}) {
  const auth = useAuthApi();
  const [password, setPassword] = useState("");
  const [setup, setSetup] = useState<TwoFactorSetup | null>(null);
  const [code, setCode] = useState("");
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [freshSignIn, setFreshSignIn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [keyCopied, setKeyCopied] = useState(false);

  async function start(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault();
    if (hasPassword && !password) {
      setFieldError("Enter your password.");
      return;
    }
    setFieldError(null);
    setProblem(null);
    setBusy(true);
    try {
      setSetup(await auth.startTwoFactor(hasPassword ? password : undefined));
      setPassword(""); // not kept in memory longer than needed
    } catch (error) {
      setFreshSignIn(needsFreshSignIn(error));
      setProblem(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const digits = sixDigits(code);
    if (!digits) {
      setFieldError("Enter the 6-digit code from the app.");
      return;
    }
    setFieldError(null);
    setProblem(null);
    setBusy(true);
    try {
      onEnabled(await auth.confirmTwoFactor(digits));
    } catch (error) {
      // 409 "Start the setup first": the secret is gone (for example set up again in another tab).
      if (error instanceof ApiError && error.status === 409) setSetup(null);
      setProblem(errorText(error));
      setBusy(false);
    }
  }

  async function copyKey(secret: string) {
    try {
      await navigator.clipboard.writeText(secret);
      setKeyCopied(true);
    } catch {
      setKeyCopied(false);
    }
  }

  const alert = problem ? (
    freshSignIn ? (
      <FreshSignInNotice message={problem} onSignIn={onSignInAgain} />
    ) : (
      <Alert tone="error">
        <AlertDescription className="text-text">{problem}</AlertDescription>
      </Alert>
    )
  ) : null;

  if (!setup) {
    return (
      <form noValidate onSubmit={(event) => void start(event)} className="grid max-w-sm gap-4 p-4">
        {alert}
        {hasPassword ? (
          <PasswordField
            label="Current password"
            name="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            error={fieldError}
            hint="Confirm it is you before changing how you sign in."
          />
        ) : (
          <p className="text-13 text-muted">
            Your account has no password, so this needs a sign-in within the last 10 minutes.
          </p>
        )}
        <div className="flex gap-2">
          <Button type="submit" loading={busy}>
            Continue
          </Button>
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
        </div>
      </form>
    );
  }

  return (
    <div className="grid gap-5 p-4">
      {alert}
      <section aria-labelledby="setup-scan" className="grid gap-3">
        <h3 id="setup-scan" className="text-13 font-medium text-text">
          1. Scan this QR code with your authenticator app
        </h3>
        <div className="flex flex-wrap items-start gap-6">
          <QrCode value={setup.otpauth_uri} label="QR code for your authenticator app" />
          <div className="grid max-w-xs gap-2">
            <p className="text-13 text-muted">Cannot scan it? Enter this key in the app instead.</p>
            <code
              aria-label="Setup key"
              className="rounded-sm border border-border bg-surface-muted px-2.5 py-1.5 font-mono text-13 break-all text-text"
            >
              {groupSecret(setup.secret)}
            </code>
            <div className="flex items-center gap-2">
              <Button variant="secondary" size="sm" onClick={() => void copyKey(setup.secret)}>
                Copy key
              </Button>
              <span role="status" className="text-xs text-muted">
                {keyCopied ? "Copied." : ""}
              </span>
            </div>
            <p className="text-xs text-subtle">Time-based, 6 digits, every 30 seconds.</p>
          </div>
        </div>
      </section>

      <section aria-labelledby="setup-code" className="grid gap-3">
        <h3 id="setup-code" className="text-13 font-medium text-text">
          2. Enter the code the app shows
        </h3>
        <form noValidate onSubmit={(event) => void confirm(event)} className="grid max-w-xs gap-4">
          <Field
            label="6-digit code"
            name="code"
            inputMode="numeric"
            autoComplete="one-time-code"
            spellCheck={false}
            maxLength={7}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            error={fieldError}
            className="tracking-wider tabular-nums"
          />
          <div className="flex gap-2">
            <Button type="submit" loading={busy}>
              Turn on
            </Button>
            <Button variant="secondary" onClick={onCancel} disabled={busy}>
              Cancel
            </Button>
          </div>
        </form>
      </section>
    </div>
  );
}
