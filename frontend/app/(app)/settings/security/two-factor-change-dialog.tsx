"use client";

import { useState, type FormEvent } from "react";

import { Field, PasswordField } from "@/components/auth/field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { RecoveryCodes } from "@/lib/api/auth";
import { errorText } from "@/lib/auth/messages";
import { useAuthApi } from "@/lib/auth/use-auth-api";

import { FreshSignInNotice, needsFreshSignIn } from "./two-factor-setup";

export type ChangeKind = "disable" | "new-codes";

const TEXT: Record<ChangeKind, { title: string; description: string; action: string }> = {
  disable: {
    title: "Turn off two-factor authentication?",
    description:
      "Signing in will need only your password. Your other sessions end, and we email you about the change.",
    action: "Turn off",
  },
  "new-codes": {
    title: "Make new recovery codes?",
    description: "You get 10 new codes. The old ones stop working at once.",
    action: "Make new codes",
  },
};

/**
 * Turning the app off and making new recovery codes both need the password again and a current
 * code (D42), so a stolen session alone cannot weaken the account. Wrong answers count toward the
 * sign-in lockout, which the dialog says.
 */
export function TwoFactorChangeDialog({
  kind,
  hasPassword,
  onClose,
  onDisabled,
  onNewCodes,
  onSignInAgain,
}: {
  kind: ChangeKind | null;
  hasPassword: boolean;
  onClose: () => void;
  onDisabled: (message: string) => void;
  onNewCodes: (result: RecoveryCodes) => void;
  onSignInAgain: () => void;
}) {
  const auth = useAuthApi();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [errors, setErrors] = useState<{ password?: string; code?: string }>({});
  const [problem, setProblem] = useState<string | null>(null);
  const [freshSignIn, setFreshSignIn] = useState(false);
  const [busy, setBusy] = useState(false);

  function reset() {
    setPassword("");
    setCode("");
    setErrors({});
    setProblem(null);
    setFreshSignIn(false);
    setBusy(false);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!kind) return;
    const found = {
      password: hasPassword && !password ? "Enter your password." : undefined,
      code: code.trim() ? undefined : "Enter a code from the app, or a recovery code.",
    };
    setErrors(found);
    if (found.password || found.code) return;

    setProblem(null);
    setBusy(true);
    const secret = hasPassword ? password : undefined;
    try {
      if (kind === "disable") {
        const { message } = await auth.disableTwoFactor(code.trim(), secret);
        reset();
        onDisabled(message);
      } else {
        const result = await auth.newRecoveryCodes(code.trim(), secret);
        reset();
        onNewCodes(result);
      }
    } catch (error) {
      setFreshSignIn(needsFreshSignIn(error));
      setProblem(errorText(error));
      setBusy(false);
    }
  }

  const text = kind ? TEXT[kind] : null;
  return (
    <Dialog
      open={kind !== null}
      onOpenChange={(open) => {
        if (open || busy) return;
        reset();
        onClose();
      }}
    >
      <DialogContent>
        {text ? (
          <form noValidate onSubmit={(event) => void submit(event)}>
            <DialogHeader>
              <DialogTitle>{text.title}</DialogTitle>
              <DialogDescription>{text.description}</DialogDescription>
            </DialogHeader>
            <div className="grid gap-4">
              {problem ? (
                freshSignIn ? (
                  <FreshSignInNotice message={problem} onSignIn={onSignInAgain} />
                ) : (
                  <Alert tone="error">
                    <AlertDescription className="text-text">{problem}</AlertDescription>
                  </Alert>
                )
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
                hint="The 6-digit code from the app, or one of your recovery codes. Wrong answers count toward the sign-in lockout."
                className="tracking-wider"
              />
            </div>
            <DialogFooter>
              <DialogClose asChild>
                <Button variant="secondary" disabled={busy}>
                  Cancel
                </Button>
              </DialogClose>
              <Button type="submit" variant={kind === "disable" ? "danger" : "primary"} loading={busy}>
                {text.action}
              </Button>
            </DialogFooter>
          </form>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
