"use client";

import { useId, useState, type FormEvent, type ReactNode } from "react";

import { Field, PasswordField } from "@/components/auth/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import type { OwnerProof } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";
import { errorText } from "@/lib/auth/messages";
import { useSession } from "@/lib/session/session-provider";
import { useSignInAgain } from "@/lib/session/use-sign-in-again";

/** The API's 403 for accounts without a password whose last sign-in is too long ago. */
export function needsFreshSignIn(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && /sign in again/i.test(error.message);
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

export interface OwnerQuestion {
  title: string;
  description: ReactNode;
  /** The button's text. */
  action: string;
  danger?: boolean;
  /** A box that must be ticked first. */
  understood?: string;
  /** Shown while `run` is busy, when it can take long. */
  busyText?: string;
  /** Does it. What it throws is shown, and the dialog stays open; otherwise the caller closes it. */
  run: (proof: OwnerProof) => Promise<void>;
}

/**
 * Asks for the password, and for a code with the authenticator app on, before something that a
 * stolen session alone must not be able to do (D42, D123). Accounts without a password need a
 * recent sign-in instead, which the API checks. Wrong answers count toward the sign-in lockout.
 */
export function OwnerDialog({
  question,
  returnTo,
  onClose,
}: {
  question: OwnerQuestion | null;
  /** Where "Sign in again" comes back to, when that is not this page's own address. */
  returnTo?: string;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <Dialog
      open={question !== null}
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      {question ? <Question question={question} returnTo={returnTo} busy={busy} setBusy={setBusy} /> : null}
    </Dialog>
  );
}

function Question({
  question,
  returnTo,
  busy,
  setBusy,
}: {
  question: OwnerQuestion;
  returnTo?: string;
  busy: boolean;
  setBusy: (busy: boolean) => void;
}) {
  const { user } = useSession();
  const signInAgain = useSignInAgain(returnTo);
  const boxId = useId();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [ticked, setTicked] = useState(false);
  const [errors, setErrors] = useState<{ password?: string; code?: string; box?: string }>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [freshSignIn, setFreshSignIn] = useState(false);
  const hasPassword = user?.has_password ?? true;
  const needsCode = user?.two_factor_enabled ?? false;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const found = {
      password: hasPassword && !password ? "Enter your password." : undefined,
      code: needsCode && !code.trim() ? "Enter a code from the app, or a recovery code." : undefined,
      box: question.understood && !ticked ? "Tick the box to continue." : undefined,
    };
    setErrors(found);
    if (found.password || found.code || found.box) return;

    setProblem(null);
    setBusy(true);
    try {
      await question.run({
        password: hasPassword ? password : undefined,
        code: needsCode ? code.trim() : undefined,
      });
    } catch (error) {
      setFreshSignIn(needsFreshSignIn(error));
      setProblem(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <DialogContent>
      <form method="post" noValidate onSubmit={(event) => void submit(event)}>
        <DialogHeader>
          <DialogTitle>{question.title}</DialogTitle>
          <DialogDescription>{question.description}</DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          {problem && freshSignIn ? (
            <FreshSignInNotice message={problem} onSignIn={signInAgain} />
          ) : problem ? (
            <Alert tone="error">
              <AlertDescription className="text-text">{problem}</AlertDescription>
            </Alert>
          ) : null}
          {hasPassword ? (
            <PasswordField
              label="Current password"
              name="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              error={errors.password}
            />
          ) : null}
          {needsCode ? (
            <Field
              label="Code"
              name="code"
              autoComplete="one-time-code"
              autoCapitalize="characters"
              spellCheck={false}
              maxLength={32}
              value={code}
              onChange={(event) => setCode(event.target.value)}
              error={errors.code}
              hint="The 6-digit code from the app, or one of your recovery codes. Each code works once. Wrong answers count toward the sign-in lockout."
              className="tracking-wider"
            />
          ) : null}
          {question.understood ? (
            <div className="grid gap-1.5">
              <div className="flex items-start gap-2">
                <Checkbox
                  id={boxId}
                  checked={ticked}
                  onCheckedChange={(checked) => setTicked(checked === true)}
                  aria-invalid={errors.box ? true : undefined}
                  aria-describedby={errors.box ? `${boxId}-error` : undefined}
                />
                <Label htmlFor={boxId} className="leading-4">
                  {question.understood}
                </Label>
              </div>
              {errors.box ? (
                <p id={`${boxId}-error`} className="text-xs text-error">
                  {errors.box}
                </p>
              ) : null}
            </div>
          ) : null}
          <p role="status" className="text-13 text-muted empty:hidden">
            {busy ? question.busyText : null}
          </p>
        </div>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="secondary" disabled={busy}>
              Cancel
            </Button>
          </DialogClose>
          <Button type="submit" variant={question.danger ? "danger" : "primary"} loading={busy}>
            {question.action}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}
